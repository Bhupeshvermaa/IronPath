"""The meal logger (slice 1, 0031; decided 22 Dec 2026): find a food, then log, edit or delete a meal. No model is called and
no calorie or macro figure is returned, in any nutrition mode.

A meal is a fact: it is always stored, during a safety hold, a pending clearance or pregnancy too, and a food that breaks
the user's diet rules only gets a quiet note. The phone makes the id and the idempotency key (offline): the same id and
content answers the same and writes nothing, other content is a 409. A meal is never changed in place: an edit is a new id
with replaces_id (the old one is voided with its foods in the same transaction), and DELETE voids it. The meal told in chat
may be replaced the same way, so it is not counted twice.

A note is stored encrypted. It and the names of foods that are not in the table are checked for red flags and strong
eating cues (domain/meals.py), which act through workout_safety_event(). A name that is flagged is stored encrypted too.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..db import user_tx
from ..domain import meals, supplements
from ..pipeline.orchestrator import Deps
from . import workout_routes as wr
from .routes import current_user, deps

router = APIRouter(prefix="/api/v1/nutrition")

STOP_TEXT = ("Something in this meal entry may need a doctor's check, so training and cardio are paused until then. If you "
             "have symptoms now or they get worse, get urgent medical help.")
PRODUCT_HINT = "If you take this product, tell the coach in chat so it can help properly."


# ---------- foods ----------
async def _foods(conn, ids: list[UUID] | None = None) -> list[asyncpg.Record]:
    return await conn.fetch("SELECT id, name, aliases, category, kind, state, food_groups, contains, household_units, note FROM foods "
                            "WHERE source <> 'custom' AND ($1::uuid[] IS NULL OR id = ANY($1)) ORDER BY name", ids)


def _portion(food: Any) -> dict[str, Any] | None:
    u = food["household_units"] or {}
    return {"label": u["label"], "grams": u["grams"]} if u else None


@router.get("/foods")
async def find_foods(q: str = Query("", max_length=60), user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """The food table by English or Hinglish name; without q all of it, so the phone can search offline. A food with no
    household unit takes grams only. A food's note can speak of calories, so supportive mode leaves it out."""
    async with user_tx(d.db.api, user) as conn:
        supportive = await _supportive(conn, user)
        found = meals.search(await _foods(conn), q)
    return {"foods": [{"id": str(f["id"]), "name": f["name"], "aliases": list(f["aliases"]), "category": f["category"],
                       "kind": f["kind"], "weight_is": f["state"], "portion": _portion(f),
                       "start_with": {"quantity": 1, "unit": "portion"} if _portion(f) else {"quantity": 100, "unit": "g"},
                       "note": None if supportive else f["note"]} for f in found],
            "custom_units": list(meals.CUSTOM_UNITS), "limits": meals.RULES}


async def _supportive(conn, user: UUID) -> bool:
    return bool(await conn.fetchval("SELECT nutrition_mode = 'supportive' FROM users WHERE id = $1", user))


# ---------- meals ----------
class ItemIn(BaseModel):
    """A food from the table (food_id) in grams or portions, or one the user typed (name) with an amount if they gave
    one. assumed: the user left the amount the app filled in, so it is stored as an estimate."""
    model_config = ConfigDict(extra="forbid")
    food_id: UUID | None = None
    name: str | None = Field(default=None, max_length=80)
    quantity: float | None = Field(default=None, ge=0.01, le=meals.RULES["max_grams"], allow_inf_nan=False)
    unit: str | None = None
    assumed: bool = False

    @model_validator(mode="after")
    def _fits(self) -> "ItemIn":
        if self.name is not None:
            self.name = " ".join(self.name.replace("\x00", " ").split())
        if (self.food_id is None) == (not self.name):
            raise ValueError("give either food_id or a name")
        if (self.quantity is None) != (self.unit is None):
            raise ValueError("quantity and unit go together")
        if self.food_id is not None and self.unit not in ("g", "portion"):
            raise ValueError("a food from the table needs an amount in g or portion")
        if self.food_id is None and self.unit is not None and self.unit not in meals.CUSTOM_UNITS:
            raise ValueError(f"unit must be one of {', '.join(meals.CUSTOM_UNITS)}")
        if self.quantity is not None:
            self.quantity = round(self.quantity, 2)
            if self.quantity > meals.largest(self.unit or ""):
                raise ValueError(f"at most {meals.largest(self.unit or '')} {self.unit}")
        return self


class MealIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=200)
    eaten_at: datetime
    meal_slot: Literal["breakfast", "lunch", "dinner", "snack", "pre_workout", "post_workout"]
    items: list[ItemIn] = Field(min_length=1, max_length=meals.RULES["max_items"])
    replaces_id: UUID | None = None
    notes: str | None = Field(default=None, min_length=1, max_length=wr.NOTE_MAX)


