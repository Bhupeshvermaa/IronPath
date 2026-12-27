"""The meal logger (0031; decided 22 Dec 2026): find a food, then log, edit or delete a meal, and see the day's total. No model
is called. Only GET /day gives calorie or macro figures, worked out on each read (domain/nutrition_day.py) and never in
supportive mode; no other route here does, in any mode.

A meal is a fact: it is always stored, during a safety hold, a pending clearance or pregnancy too, and a food that breaks
the user's diet rules only gets a quiet note. The phone makes the id and the idempotency key (offline): the same id and
content answers the same and writes nothing, other content is a 409. A meal is never changed in place: an edit is a new id
with replaces_id (the old one is voided with its foods in the same transaction), and DELETE voids it. The meal told in chat
may be replaced the same way, so it is not counted twice.

A meal can come from a saved meal (saved_meal_id, saved_meal_routes.py) or be copied from the last day its slot was logged.

A note is stored encrypted. It and the names of foods that are not in the table are checked for red flags and strong
eating cues (domain/meals.py), which act through workout_safety_event(). A name that is flagged is stored encrypted too.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..db import user_tx
from ..domain import assessment, meals, nutrition_day, supplements
from ..pipeline.orchestrator import Deps
from ..pipeline.plan_facts import started_target
from . import workout_routes as wr
from .routes import current_user, deps

router = APIRouter(prefix="/api/v1/nutrition")

STOP_TEXT = ("Something in this meal entry may need a doctor's check, so training and cardio are paused until then. If you "
             "have symptoms now or they get worse, get urgent medical help.")
CHAT_MEAL = "a meal you told the coach about"          # stands in for a chat meal's text when it holds a figure
MealSlot = Literal["breakfast", "lunch", "dinner", "snack", "pre_workout", "post_workout"]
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
    household unit takes grams only. several: nothing is called what was typed, so these are the foods named in it, and the
    user may have eaten each. A food's note can speak of calories, so supportive mode leaves it out."""
    async with user_tx(d.db.api, user) as conn:
        supportive = await _supportive(conn, user)
        table = await _foods(conn)
        found = meals.search(table, q)
        several = not found and bool(found := meals.named(table, q))
    return {"foods": [{"id": str(f["id"]), "name": f["name"], "aliases": list(f["aliases"]), "category": f["category"],
                       "kind": f["kind"], "weight_is": f["state"], "portion": _portion(f),
                       "start_with": {"quantity": 1, "unit": "portion"} if _portion(f) else {"quantity": 100, "unit": "g"},
                       "note": None if supportive else f["note"]} for f in found],
            "several": several, "custom_units": list(meals.CUSTOM_UNITS), "limits": meals.RULES}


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
    meal_slot: MealSlot
    items: list[ItemIn] = Field(min_length=1, max_length=meals.RULES["max_items"])
    replaces_id: UUID | None = None
    saved_meal_id: UUID | None = None       # the saved meal it came from; its foods and amounts are still sent, as edited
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
            foods.append({"id": str(i["id"]), "food_id": i["food_id"] and str(i["food_id"]), "name": name,
                          "quantity": float(i["quantity"]) if i["quantity"] is not None else None, "unit": i["unit"],
                          "portion": _portion(food) if food and i["unit"] == "portion" else None,
                          "grams": float(i["grams"]) if i["grams"] is not None else None,
                          "amount_is": None if i["quantity"] is None else "assumed" if i["quantity_provenance"] == "estimate"
                          else "yours", "custom": i["food_id"] is None})
            named.append({"name": name or "This food", "food": food})
        out.append({"id": str(m["id"]), "eaten_at": m["eaten_at"].isoformat(), "local_date": m["local_date"].isoformat(),
                    "meal_slot": m["meal_slot"], "capture_method": m["capture_method"], "text": m["raw_text"], "items": foods,
                    "saved_meal_id": m["saved_meal_id"] and str(m["saved_meal_id"]),
                    "copied_from_log_id": m["copied_from_log_id"] and str(m["copied_from_log_id"]),
                    "notes": read(m["notes_enc"]), "voided": m["voided_at"] is not None,
                    "diet_notes": meals.diet_notes(named, rules, m["local_date"].isoweekday(), supportive)})
    return out


