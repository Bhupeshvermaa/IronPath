"""HTTP routes (spec §3 API additions). Each route runs in a user-scoped transaction."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Literal
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import token_hash
from ..db import user_tx
from .auth_routes import NO_USER, bearer
from ..lock import LockBusy
from ..pipeline.orchestrator import Deps, RetryExtractionFailed, emit_error, error_status_emitted, run_chat_turn

log = logging.getLogger("ironpath")
router = APIRouter(prefix="/api/v1")

# Facts a user may correct or undo from the UI.
CORRECTABLE = {"measurements", "recovery_logs", "symptom_reports", "cardio_sessions", "food_logs",
               "food_log_items", "exercise_sets", "session_exercises", "supplements", "saved_meals"}
ENVELOPE = {"id", "provenance", "capture_method", "source_message_id", "source_span", "lineage_id",
            "supersedes_id", "voided_at", "recorded_at"}


def deps(request: Request) -> Deps:
    return request.app.state.deps


async def current_user(request: Request, authorization: str | None = Header(default=None),
                       x_user_id: str | None = Header(default=None)) -> UUID:
    """The user behind a live bearer session (POST /api/v1/auth/login or /auth/signup).
    X-User-Id is accepted only with IRONPATH_DEV_AUTH=1, which production refuses to start with."""
    token = bearer(authorization)
    if token:
        async with user_tx(request.app.state.deps.db.api, NO_USER) as conn:
            user = await conn.fetchval("SELECT auth_session_user($1)", token_hash(token))
        if user is None:
            raise HTTPException(401, "session expired or signed out", headers={"WWW-Authenticate": "Bearer"})
        return user
    if x_user_id and request.app.state.deps.settings.dev_auth:
        try:
            return UUID(x_user_id)
        except ValueError:
            raise HTTPException(401, "bad X-User-Id")
    raise HTTPException(401, "sign in required", headers={"WWW-Authenticate": "Bearer"})


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    idempotency_key: str = Field(min_length=8, max_length=100)


@router.get("/me")
async def me(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    async with user_tx(d.db.api, user) as conn:
        u = await conn.fetchrow("SELECT id, email, timezone, onboarding_stage FROM users WHERE id = $1", user)
    if u is None:
        raise HTTPException(404)
    return {"user_id": str(u["id"]), "email": u["email"], "timezone": u["timezone"],
            "onboarding_stage": u["onboarding_stage"]}


@router.post("/coach/chat", status_code=202)
async def chat(body: ChatIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, str]:
    event_id = uuid4()
    await d.redis.set(f"status_owner:{event_id}", str(user), ex=3600)

    async def run() -> None:
        try:
            await run_chat_turn(d, user, body.message, body.idempotency_key, event_id)
        except (Exception, asyncio.CancelledError) as e:
            if not error_status_emitted(e):          # the client must never wait on a turn that died
                await emit_error(d.status, str(event_id), e, saved=False)
            if isinstance(e, asyncio.CancelledError):
                log.warning("chat turn %s cancelled", event_id)
                raise
            if isinstance(e, LockBusy):
                log.warning("chat turn %s: lock wait ran out; the client was told to resend", event_id)
            elif isinstance(e, RetryExtractionFailed):
                log.warning("chat turn %s: S2 failed on a retry whose facts were already recorded; "
                            "the client was told to resend", event_id)
            else:
                log.exception("chat turn %s failed", event_id)

    start_turn(run())
    return {"event_id": str(event_id)}


# Chat turns run after the 202. The event loop keeps only weak references to tasks, so the set holds
# them until they finish; drain_turns() lets main.py's shutdown wait for or cancel them.
_turns: set[asyncio.Task] = set()


def start_turn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _turns.add(task)
    task.add_done_callback(_turns.discard)
    return task


async def drain_turns(grace_s: float) -> int:
    """Waits up to grace_s for in-flight turns, then cancels the rest (each emits an 'error' status
    telling the client to resend; its message is already stored) and waits for them to wind down.
    Returns how many were cancelled."""
    if not _turns:
        return 0
    _, pending = await asyncio.wait(set(_turns), timeout=grace_s)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.wait(pending, timeout=grace_s)
    return len(pending)


@router.get("/coach/stream/{event_id}")
async def stream(event_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> StreamingResponse:
    owner = await d.redis.get(f"status_owner:{event_id}")
    if owner is None or (owner.decode() if isinstance(owner, bytes) else owner) != str(user):
        raise HTTPException(404)

    async def events():
        async for item in d.status.follow(str(event_id)):
            if item["status"] == "keepalive":
                yield ": keepalive\n\n"
                continue
            yield f"event: {item['status']}\ndata: {json.dumps(item['payload'])}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


@router.post("/confirmations/{confirm_id}")
async def confirm(confirm_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Commits the payload stored server-side when the card was created; the client sends none."""
    s = d.settings
    try:
        async with user_tx(d.db.api, user) as conn:
            row = await conn.fetchrow("SELECT * FROM apply_confirmation($1, $2, $3)",
                                      confirm_id, s.engine_version, s.rules_version)
    except asyncpg.NoDataFoundError:
        raise HTTPException(410, "this confirmation is used or expired")
    except asyncpg.RaiseError:      # e.g. a second card for a hold that another card already lifted
        raise HTTPException(409, "this confirmation no longer applies")
    out = {"kind": row["kind"], "event_id": str(row["event_id"])}
    if row["kind"] in ("change_goal", "change_equipment"):
        out["plan_request"] = "queued"   # TODO(v0.9 week 2): enqueue the plan-request pipeline
    return out


