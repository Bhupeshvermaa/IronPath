"""Saved meals (meal logger slice 3; decided 22 Dec 2026): meals the user keeps under a name to log again. No model is called and
no calorie or macro figure is returned, in any nutrition mode; in supportive mode a figure in the user's own words goes too.

The ids and keys work as for a logged meal (nutrition_routes.py): the phone makes them, the same content again writes
nothing, an edit is a new id with replaces_id, and DELETE voids the row. To log one, the phone sends its foods with
saved_meal_id, as the user edited them.

Its name and the typed food names are read for danger as a logged meal's are. A flagged name is stored encrypted (inside
items: meals.saved_name). A strong eating cue enters supportive mode at once. A red flag cannot add a hold here, because
workout_safety_event() takes only something that was logged (0031): the answer says to get help, and the hold comes when the
meal is logged, where the saved meal's name is read again.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..db import user_tx
from ..domain import meals, nutrition_day, supplements
from ..pipeline.orchestrator import Deps
from ..pipeline.stages import SIGNAL
from . import nutrition_routes as nr
from . import workout_routes as wr
from .routes import current_user, deps

router = APIRouter(prefix="/api/v1/nutrition/saved-meals")
RED_TEXT = ("Something in this saved meal may need a doctor's check. If you have symptoms now or they get worse, get urgent "
            "medical help. Tell the coach in chat what happened, so it can keep your training safe.")


class SavedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=200)
    name: str = Field(max_length=80)
    items: list[nr.ItemIn] = Field(min_length=1, max_length=meals.RULES["max_items"])
    replaces_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def _tidy(cls, v: str) -> str:
        v = " ".join(v.replace("\x00", " ").split())
        if not v:
            raise ValueError("give the meal a name")
        return v


async def _views(conn, rows: list[Any], cipher: Any) -> list[dict[str, Any]]:
    table = {str(f["id"]): f for f in await nr._foods(conn, [UUID(f["food_id"]) for r in rows for f in r["items"]["foods"]
                                                             if f["food_id"]])}
    out = []
    for r in rows:
        items = []
        for f in r["items"]["foods"]:
            food, blob = table.get(f["food_id"]), f["food_name_enc"]
            items.append({"food_id": f["food_id"], "name": cipher.decrypt(blob.encode()) if blob and cipher is not None else f["food_name"],
                          "quantity": f["quantity"], "unit": f["unit"],
                          "portion": nr._portion(food) if food and f["unit"] == "portion" else None,
                          "amount_is": None if f["quantity"] is None else
                          "assumed" if f["quantity_provenance"] == "estimate" else "yours", "custom": f["food_id"] is None})
        out.append({"id": str(r["id"]), "name": meals.saved_name(r, cipher), "items": items, "voided": r["voided_at"] is not None})
    return out


def _names(view: dict[str, Any]) -> list[str]:
    return [view["name"], *(i["name"] for i in view["items"] if i["custom"] and i["name"])]


def _shown(view: dict[str, Any], supportive: bool) -> dict[str, Any]:
    if supportive:
        view["name"] = nutrition_day.without_figures(view["name"], meals.PRIVATE_MEAL)
        nr.without_figures(view)
    return view


async def _answer(conn, user: UUID, row: Any, d: Deps) -> dict[str, Any]:
    """The saved meal and what its names meant, worked out from what is stored: the same call again says the same."""
    view = (await _views(conn, [row], d.cipher))[0]
    names = _names(view)
    hold, codes = meals.checks(None, names)
    product = any(supplements.weight_control(n) for n in names)
    effect = None
    if hold or codes or product:
        effect = wr._note_effect(hold, codes, d)
        effect = {**effect, "text": RED_TEXT if hold else effect["text"], "hint": nr.PRODUCT_HINT if product else effect["hint"]}
    return {**_shown(view, await nr._supportive(conn, user)), "note_effect": effect}


def _same(stored: Any, view: dict[str, Any], body: SavedIn) -> bool:
    items = [(i["food_id"] and UUID(i["food_id"]), i["name"] if i["custom"] else None, i["quantity"], i["unit"],
              "user_fact" if i["amount_is"] == "yours" else "estimate") for i in view["items"]]
    return (stored["idempotency_key"] == body.idempotency_key and stored["supersedes_id"] == body.replaces_id
            and view["name"] == body.name and items == [nr._told(x) for x in body.items])


@router.get("")
async def list_saved(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """The user's saved meals, the last used first. An edit keeps when the meal was last used."""
    async with user_tx(d.db.api, user) as conn:
        rows = await conn.fetch(
            "SELECT s.*, (SELECT max(l.eaten_at) FROM food_logs l JOIN saved_meals v ON v.id = l.saved_meal_id "
            "WHERE v.lineage_id = s.lineage_id AND l.voided_at IS NULL) AS last_used FROM saved_meals s "
            "WHERE s.user_id = $1 AND s.voided_at IS NULL ORDER BY last_used DESC NULLS LAST, s.recorded_at DESC, s.id", user)
        supportive = await nr._supportive(conn, user)
        return {"saved_meals": [{**_shown(v, supportive), "last_used_at": r["last_used"] and r["last_used"].isoformat()}
                                for r, v in zip(rows, await _views(conn, rows, d.cipher))]}