async def _saved_name(conn, log: Any, cipher: Any) -> str | None:
    """The name of the saved meal a meal came from: saving one cannot add a hold, so its name is read when it is logged."""
    if log["saved_meal_id"] is None:
        return None
    return meals.saved_name(await conn.fetchrow("SELECT name, items FROM saved_meals WHERE id = $1", log["saved_meal_id"]), cipher)


def _texts(view: dict[str, Any], saved_name: str | None) -> tuple[str | None, list[str]]:
    return view["notes"], [i["name"] for i in view["items"] if i["custom"] and i["name"]] + ([saved_name] if saved_name else [])


def _effect(view: dict[str, Any], saved_name: str | None, d: Deps) -> dict[str, Any] | None:
    """What the note and the typed names meant, worked out from the stored meal, so the same call again says the same."""
    note, names = _texts(view, saved_name)
    hold, codes = meals.checks(note, names)
    product = any(supplements.weight_control(n) for n in names)
    if not (note or hold or codes or product):
        return None
    effect = wr._note_effect(hold, codes, d)
    return {**effect, "text": STOP_TEXT if hold else effect["text"], "hint": PRODUCT_HINT if product else effect["hint"]}


async def _answer(conn, user: UUID, log: Any, d: Deps) -> dict[str, Any]:
    view = (await _views(conn, user, [log], d.cipher))[0]
    return {**view, "note_effect": _effect(view, await _saved_name(conn, log, d.cipher), d)}


def _same(stored: Any, view: dict[str, Any], body: MealIn) -> bool:
    items = [(i["food_id"] and UUID(i["food_id"]), i["name"] if i["custom"] else None, i["quantity"], i["unit"],
              "user_fact" if i["amount_is"] == "yours" else "estimate") for i in view["items"]]
    return (stored["idempotency_key"] == body.idempotency_key and stored["eaten_at"] == body.eaten_at
            and stored["meal_slot"] == body.meal_slot and stored["supersedes_id"] == body.replaces_id
            and stored["saved_meal_id"] == body.saved_meal_id
            and view["notes"] == body.notes and items == [_told(x) for x in body.items])


async def _grams(conn, items: list[ItemIn]) -> tuple[dict[UUID, Any], list[float | None]]:
    table = {f["id"]: f for f in await _foods(conn, [x.food_id for x in items if x.food_id])}
    out: list[float | None] = []
    for x in items:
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
        table, grams = await _grams(conn, body.items)
        saved_name = None
        if body.saved_meal_id is not None:              # also one removed since: the phone may have logged it offline
            saved = await conn.fetchrow("SELECT name, items FROM saved_meals WHERE id = $1 AND user_id = $2",
                                        body.saved_meal_id, user)
            if saved is None:
                raise wr._refuse("saved_meal_unknown", "This saved meal is not yours or has not arrived.", 422)
            saved_name = meals.saved_name(saved, d.cipher)
        foods = []
        for x, weight in zip(body.items, grams):
            food_id, name, quantity, unit, source = _told(x)
            foods.append(Food(food_id, table[food_id]["name"] if food_id else name, quantity, unit, weight, source,
                              food_id is None and meals.private(name)))
        before: tuple[str | None, list[str]] = (None, [])
        copied_from = None
        if body.replaces_id is not None:
            old = await conn.fetchrow("SELECT * FROM food_logs WHERE id = $1 AND user_id = $2", body.replaces_id, user)
            if old is None:
                raise wr._refuse("replaces_unknown", "The meal to replace is not yours or has not arrived.", 422)
            if old["voided_at"] is not None:
                raise wr._refuse("replaces_gone", "The meal to replace was already removed or replaced.")
            before = _texts((await _views(conn, user, [old], d.cipher))[0], await _saved_name(conn, old, d.cipher))
            copied_from = old["copied_from_log_id"]     # an edited copy still says where it came from
        await _store(conn, user, d, log_id, body, eaten.astimezone(ZoneInfo(tz)).date(), foods, notes=body.notes,
                     replaces_id=body.replaces_id, saved_meal_id=body.saved_meal_id, copied_from=copied_from)
        # what the replaced meal already said adds nothing a second time
        names = [*(f.name for f in foods if f.food_id is None and f.name), *([saved_name] if saved_name else [])]
        await _act(conn, user, d, log_id, body.notes if body.notes != before[0] else None,
                   [n for n in names if n not in before[1]])
        return await _answer(conn, user, await conn.fetchrow("SELECT * FROM food_logs WHERE id = $1", log_id), d)