class CorrectIn(BaseModel):
    changes: dict[str, Any]


@router.post("/facts/{table}/{fact_id}/correct")
async def correct(table: str, fact_id: UUID, body: CorrectIn, user: UUID = Depends(current_user),
                  d: Deps = Depends(deps)) -> dict[str, str]:
    # description_enc is ciphertext written by S3; a correction may not replace it with raw bytes.
    if (table not in CORRECTABLE or ENVELOPE & body.changes.keys() or "user_id" in body.changes
            or "description_enc" in body.changes):
        raise HTTPException(400, "not correctable")
    async with user_tx(d.db.api, user) as conn:
        old = await conn.fetchrow(f"SELECT * FROM {table} WHERE id = $1 AND voided_at IS NULL", fact_id)
        if old is None:
            raise HTTPException(404)
        cols = [c for c in old.keys() if c not in ENVELOPE]
        unknown = set(body.changes) - set(cols)
        if unknown:
            raise HTTPException(400, f"unknown fields: {sorted(unknown)}")
        await conn.execute(f"UPDATE {table} SET voided_at = now() WHERE id = $1", fact_id)
        values = [None if c == "idempotency_key" else body.changes.get(c, old[c]) for c in cols]
        placeholders = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        try:
            new_id = await conn.fetchval(
                f"INSERT INTO {table} ({', '.join(cols)}, capture_method, supersedes_id) "
                f"VALUES ({placeholders}, 'form', ${len(cols) + 1}) RETURNING id", *values, fact_id)
        except asyncpg.CheckViolationError as exc:        # e.g. a load of 0 kg
            raise HTTPException(400, "these values do not go together") from exc
    return {"id": str(new_id), "supersedes_id": str(fact_id)}


@router.delete("/facts/{table}/{fact_id}", status_code=204)
async def undo(table: str, fact_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> None:
    if table not in CORRECTABLE:
        raise HTTPException(400, "not undoable")
    async with user_tx(d.db.api, user) as conn:
        status = await conn.execute(f"UPDATE {table} SET voided_at = now() WHERE id = $1 AND voided_at IS NULL", fact_id)
    if status != "UPDATE 1":
        raise HTTPException(404)


class RespondIn(BaseModel):
    action: Literal["accept", "modify", "reject"]
    edit: dict[str, Any] | None = None


@router.post("/recommendations/{rec_id}/respond")
async def respond(rec_id: UUID, body: RespondIn, user: UUID = Depends(current_user),
                  d: Deps = Depends(deps)) -> dict[str, str]:
    new_status = {"accept": "active", "modify": "modified", "reject": "rejected"}[body.action]
    async with user_tx(d.db.api, user) as conn:
        status = await conn.execute(
            "UPDATE recommendations SET status = $2, responded_at = now(), user_edit = $3 "
            "WHERE id = $1 AND status = 'proposed'", rec_id, new_status, body.edit)
    if status != "UPDATE 1":
        raise HTTPException(409, "recommendation is no longer proposed")
    return {"id": str(rec_id), "status": new_status}


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