def _told(x: ItemIn) -> tuple[Any, ...]:
    """An item as it is stored, to tell the same meal sent again from another one."""
    return (x.food_id, x.name if x.food_id is None else None, x.quantity, x.unit,
            "estimate" if x.assumed or x.quantity is None else "user_fact")


async def _views(conn, user: UUID, logs: list[Any], cipher: Any) -> list[dict[str, Any]]:
    """Meals as their owner sees them: names and notes decrypted, and the diet notes for each meal's own day."""
    ids = [m["id"] for m in logs]
    items = await conn.fetch("SELECT * FROM food_log_items WHERE food_log_id = ANY($1::uuid[]) ORDER BY position, id", ids)
    table = {f["id"]: f for f in await _foods(conn, [i["food_id"] for i in items if i["food_id"]])}
    rules = await conn.fetch("SELECT rule_type, value, strictness FROM diet_rules WHERE user_id = $1 AND voided_at IS NULL "
                             "AND active", user)
    supportive = await _supportive(conn, user)
    read = lambda blob: cipher.decrypt(blob) if blob is not None and cipher is not None else None         # noqa: E731
    out = []
    for m in logs:
        foods, named = [], []
        for i in (x for x in items if x["food_log_id"] == m["id"] and (x["voided_at"] is None or m["voided_at"] is not None)):
            food = table.get(i["food_id"])
            name = i["food_name"] or read(i["food_name_enc"])
            foods.append({"food_id": i["food_id"] and str(i["food_id"]), "name": name,
                          "quantity": float(i["quantity"]) if i["quantity"] is not None else None, "unit": i["unit"],
                          "portion": _portion(food) if food and i["unit"] == "portion" else None,
                          "grams": float(i["grams"]) if i["grams"] is not None else None,
                          "amount_is": None if i["quantity"] is None else "assumed" if i["quantity_provenance"] == "estimate"
                          else "yours", "custom": i["food_id"] is None})
            named.append({"name": name or "This food", "food": food})
        out.append({"id": str(m["id"]), "eaten_at": m["eaten_at"].isoformat(), "local_date": m["local_date"].isoformat(),
                    "meal_slot": m["meal_slot"], "capture_method": m["capture_method"], "text": m["raw_text"], "items": foods,
                    "notes": read(m["notes_enc"]), "voided": m["voided_at"] is not None,
                    "diet_notes": meals.diet_notes(named, rules, m["local_date"].isoweekday(), supportive)})
    return out


def _texts(view: dict[str, Any]) -> tuple[str | None, list[str]]:
    return view["notes"], [i["name"] for i in view["items"] if i["custom"] and i["name"]]


def _effect(view: dict[str, Any], d: Deps) -> dict[str, Any] | None:
    """What the note and the typed names meant, worked out from the stored meal, so the same call again says the same."""
    note, names = _texts(view)
    hold, codes = meals.checks(note, names)
    product = any(supplements.weight_control(n) for n in names)
    if not (note or hold or codes or product):
        return None
    effect = wr._note_effect(hold, codes, d)
    return {**effect, "text": STOP_TEXT if hold else effect["text"], "hint": PRODUCT_HINT if product else effect["hint"]}


async def _answer(conn, user: UUID, log: Any, d: Deps) -> dict[str, Any]:
    view = (await _views(conn, user, [log], d.cipher))[0]
    return {**view, "note_effect": _effect(view, d)}


def _same(stored: Any, view: dict[str, Any], body: MealIn) -> bool:
    items = [(i["food_id"] and UUID(i["food_id"]), i["name"] if i["custom"] else None, i["quantity"], i["unit"],
              "user_fact" if i["amount_is"] == "yours" else "estimate") for i in view["items"]]
    return (stored["idempotency_key"] == body.idempotency_key and stored["eaten_at"] == body.eaten_at
            and stored["meal_slot"] == body.meal_slot and stored["supersedes_id"] == body.replaces_id
            and view["notes"] == body.notes and items == [_told(x) for x in body.items])


async def _grams(conn, body: MealIn) -> tuple[dict[UUID, Any], list[float | None]]:
    table = {f["id"]: f for f in await _foods(conn, [x.food_id for x in body.items if x.food_id])}
    out: list[float | None] = []
    for x in body.items:
        if x.food_id is None:
            out.append(x.quantity if x.unit == "g" else None)
            continue
        if x.food_id not in table:
            raise wr._refuse("food_unknown", "This food is not in the food table.", 422)
        portion = _portion(table[x.food_id])
        if x.unit == "portion" and portion is None:
            raise wr._refuse("no_portion", f"{table[x.food_id]['name']} has no household unit: give its weight in grams.", 422)
        out.append(round(x.quantity * (portion["grams"] if x.unit == "portion" and portion else 1), 2))
    return table, out