@dataclass(frozen=True)
class Food:
    """One food as it is stored. private: its name is stored only encrypted."""
    food_id: UUID | None
    name: str | None
    quantity: Any
    unit: str | None
    grams: Any
    source: str
    private: bool


async def _store(conn, user: UUID, d: Deps, log_id: UUID, body: "MealIn | CopyIn", day: date, foods: list[Food], *,
                 notes: str | None = None, replaces_id: UUID | None = None, saved_meal_id: UUID | None = None,
                 copied_from: UUID | None = None) -> None:
    if (notes or any(f.private for f in foods)) and d.cipher is None:
        raise wr._refuse("notes_unavailable", "This cannot be saved on this server (no encryption key).", 503)
    try:
        async with conn.transaction():
            if replaces_id is not None:                                 # 0031 voids its foods with it
                await conn.execute("UPDATE food_logs SET voided_at = now() WHERE id = $1", replaces_id)
            await conn.execute(
                "INSERT INTO food_logs (id, user_id, eaten_at, local_date, meal_slot, idempotency_key, notes_enc, capture_method, "
                "supersedes_id, saved_meal_id, copied_from_log_id) VALUES ($1,$2,$3,$4,$5,$6,$7,'form',$8,$9,$10)",
                log_id, user, body.eaten_at, day, body.meal_slot, body.idempotency_key,
                d.cipher.encrypt(notes) if notes else None, replaces_id, saved_meal_id, copied_from)
    except asyncpg.UniqueViolationError:                # an id someone else's row has
        raise wr._refuse("id_conflict", "This id or key was already used for a different meal.")
    for n, f in enumerate(foods, 1):
        await conn.execute(
            "INSERT INTO food_log_items (user_id, food_log_id, food_id, food_name, food_name_enc, quantity, unit, grams, "
            "quantity_provenance, position, capture_method) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,'form')",
            user, log_id, f.food_id, None if f.private else f.name, d.cipher.encrypt(f.name) if f.private else None,
            f.quantity, f.unit, f.grams, f.source, n)


async def _act(conn, user: UUID, d: Deps, log_id: UUID, note: str | None, names: list[str]) -> None:
    hold, codes = meals.checks(note, names)
    if hold or codes:
        await conn.fetchval("SELECT workout_safety_event($1, $2, $3, $4, $5, $6)", user, log_id, hold, list(codes),
                            d.settings.engine_version, d.settings.rules_version)


# ---------- copying a meal ----------
class CopyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    idempotency_key: str = Field(min_length=8, max_length=200)
    eaten_at: datetime
    meal_slot: MealSlot


async def _source(conn, user: UUID, slot: str, before: date, as_of: datetime) -> list[asyncpg.Record]:
    """That slot's meals on the last day before `before` it was logged, as they stood at as_of. Removed ones do not count."""
    return await conn.fetch(
        "WITH there AS (SELECT * FROM food_logs WHERE user_id = $1 AND meal_slot = $2 AND local_date < $3 AND recorded_at <= $4 "
        "AND (voided_at IS NULL OR voided_at > $4)) "
        "SELECT * FROM there WHERE local_date = (SELECT max(local_date) FROM there) ORDER BY eaten_at, recorded_at, id",
        user, slot, before, as_of)


