"""Cardio in the workout logger (slice 4; decided 22 Dec 2026). No model is called and no calorie figure is ever worked out
(spec §3 Screen 3: machine calorie readouts are not collected), in any nutrition mode.

An entry goes into cardio_sessions, the table chat writes too, so every reader sees both. The phone makes the id and the
idempotency key (offline): the same id and content answers the same and writes nothing, other content is a 409. An entry
is never changed in place: an edit is a new id with replaces_id (the old one is voided in the same transaction), and
DELETE voids it. Inside a workout (workout_session_id) it follows the session: the session must have arrived and be open,
and once it is closed the entry is corrected only through /facts, like a set.

An entry is a fact: it is stored during a safety hold, a pending clearance or pregnancy, and its answer says why nothing
changes (`notice`). Pain on an entry is a pain report (source_cardio_id) that chat's pain rules read: † 9/10 or more, or
chest or head at any score, adds a hold through workout_safety_event(). A note is stored encrypted and read by the S1
lexicon and the eating cues, as a session note is.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from ..db import user_tx
from ..domain import cardio
from ..pipeline import compose
from ..pipeline.orchestrator import Deps
from . import workout_routes as wr
from .plan_routes import _read_plan
from .routes import current_user, deps

router = APIRouter(prefix="/api/v1/workouts/cardio")

# † The longest entry the logger takes (the database takes chat's 1440). For the doctor's review.
RULES = {"longest_min": 600}
FIELDS = ("modality", "started_at", "duration_min", "distance_km", "incline_pct", "speed_kmh", "intensity", "workout_session_id")
NOTICE = {"on_hold": compose.HOLD_TEXT,
          "clearance_pending": compose.LINES[("cardio", "maintain", "CLEARANCE_PENDING")],
          "pregnancy": compose.LINES[("cardio", "maintain", "PREGNANCY_REVIEW")]}


class CardioIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=200)
    modality: Literal["walk", "incline_walk", "run", "cycle", "swim", "cross_trainer", "stair", "other"]
    started_at: datetime
    duration_min: float = Field(gt=0, le=RULES["longest_min"])
    distance_km: float | None = Field(default=None, gt=0, le=300)
    incline_pct: float | None = Field(default=None, ge=0, le=40)
    speed_kmh: float | None = Field(default=None, gt=0, le=60)
    intensity: Literal["easy", "moderate", "hard"] | None = None
    workout_session_id: UUID | None = None
    replaces_id: UUID | None = None
    pain: wr.PainIn | None = None
    notes: str | None = Field(default=None, min_length=1, max_length=wr.NOTE_MAX)


def red_reason(score: int | None, region: str | None) -> str | None:
    """The hold a pain on a cardio entry adds: the set's rule (wr.red_reason) under CARDIO_ reasons."""
    r = wr.red_reason(score, region)
    return r and r.replace("SET_", "CARDIO_", 1)


async def _pain_of(conn, cardio_id: UUID) -> dict[str, Any] | None:
    r = await conn.fetchrow("SELECT intensity, body_region, quality FROM symptom_reports WHERE source_cardio_id = $1 "
                            "ORDER BY recorded_at DESC LIMIT 1", cardio_id)
    return r and {"score": r["intensity"], "region": r["body_region"], "quality": r["quality"]}


async def _view(conn, c: Any, cipher: Any) -> dict[str, Any]:
    num = lambda v: float(v) if v is not None else None              # noqa: E731
    return {"id": str(c["id"]), "modality": c["modality"], "started_at": c["started_at"].isoformat(),
            "duration_min": num(c["duration_min"]), "distance_km": num(c["distance_km"]), "incline_pct": num(c["incline_pct"]),
            "speed_kmh": num(c["speed_kmh"]), "intensity": c["intensity"],
            "workout_session_id": c["workout_session_id"] and str(c["workout_session_id"]),
            "capture_method": c["capture_method"], "voided": c["voided_at"] is not None,
            "notes": cipher.decrypt(c["notes_enc"]) if c["notes_enc"] is not None and cipher is not None else None,
            "pain": await _pain_of(conn, c["id"])}


def _same(stored: Any, view: dict[str, Any], body: CardioIn, cipher: Any) -> bool:
    want = body.model_dump(include=set(FIELDS))
    got = {k: stored[k] for k in FIELDS}
    for k in ("duration_min", "distance_km", "incline_pct", "speed_kmh"):
        got[k] = float(got[k]) if got[k] is not None else None
        want[k] = round(want[k], 1 if k != "distance_km" else 2) if want[k] is not None else None
    pain = wr._pain_row(body.pain)
    told = None if pain["pain_score"] is None else {"score": pain["pain_score"], "region": pain["pain_region"],
                                                     "quality": pain["pain_quality"]}
    return (got == want and stored["idempotency_key"] == body.idempotency_key and stored["supersedes_id"] == body.replaces_id
            and view["pain"] == told and view["notes"] == body.notes)


