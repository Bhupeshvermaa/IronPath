"""Sleep, weight, and how the user feels, logged without chat (decided 23 and 24 Dec 2026). No model is called.

The app makes the id: the same id and content answers the same and writes nothing, other content is a 409. An entry is
never changed in place: an edit is a new id with replaces_id (the old one is voided in the same transaction), and
DELETE /facts/... removes one. The rows go into the tables chat writes too, so every reader sees both.

One weight a day of each kind (before food in the morning, after a workout, evening, other) and one night's sleep a day,
counting what chat stored: a second one is refused and names the first (already_logged), so the app can ask before it
replaces it. The kind is always the user's own answer, never read from the clock: only the first two feed the trend.

Energy, stress and broken sleep can change during the day, so a second answer is no duplicate: the newest counts
(retrieve.today_recovery), and an entry holds only what was answered in it.

All are facts, so they are stored during a hold, a pending clearance, pregnancy and supportive mode. The answer is the
entry alone: never a trend or a comparison. In supportive mode a refusal does not repeat the earlier weight, and the
day's list leaves every weight's kg out.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..db import user_tx
from ..pipeline.orchestrator import Deps
from ..pipeline.retrieve import today_recovery
from .routes import current_user, deps
from .workout_routes import _lock, _refuse, _when

router = APIRouter(prefix="/api/v1/log")

# Chat's own ranges (record_extracted_fact, 0007). Today and the 6 days before it, as for meals.
RULES = {"kg": (25, 350), "sleep_hours": (0, 16), "days_back": 6}
KINDS = {"morning_fasted": "morning weight", "post_workout": "post-workout weight", "evening": "evening weight",
         "unspecified": "weight"}
# Told with the same night, kept when only its hours are edited.
KEPT = ("sleep_quality", "sleep_fragmented", "energy", "stress")
KEPT_WORDS = dict(zip(KEPT, ("sleep quality", "broken sleep", "energy", "stress")))
FEELING = ("energy", "stress", "sleep_fragmented")
Feeling = Literal["energy", "stress", "sleep_fragmented"]
CONTENT = ("sleep_hours", "sleep_quality", "sleep_fragmented", "bed_time", "wake_time", "energy", "stress", "notes")


class FeelingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: date
    energy: int | None = Field(None, ge=1, le=5, strict=True)          # 1 is very low, 5 is very high, for both
    stress: int | None = Field(None, ge=1, le=5, strict=True)
    sleep_fragmented: bool | None = Field(None, strict=True)

    @model_validator(mode="after")
    def something(self) -> "FeelingIn":
        if all(getattr(self, k) is None for k in FEELING):
            raise ValueError("answer at least one")
        return self


class WeightIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kg: float = Field(ge=RULES["kg"][0], le=RULES["kg"][1], allow_inf_nan=False)
    measured_at: datetime
    series: Literal["morning_fasted", "post_workout", "evening", "unspecified"]
    replaces_id: UUID | None = None


class SleepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hours: float = Field(ge=RULES["sleep_hours"][0], le=RULES["sleep_hours"][1], allow_inf_nan=False)
    date: date                                   # the day the user woke up
    replaces_id: UUID | None = None


def _weight(r: Any) -> dict[str, Any]:
    return {"id": str(r["id"]), "kg": float(r["value"]), "measured_at": r["measured_at"].isoformat(),
            "date": r["local_date"].isoformat(), "series": r["series"], "voided": r["voided_at"] is not None}


def _sleep(r: Any) -> dict[str, Any]:
    return {"id": str(r["id"]), "hours": float(r["sleep_hours"]), "date": r["local_date"].isoformat(),
            "voided": r["voided_at"] is not None}


async def _check_day(conn, tz: str, day: date) -> None:
    today = await conn.fetchval("SELECT (now() AT TIME ZONE $1)::date", tz)
    if not today - timedelta(days=RULES["days_back"]) <= day <= today:
        raise _refuse("bad_time", "Only today and the 6 days before it can be logged.", 422)


def _current(old: Any) -> Any:
    if old is None:
        raise _refuse("replaces_unknown", "The entry to replace is not yours or has not arrived.", 422)
    if old["voided_at"] is not None:
        raise _refuse("replaces_gone", "The entry to replace was already removed or replaced.")
    return old


CONFLICT = ("id_conflict", "This id was already used for a different entry.")


async def _supportive(conn, user: UUID) -> bool:
    return await conn.fetchval("SELECT nutrition_mode = 'supportive' FROM users WHERE id = $1", user)


@router.get("/day")
async def get_day(asked: date | None = Query(None, alias="date"), user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """One day's current nights and weights, chat's included, the newest first, and the newest answer to how the user feels;
    today when no date is given. told_with: what
    was told in the same entry as a night, and goes with it when it is removed."""
    async with user_tx(d.db.api, user) as conn:
        tz = await conn.fetchval("SELECT timezone FROM users WHERE id = $1", user)
        today = await conn.fetchval("SELECT (now() AT TIME ZONE $1)::date", tz)
        day = asked or today
        await _check_day(conn, tz, day)
        nights = await conn.fetch("SELECT * FROM recovery_logs WHERE user_id = $1 AND local_date = $2 AND voided_at IS NULL "
                                  "AND sleep_hours IS NOT NULL ORDER BY recorded_at DESC, id DESC", user, day)
        weights = [_weight(r) for r in await conn.fetch(
            "SELECT * FROM measurements WHERE user_id = $1 AND metric = 'body_weight' AND local_date = $2 AND voided_at IS NULL "
            "ORDER BY measured_at DESC, recorded_at DESC, id DESC", user, day)]
        now = await today_recovery(conn, user, day)
        if await _supportive(conn, user):
            for w in weights:
                w.pop("kg")
    return {"date": day.isoformat(), "today": today.isoformat(), "timezone": tz, "limits": {k: list(RULES[k]) for k in ("kg", "sleep_hours")},
            "sleep": [{**_sleep(r), "told_with": [KEPT_WORDS[k] for k in KEPT if r[k] is not None]} for r in nights],
            "feeling": {k: {"value": now[k], "id": str(now[f"{k}_id"])} if now[k] is not None else None for k in FEELING}, "weights": weights}


@router.put("/weight/{entry_id}")
async def put_weight(entry_id: UUID, body: WeightIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    kg = round(body.kg, 2)
    async with user_tx(d.db.api, user) as conn:
        tz = await _lock(conn, user)
        r = await conn.fetchrow("SELECT * FROM measurements WHERE id = $1", entry_id)
        if r is not None:
            if (r["metric"], float(r["value"]), r["measured_at"], r["series"], r["supersedes_id"]) != (
                    "body_weight", kg, body.measured_at, body.series, body.replaces_id):
                raise _refuse(*CONFLICT)
            return _weight(r)                                           # the same entry again
        at = _when(body.measured_at, "measured_at")
        day = await conn.fetchval("SELECT ($1::timestamptz AT TIME ZONE $2)::date", at, tz)
        await _check_day(conn, tz, day)
        old = None
        if body.replaces_id is not None:
            old = _current(await conn.fetchrow("SELECT * FROM measurements WHERE id = $1 AND metric = 'body_weight'", body.replaces_id))
        if old is None or (old["local_date"], old["series"]) != (day, body.series):
            first = await conn.fetchrow(
                "SELECT * FROM measurements WHERE user_id = $1 AND metric = 'body_weight' AND voided_at IS NULL "
                "AND local_date = $2 AND series = $3::weight_series ORDER BY recorded_at DESC, id DESC LIMIT 1", user, day, body.series)
            if first is not None:
                known = _weight(first)
                if await _supportive(conn, user):
                    known.pop("kg")
                raise _refuse("already_logged", f"You already logged a {KINDS[body.series]} for this day.", existing=known)
        try:
            async with conn.transaction():
                if old is not None:
                    await conn.execute("UPDATE measurements SET voided_at = now() WHERE id = $1", old["id"])
                # conditions stay: sign-up finds its own weight by them
                r = await conn.fetchrow(
                    "INSERT INTO measurements (id, user_id, metric, value, unit, measured_at, local_date, series, conditions, "
                    "capture_method, supersedes_id) VALUES ($1,$2,'body_weight',$3,'kg',$4,$5,$6,$7,'form',$8) RETURNING *",
                    entry_id, user, kg, at, day, body.series, old["conditions"] if old is not None else {}, body.replaces_id)
        except asyncpg.UniqueViolationError:                            # an id someone else's row has
            raise _refuse(*CONFLICT)
        return _weight(r)


@router.put("/sleep/{entry_id}")
async def put_sleep(entry_id: UUID, body: SleepIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    hours = round(body.hours, 1)
    async with user_tx(d.db.api, user) as conn:
        tz = await _lock(conn, user)
        r = await conn.fetchrow("SELECT * FROM recovery_logs WHERE id = $1", entry_id)
        if r is not None:
            if r["sleep_hours"] is None or (float(r["sleep_hours"]), r["local_date"], r["supersedes_id"]) != (hours, body.date, body.replaces_id):
                raise _refuse(*CONFLICT)
            return _sleep(r)                                            # the same entry again
        await _check_day(conn, tz, body.date)
        rows = await conn.fetch("SELECT * FROM recovery_logs WHERE user_id = $1 AND local_date = $2 AND voided_at IS NULL "
                                "ORDER BY recorded_at DESC, id DESC", user, body.date)
        old, kept = None, {}
        if body.replaces_id is not None:
            old = _current(await conn.fetchrow("SELECT * FROM recovery_logs WHERE id = $1 AND sleep_hours IS NOT NULL", body.replaces_id))
            if old["local_date"] != body.date:
                raise _refuse("bad_day", "An edited night stays on its day. Remove it and log the other day instead.", 422)
            # The new row is the newest, so a value told again since then must not be brought back by it.
            newer = rows[:[r["id"] for r in rows].index(old["id"])]
            kept = {k: old[k] for k in KEPT if all(r[k] is None for r in newer)}
        elif first := next((r for r in rows if r["sleep_hours"] is not None), None):
            raise _refuse("already_logged", "You already logged your sleep for this day.", existing=_sleep(first))
        try:
            async with conn.transaction():
                if old is not None:
                    await conn.execute("UPDATE recovery_logs SET voided_at = now() WHERE id = $1", old["id"])
                r = await conn.fetchrow(
                    "INSERT INTO recovery_logs (id, user_id, local_date, sleep_hours, sleep_quality, sleep_fragmented, energy, stress, "
                    "capture_method, supersedes_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'form',$9) RETURNING *",
                    entry_id, user, body.date, hours, *(kept.get(k) for k in KEPT), body.replaces_id)
        except asyncpg.UniqueViolationError:
            raise _refuse(*CONFLICT)
        return _sleep(r)


@router.put("/feeling/{entry_id}")
async def put_feeling(entry_id: UUID, body: FeelingIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    async with user_tx(d.db.api, user) as conn:
        tz = await _lock(conn, user)
        r = await conn.fetchrow("SELECT * FROM recovery_logs WHERE id = $1", entry_id)
        if r is None:
            await _check_day(conn, tz, body.date)
            try:
                async with conn.transaction():
                    r = await conn.fetchrow(
                        "INSERT INTO recovery_logs (id, user_id, local_date, energy, stress, sleep_fragmented, capture_method) "
                        "VALUES ($1,$2,$3,$4,$5,$6,'form') RETURNING *", entry_id, user, body.date, *(getattr(body, k) for k in FEELING))
            except asyncpg.UniqueViolationError:                        # an id someone else's row has
                raise _refuse(*CONFLICT)
        elif (r["local_date"], *(r[k] for k in CONTENT)) != (body.date, *(getattr(body, k, None) for k in CONTENT)):
            raise _refuse(*CONFLICT)
        return {"id": str(r["id"]), "date": r["local_date"].isoformat(), **{k: r[k] for k in FEELING}, "voided": r["voided_at"] is not None}


@router.delete("/feeling/{entry_id}/{name}", status_code=204)
async def remove_feeling(entry_id: UUID, name: Feeling, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> None:
    """Takes one answer out of its whole day, so an older one does not come back in its place. entry_id: the entry the user saw
    it in; when that is no longer the newest answer, nothing is removed (404) and the app loads the day again. An entry can
    hold more (chat's "slept 5 hours, energy 2"): it is replaced by a copy without the answer, told at the same moment, so
    the copy never counts as newer than what was told since."""
    async with user_tx(d.db.api, user) as conn:
        await _lock(conn, user)
        day = await conn.fetchval("SELECT local_date FROM recovery_logs WHERE id = $1 AND user_id = $2 AND voided_at IS NULL", entry_id, user)
        if day is None or (await today_recovery(conn, user, day))[f"{name}_id"] != entry_id:
            raise HTTPException(404)
        for r in await conn.fetch(f"UPDATE recovery_logs SET voided_at = now() WHERE user_id = $1 AND local_date = $2 AND voided_at IS NULL "
                                  f"AND {name} IS NOT NULL RETURNING *", user, day):
            left = {k: r[k] for k in CONTENT if k != name and r[k] is not None}
            if left:
                cols = ", ".join(left)
                await conn.execute(
                    f"INSERT INTO recovery_logs (user_id, local_date, recorded_at, capture_method, supersedes_id, {cols}) "
                    f"VALUES ($1,$2,$3,'form',$4,{', '.join(f'${i + 5}' for i in range(len(left)))})",
                    user, day, r["recorded_at"], r["id"], *left.values())