async def _copied(conn, user: UUID, log: Any, d: Deps) -> dict[str, Any]:
    """The answer to a copy, worked out from what is stored, so the same call again says the same."""
    source = await _source(conn, user, log["meal_slot"], log["local_date"], log["recorded_at"])
    from_day = await conn.fetchval("SELECT local_date FROM food_logs WHERE id = $1", log["copied_from_log_id"])
    with_foods = {r["food_log_id"] for r in await conn.fetch("SELECT DISTINCT food_log_id FROM food_log_items WHERE "
                                                             "food_log_id = ANY($1::uuid[])", [m["id"] for m in source])}
    out = {**await _answer(conn, user, log, d), "copied_from_date": from_day.isoformat(),
           "not_copied": [{"ref": str(m["id"]), "text": m["raw_text"]} for m in source if m["id"] not in with_foods]}
    if await _supportive(conn, user):
        without_figures(out)
        for m in out["not_copied"]:
            m["text"] = nutrition_day.without_figures(m["text"], CHAT_MEAL)
    return out


def without_figures(view: dict[str, Any]) -> None:
    """Supportive mode: a typed food's own figure ("500 kcal shake") is left out of the names and the diet notes."""
    for i in view["items"]:
        name = i["name"]
        i["name"] = nutrition_day.without_figures(name, meals.PRIVATE_FOOD)
        if i["name"] != name:
            for n in view.get("diet_notes", []):
                n["food"], n["text"] = (n[k].replace(name, i["name"]) for k in ("food", "text"))