async def _open_session(conn, session_id: UUID | None) -> None:
    if session_id is None:
        return
    ws = await conn.fetchrow("SELECT status FROM workout_sessions WHERE id = $1 AND voided_at IS NULL", session_id)
    if ws is None:
        raise wr._refuse("session_unknown", "This session has not arrived yet: send the queue in order.")
    if ws["status"] != "in_progress":
        raise wr._refuse("session_closed", f"This session is {ws['status']}: correct its cardio from your log instead.",
                         use="/api/v1/facts/cardio_sessions/{id}/correct")


async def _gate(conn, user: UUID) -> str | None:
    r = await _read_plan(conn, user)
    return r.facts.blocked if r.facts and r.facts.blocked in NOTICE else None


async def _answer(conn, user: UUID, c: Any, d: Deps, note_effect: dict[str, Any] | None = None) -> dict[str, Any]:
    view = await _view(conn, c, d.cipher)
    p = view["pain"]
    effect = None
    if p is not None:
        s = {"pain_score": p["score"], "pain_region": p["region"], "pain_quality": p["quality"]}
        if c["workout_session_id"] is not None:
            effect = await wr._pain_effect(conn, user, c["workout_session_id"], s)
        elif wr.red_reason(p["score"], p["region"]):
            effect = {"level": "red", "text": wr.STOP_TEXT, "next_action": wr.SAFETY_ACTION, "swaps": []}
        elif await wr._hold_active(conn, user):
            effect = {"level": "on_hold", "text": compose.HOLD_TEXT, "next_action": wr.SAFETY_ACTION, "swaps": []}
        elif wr.flags(p["score"], p["quality"]):
            effect = {"level": "swap", "text": compose.PAIN_RELIEF_TEXT, "next_action": None, "swaps": []}
        else:
            effect = {"level": "noted", "text": None, "next_action": None, "swaps": []}
    own = p is not None and red_reason(p["score"], p["region"]) is not None
    gate = await _gate(conn, user)
    out = {**view, "after_hold": not own and await wr._hold_active(conn, user),
           "notice": NOTICE[gate] if gate and not own else None, "pain_effect": effect}
    if c["notes_enc"] is not None:
        out["note_effect"] = note_effect or wr._note_effect(*wr.note_checks(view["notes"] or ""), d)
    return out