@router.put("/food-logs/{log_id}")
async def put_meal(log_id: UUID, body: MealIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Stores a meal with its foods under the phone's id. To change one, send the whole meal as a new id with replaces_id."""
    async with user_tx(d.db.api, user) as conn:
        tz = await wr._lock(conn, user)
        eaten = wr._when(body.eaten_at, "eaten_at")
        stored = await conn.fetchrow("SELECT * FROM food_logs WHERE user_id = $1 AND (id = $2 OR idempotency_key = $3) "
                                     "ORDER BY id = $2 DESC LIMIT 1", user, log_id, body.idempotency_key)
        if stored is not None:
            answer = await _answer(conn, user, stored, d)
            if stored["id"] != log_id or not _same(stored, answer, body):
                raise wr._refuse("id_conflict", "This id or key was already used for a different meal.")
            return answer                                               # the same meal again
        if eaten < wr._now() - wr.RULES["oldest_start"]:
            raise wr._refuse("bad_time", "eaten_at is more than 7 days ago.", 422)
        table, grams = await _grams(conn, body)
        names = [x.name for x in body.items if x.food_id is None and x.name]
        hidden = {n for n in names if meals.private(n)}
        if (body.notes or hidden) and d.cipher is None:
            raise wr._refuse("notes_unavailable", "This cannot be saved on this server (no encryption key).", 503)
        before: tuple[str | None, list[str]] = (None, [])
        if body.replaces_id is not None:
            old = await conn.fetchrow("SELECT * FROM food_logs WHERE id = $1 AND user_id = $2", body.replaces_id, user)
            if old is None:
                raise wr._refuse("replaces_unknown", "The meal to replace is not yours or has not arrived.", 422)
            if old["voided_at"] is not None:
                raise wr._refuse("replaces_gone", "The meal to replace was already removed or replaced.")
            before = _texts((await _views(conn, user, [old], d.cipher))[0])
        try:
            async with conn.transaction():
                if body.replaces_id is not None:                        # 0031 voids its foods with it
                    await conn.execute("UPDATE food_logs SET voided_at = now() WHERE id = $1", body.replaces_id)
                await conn.execute(
                    "INSERT INTO food_logs (id, user_id, eaten_at, local_date, meal_slot, idempotency_key, notes_enc, "
                    "capture_method, supersedes_id) VALUES ($1,$2,$3,$4,$5,$6,$7,'form',$8)", log_id, user, eaten,
                    eaten.astimezone(ZoneInfo(tz)).date(), body.meal_slot, body.idempotency_key,
                    d.cipher.encrypt(body.notes) if body.notes else None, body.replaces_id)
        except asyncpg.UniqueViolationError:            # an id someone else's row has
            raise wr._refuse("id_conflict", "This id or key was already used for a different meal.")
        for n, (x, weight) in enumerate(zip(body.items, grams), 1):
            food_id, name, quantity, unit, source = _told(x)
            name = table[food_id]["name"] if food_id else name
            await conn.execute(
                "INSERT INTO food_log_items (user_id, food_log_id, food_id, food_name, food_name_enc, quantity, unit, grams, "
                "quantity_provenance, position, capture_method) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,'form')",
                user, log_id, food_id, None if name in hidden and not food_id else name,
                d.cipher.encrypt(name) if name in hidden and not food_id else None, quantity, unit, weight, source, n)
        # what the replaced meal already said adds nothing a second time
        hold, codes = meals.checks(body.notes if body.notes != before[0] else None, [n for n in names if n not in before[1]])
        if hold or codes:
            await conn.fetchval("SELECT workout_safety_event($1, $2, $3, $4, $5, $6)", user, log_id, hold, list(codes),
                                d.settings.engine_version, d.settings.rules_version)
        return await _answer(conn, user, await conn.fetchrow("SELECT * FROM food_logs WHERE id = $1", log_id), d)


@router.delete("/food-logs/{log_id}", status_code=204)
async def delete_meal(log_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> Response:
    """Removes a meal with its foods (they are voided). Removing it again answers the same. A hold it added stays."""
    async with user_tx(d.db.api, user) as conn:
        await wr._lock(conn, user)
        if await conn.fetchval("SELECT 1 FROM food_logs WHERE id = $1 AND user_id = $2", log_id, user) is None:
            raise HTTPException(404)
        await conn.execute("UPDATE food_logs SET voided_at = now() WHERE id = $1 AND voided_at IS NULL", log_id)
    return Response(status_code=204)


@router.get("/food-logs")
async def day_meals(day: date | None = Query(None, alias="date"), user: UUID = Depends(current_user),
                    d: Deps = Depends(deps)) -> dict[str, Any]:
    """One day's meals from the phone and from chat, in the order they were eaten; without a date, today."""
    async with user_tx(d.db.api, user) as conn:
        day = day or await conn.fetchval("SELECT (now() AT TIME ZONE timezone)::date FROM users WHERE id = $1", user)
        logs = await conn.fetch("SELECT * FROM food_logs WHERE user_id = $1 AND local_date = $2 AND voided_at IS NULL "
                                "ORDER BY eaten_at, recorded_at, id", user, day)
        return {"date": day.isoformat(), "meals": await _views(conn, user, logs, d.cipher)}