@router.post("/food-logs/copy")
async def copy_meal(body: CopyIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Logs again what the slot held on the last earlier day it was logged (all of that day's meals in the slot, as one
    meal), and names that day. An assumed amount stays assumed: only the user makes it theirs. The diet notes are for the
    new meal's day. A note is about its own day, so it is not copied. A meal told only in chat has no foods to copy: it is
    named, never guessed at, and an older day is never copied in its place."""
    async with user_tx(d.db.api, user) as conn:
        tz = await wr._lock(conn, user)
        eaten = wr._when(body.eaten_at, "eaten_at")
        stored = await conn.fetchrow("SELECT * FROM food_logs WHERE user_id = $1 AND (id = $2 OR idempotency_key = $3) "
                                     "ORDER BY id = $2 DESC LIMIT 1", user, body.id, body.idempotency_key)
        if stored is not None:
            if ((stored["id"], stored["idempotency_key"], stored["eaten_at"], stored["meal_slot"])
                    != (body.id, body.idempotency_key, eaten, body.meal_slot)
                    or stored["copied_from_log_id"] is None or stored["supersedes_id"] is not None):
                raise wr._refuse("id_conflict", "This id or key was already used for a different meal.")
            return await _copied(conn, user, stored, d)                 # the same copy again
        if eaten < wr._now() - wr.RULES["oldest_start"]:
            raise wr._refuse("bad_time", "eaten_at is more than 7 days ago.", 422)
        day = eaten.astimezone(ZoneInfo(tz)).date()
        slot = body.meal_slot.replace("_", "-")
        source = await _source(conn, user, body.meal_slot, day, await conn.fetchval("SELECT clock_timestamp()"))
        if not source:
            raise wr._refuse("nothing_to_copy", f"There is no earlier {slot} to copy yet.", 404)
        rows = await conn.fetch("SELECT * FROM food_log_items WHERE food_log_id = ANY($1::uuid[]) AND voided_at IS NULL "
                                "ORDER BY array_position($1::uuid[], food_log_id), position, id", [m["id"] for m in source])
        from_day = source[-1]["local_date"].isoformat()
        if not rows:
            plain = await _supportive(conn, user)
            texts = [nutrition_day.without_figures(m["raw_text"], CHAT_MEAL) if plain else m["raw_text"] for m in source]
            raise wr._refuse("only_told_in_chat", f"Your last {slot} was told to the coach in chat, so it has no list of foods to "
                             "copy. Log it here once and you can copy it next time.", copied_from_date=from_day, texts=texts)
        if len(rows) > meals.RULES["max_items"]:
            raise wr._refuse("too_many_foods", f"That day's {slot} has more than {meals.RULES['max_items']} foods, so it can't be "
                             "copied as one meal.", copied_from_date=from_day)
        if d.cipher is None and any(r["food_name_enc"] is not None for r in rows):
            raise wr._refuse("notes_unavailable", "This cannot be saved on this server (no encryption key).", 503)
        foods = [Food(r["food_id"], r["food_name"] or d.cipher.decrypt(r["food_name_enc"]), r["quantity"], r["unit"], r["grams"],
                      r["quantity_provenance"], r["food_name_enc"] is not None or
                      r["food_id"] is None and meals.private(r["food_name"])) for r in rows]
        last = next(m["id"] for m in reversed(source) if m["id"] in {r["food_log_id"] for r in rows})
        await _store(conn, user, d, body.id, body, day, foods, copied_from=last)
        # eaten again, so a typed name is read again, as it is when the same food is logged by hand
        await _act(conn, user, d, body.id, None, [f.name for f in foods if f.food_id is None and f.name])
        return await _copied(conn, user, await conn.fetchrow("SELECT * FROM food_logs WHERE id = $1", body.id), d)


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


def _fact(m: dict[str, Any]) -> dict[str, Any]:
    source = {"yours": "user_fact", "assumed": "estimate", None: None}
    return {"kind": "FACT", "ref": m["id"], "eaten_at": m["eaten_at"], "meal_slot": m["meal_slot"],
            "capture_method": m["capture_method"], "text": m["text"],
            "foods": [{"ref": i["id"], "name": i["name"] or meals.PRIVATE_FOOD, "quantity": i["quantity"], "unit": i["unit"],
                       "portion": i["portion"], "grams": i["grams"], "quantity_provenance": source[i["amount_is"]]}
                      for i in m["items"]]}


def _uncounted(views: list[dict[str, Any]], table: dict[UUID, Any]) -> list[dict[str, Any]]:
    """What has no values: a food the user typed, and a meal with no foods (chat stores only its words)."""
    out = []
    for m in views:
        where = {"meal_ref": m["id"], "meal_slot": m["meal_slot"]}
        if not m["items"]:
            out.append({"type": "meal", "ref": m["id"], "name": m["text"], **where, "why": "Told in chat, with no amounts to count."})
        out += [{"type": "food", "ref": i["id"], "name": i["name"] or meals.PRIVATE_FOOD, **where,
                 "why": "Not in the food table, so there are no values for it."}
                for i in m["items"] if i["custom"] or UUID(i["food_id"]) not in table]
    return out


async def _remaining(conn, user: UUID, eaten: dict[str, nutrition_day.Range] | None, partial: bool) -> dict[str, Any]:
    """Today's target as far as the plan screen shows it (plan_facts.started_target, the one reader), less what was eaten.
    eaten: None when something was logged and none of it can be counted; then nothing is said to be left. set_by: whose
    figures the target holds, the coach's or the user's own (POST /plan/targets/adjust keeps what they chose)."""
    started = await started_target(conn, user)
    if started is None:
        return {"target_state": "not_started", "remaining": None}
    target, part = started
    if part == "none":
        return {"target_state": "paused", "remaining": None}
    if eaten is None:
        return {"target_state": part, "remaining": None}
    keys = nutrition_day.NUTRIENTS if part == "all" else ("kcal",)
    return {"target_state": part, "remaining": {"kind": "REC", "ref": str(target["id"]),
                                               "set_by": "user" if target["payload"].get("chosen") else "coach", **{
        k: {"target": target[k], **nutrition_day.left(k, target[k], eaten[k], partial)} for k in keys if target[k] is not None}}}


@router.get("/day")
async def day_total(day: date | None = Query(None, alias="date"), user: UUID = Depends(current_user),
                    d: Deps = Depends(deps)) -> dict[str, Any]:
    """One day's foods (FACT), their estimated calories and macros with a low and a high (EST), and for today only what is
    left of the started target (REC). Without a date, today. In supportive mode the answer is the foods alone: the fields
    for figures are not there at all, and a figure in the user's own words is left out."""
    async with user_tx(d.db.api, user) as conn:
        return await _day(conn, user, day, d)


async def _day(conn, user: UUID, day: date | None, d: Deps) -> dict[str, Any]:
    today = await conn.fetchval("SELECT (now() AT TIME ZONE timezone)::date FROM users WHERE id = $1", user)
    day = day or today
    logs = await conn.fetch("SELECT * FROM food_logs WHERE user_id = $1 AND local_date = $2 AND voided_at IS NULL "
                            "ORDER BY eaten_at, recorded_at, id", user, day)
    views = await _views(conn, user, logs, d.cipher)
    out: dict[str, Any] = {"date": day.isoformat(), "meals": [_fact(m) for m in views]}
    if await _supportive(conn, user):
        for m in out["meals"]:
            m["text"] = nutrition_day.without_figures(m["text"], CHAT_MEAL)
            for f in m["foods"]:
                f["name"] = nutrition_day.without_figures(f["name"], meals.PRIVATE_FOOD)
        return out
    items = [i for m in views for i in m["items"] if not i["custom"]]
    table = {r["id"]: r for r in await conn.fetch("SELECT id, kind, per_100g FROM foods WHERE source <> 'custom' "
                                                  "AND id = ANY($1::uuid[])", [UUID(i["food_id"]) for i in items])}
    counted = [i for i in items if UUID(i["food_id"]) in table]
    missing = _uncounted(views, table)
    eaten = nutrition_day.total({**table[UUID(i["food_id"])], "grams": i["grams"], "unit": i["unit"],
                                 "assumed": i["amount_is"] == "assumed"} for i in counted)
    out["estimated"] = {"kind": "EST", "partial": bool(missing), "based_on": [i["id"] for i in counted],
                        **{k: nutrition_day.shown(r) for k, r in eaten.items()}} if counted else None
    out["uncounted"] = missing
    target = (await _remaining(conn, user, eaten if counted or not views else None, bool(missing))
              if day == today else {"target_state": "not_today", "remaining": None})
    out.update(target)
    state = target["target_state"]
    out["notes"] = [n for n, said in (
        (nutrition_day.EMPTY_NOTE, not views), (nutrition_day.UNCOUNTED_NOTE, bool(missing) and not counted),
        (nutrition_day.PARTIAL_NOTE, bool(missing) and bool(counted)), (nutrition_day.OIL_NOTE, bool(counted)),
        (assessment.REVIEW_NOTE, state == "paused"), (assessment.MEDICAL_NOTE, state == "calories_only")) if said]
    return out


async def food_card(conn, user: UUID, d: Deps) -> dict[str, Any]:
    """The dashboard's Food card: today's GET /nutrition/day without the list of foods. In supportive mode it says only how
    many meals are logged: the fields for figures are not there."""
    day = await _day(conn, user, None, d)
    meals_logged = len(day["meals"])
    if "estimated" not in day:
        return {"state": "supportive", "meals_logged": meals_logged}
    return {"state": "logged" if meals_logged else "empty", "meals_logged": meals_logged, "estimated": day["estimated"],
            "uncounted_count": len(day["uncounted"]), "target_state": day["target_state"], "remaining": day["remaining"],
            "notes": day["notes"]}