@router.put("/{saved_id}")
async def put_saved(saved_id: UUID, body: SavedIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    async with user_tx(d.db.api, user) as conn:
        await wr._lock(conn, user)
        stored = await conn.fetchrow("SELECT * FROM saved_meals WHERE user_id = $1 AND (id = $2 OR idempotency_key = $3) "
                                     "ORDER BY id = $2 DESC LIMIT 1", user, saved_id, body.idempotency_key)
        if stored is not None:
            if stored["id"] != saved_id or not _same(stored, (await _views(conn, [stored], d.cipher))[0], body):
                raise wr._refuse("id_conflict", "This id or key was already used for a different saved meal.")
            return await _answer(conn, user, stored, d)
        table, _ = await nr._grams(conn, body.items)                    # refuses an unknown food or portion
        said: list[str] = []
        if body.replaces_id is not None:
            old = await conn.fetchrow("SELECT * FROM saved_meals WHERE id = $1 AND user_id = $2", body.replaces_id, user)
            if old is None:
                raise wr._refuse("replaces_unknown", "The saved meal to replace is not yours or has not arrived.", 422)
            if old["voided_at"] is not None:
                raise wr._refuse("replaces_gone", "The saved meal to replace was already removed or replaced.")
            said = _names((await _views(conn, [old], d.cipher))[0])

        def split(name: str) -> tuple[str | None, str | None]:          # (plain, encrypted)
            if not meals.private(name):
                return name, None
            if d.cipher is None:
                raise wr._refuse("notes_unavailable", "This cannot be saved on this server (no encryption key).", 503)
            return None, d.cipher.encrypt(name).decode()

        foods = []
        for x in body.items:
            food_id, typed, quantity, unit, source = nr._told(x)
            plain, enc = (table[food_id]["name"], None) if food_id else split(typed)
            foods.append({"food_id": food_id and str(food_id), "food_name": plain, "food_name_enc": enc, "quantity": quantity,
                          "unit": unit, "quantity_provenance": source})
        plain, enc = split(body.name)
        try:
            async with conn.transaction():
                if body.replaces_id is not None:
                    await conn.execute("UPDATE saved_meals SET voided_at = now() WHERE id = $1", body.replaces_id)
                row = await conn.fetchrow(
                    "INSERT INTO saved_meals (id, user_id, name, items, idempotency_key, capture_method, supersedes_id) "
                    "VALUES ($1,$2,$3,$4,$5,'form',$6) RETURNING *", saved_id, user, plain or meals.PRIVATE_MEAL,
                    {"name_enc": enc, "foods": foods}, body.idempotency_key, body.replaces_id)
        except asyncpg.UniqueViolationError:            # an id someone else's row has
            raise wr._refuse("id_conflict", "This id or key was already used for a different saved meal.")
        names = [body.name, *(x.name for x in body.items if x.food_id is None and x.name)]
        _, codes = meals.checks(None, [n for n in names if n not in said])
        if codes:
            await _signal(conn, user, saved_id, codes, d)
        return await _answer(conn, user, row, d)


async def _signal(conn, user: UUID, saved_id: UUID, codes: tuple[str, ...], d: Deps) -> None:
    """Supportive mode, with the event the quiet days are counted from: what workout_safety_event() writes for a meal."""
    await conn.execute(
        "INSERT INTO coaching_events (user_id, trigger_type, trigger_ref, safety_level, primary_decision, domain_decisions, "
        "context_hash, prompt_version, engine_version, rules_version) VALUES ($1,'log',$2,'none','modify',$3,$4,'n/a',$5,$6)",
        user, saved_id, [{"domain": "nutrition", "decision": "modify", "reason_codes": [SIGNAL, *codes]}], f"log:{saved_id}",
        d.settings.engine_version, d.settings.rules_version)
    await conn.execute("UPDATE users SET nutrition_mode = 'supportive' WHERE id = $1 AND nutrition_mode = 'standard'", user)


@router.delete("/{saved_id}", status_code=204)
async def delete_saved(saved_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> Response:
    """Removes a saved meal; meals logged from it stay. Removing it again answers the same."""
    async with user_tx(d.db.api, user) as conn:
        await wr._lock(conn, user)
        if await conn.fetchval("SELECT 1 FROM saved_meals WHERE id = $1 AND user_id = $2", saved_id, user) is None:
            raise HTTPException(404)
        await conn.execute("UPDATE saved_meals SET voided_at = now() WHERE id = $1 AND voided_at IS NULL", saved_id)
    return Response(status_code=204)