@router.put("/{cardio_id}")
async def put_cardio(cardio_id: UUID, body: CardioIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Stores a cardio entry under the phone's id. To change one, send a new id with replaces_id."""
    async with user_tx(d.db.api, user) as conn:
        await wr._lock(conn, user)
        stored = await conn.fetchrow("SELECT * FROM cardio_sessions WHERE user_id = $1 AND (id = $2 OR idempotency_key = $3) "
                                     "ORDER BY id = $2 DESC LIMIT 1", user, cardio_id, body.idempotency_key)
        if stored is not None:
            view = await _view(conn, stored, d.cipher)
            if stored["id"] != cardio_id or not _same(stored, view, body, d.cipher):
                raise wr._refuse("id_conflict", "This id or key was already used for a different entry.")
            return await _answer(conn, user, stored, d)                 # the same entry again
        start = wr._when(body.started_at, "started_at")
        if start < wr._now() - wr.RULES["oldest_start"]:
            raise wr._refuse("bad_time", "started_at is more than 7 days ago.", 422)
        pain = wr._pain_row(body.pain)
        if body.notes is not None and d.cipher is None:
            raise wr._refuse("notes_unavailable", "Notes cannot be saved on this server (no encryption key).", 503)
        await _open_session(conn, body.workout_session_id)
        old = None
        if body.replaces_id is not None:
            old = await conn.fetchrow("SELECT * FROM cardio_sessions WHERE id = $1 AND user_id = $2", body.replaces_id, user)
            if old is None:
                raise wr._refuse("replaces_unknown", "The entry to replace is not yours or has not arrived.", 422)
            if old["voided_at"] is not None:
                raise wr._refuse("replaces_gone", "The entry to replace was already removed or replaced.")
            if old["workout_session_id"] != body.workout_session_id:
                raise wr._refuse("bad_cardio", "A replacement stays where the entry was (in its session or on its own).", 422)
        old_pain = await _pain_of(conn, old["id"]) if old is not None else None
        note_hold, note_codes = wr.note_checks(body.notes) if body.notes else (None, ())
        try:
            async with conn.transaction():
                if old is not None:
                    await conn.execute("UPDATE cardio_sessions SET voided_at = now() WHERE id = $1", old["id"])
                    await _void_pain(conn, old["id"])
                await conn.execute(
                    "INSERT INTO cardio_sessions (id, user_id, modality, started_at, duration_min, distance_km, incline_pct, "
                    "speed_kmh, intensity, workout_session_id, idempotency_key, notes_enc, capture_method, supersedes_id) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'form',$13)",
                    cardio_id, user, body.modality, start, round(body.duration_min, 1), body.distance_km, body.incline_pct,
                    body.speed_kmh, body.intensity, body.workout_session_id, body.idempotency_key,
                    d.cipher.encrypt(body.notes) if body.notes else None, body.replaces_id)
        except asyncpg.UniqueViolationError:            # an id someone else's row has
            raise wr._refuse("id_conflict", "This id or key was already used for a different entry.")
        if pain["pain_score"] is not None:
            await conn.execute(
                "INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, intensity, quality, provoking_movements, "
                "capture_method, source_cardio_id) VALUES ($1, $2, $3, 'pain', $4, $5, '{}', 'form', $6)",
                user, start, pain["pain_region"], pain["pain_score"], pain["pain_quality"], cardio_id)
            reason = red_reason(pain["pain_score"], pain["pain_region"])
            told = {"score": pain["pain_score"], "region": pain["pain_region"], "quality": pain["pain_quality"]}
            if reason and told != old_pain:              # the same pain sent again with an edit adds no second hold, as with a set
                await conn.fetchval("SELECT workout_safety_event($1, $2, $3, NULL, $4, $5)", user, cardio_id, reason,
                                    d.settings.engine_version, d.settings.rules_version)
        old_note = old is not None and old["notes_enc"] is not None and d.cipher.decrypt(old["notes_enc"]) == body.notes
        if (note_hold or note_codes) and not old_note:                  # the same note again adds nothing
            await conn.fetchval("SELECT workout_safety_event($1, $2, $3, $4, $5, $6)", user, cardio_id, note_hold,
                                list(note_codes), d.settings.engine_version, d.settings.rules_version)
        row = await conn.fetchrow("SELECT * FROM cardio_sessions WHERE id = $1", cardio_id)
        return await _answer(conn, user, row, d, wr._note_effect(note_hold, note_codes, d) if body.notes else None)


async def _void_pain(conn, cardio_id: UUID) -> None:
    """A removed or replaced entry takes its pain report with it. Its hold stays: only a Confirm card lifts one."""
    await conn.execute("UPDATE symptom_reports SET voided_at = now() WHERE source_cardio_id = $1 AND voided_at IS NULL", cardio_id)


@router.delete("/{cardio_id}", status_code=204)
async def delete_cardio(cardio_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> Response:
    """Removes an entry (it is voided) with its pain report. Removing it again answers the same."""
    async with user_tx(d.db.api, user) as conn:
        await wr._lock(conn, user)
        c = await conn.fetchrow("SELECT id, voided_at, workout_session_id FROM cardio_sessions WHERE id = $1 AND user_id = $2",
                                cardio_id, user)
        if c is None:
            raise HTTPException(404)
        if c["voided_at"] is None:
            await _open_session(conn, c["workout_session_id"])
            await conn.execute("UPDATE cardio_sessions SET voided_at = now() WHERE id = $1", cardio_id)
            await _void_pain(conn, cardio_id)
    return Response(status_code=204)


@router.get("")
async def list_cardio(days: int = Query(7, ge=1, le=28), user: UUID = Depends(current_user),
                      d: Deps = Depends(deps)) -> dict[str, Any]:
    """Current entries from chat and the logger over the last `days` days, newest first, and the last 7 days' minutes by
    intensity (cardio.weekly_load). Minutes only: never a calorie figure."""
    async with user_tx(d.db.api, user) as conn:
        rows = await conn.fetch("SELECT * FROM cardio_sessions WHERE user_id = $1 AND voided_at IS NULL AND started_at >= $2 "
                                "ORDER BY started_at DESC, id", user, wr._now() - timedelta(days=max(days, 7)))
        week = wr._now() - timedelta(days=7)
        shown = [r for r in rows if r["started_at"] >= wr._now() - timedelta(days=days)]
        return {"entries": [await _view(conn, r, d.cipher) for r in shown],
                "weekly_load": cardio.weekly_load([(r["intensity"], r["duration_min"]) for r in rows if r["started_at"] >= week])}


async def session_cardio(conn, session_id: UUID, cipher: Any) -> list[dict[str, Any]]:
    """The cardio entries of a workout session, oldest first (GET /workouts/{id}, so the phone can resume)."""
    rows = await conn.fetch("SELECT * FROM cardio_sessions WHERE workout_session_id = $1 AND voided_at IS NULL "
                            "ORDER BY started_at, id", session_id)
    return [await _view(conn, r, cipher) for r in rows]

