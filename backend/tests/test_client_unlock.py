"""What a browser client needs (decided 23 Dec 2026): CORS for its own origin only, one reading of IRONPATH_ENV, and the
dashboard's Today and Food cards, which say what /workouts/today and /nutrition/day say. No model is called."""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi import FastAPI

from app.auth import startup_problems
from app.config import Settings, cors_origins, environment_name
from app.llm.openrouter_provider import OpenRouterProvider
from app.main import allow_origins

from . import test_meal_logger as ml
from . import test_workout_logger as wl
from .conftest import needs_db
from .test_auth import _s
from .test_meal_logger import chat_meal, meal, put
from .test_nutrition_day import DAY, none_shown, paneer, roti
from .test_plan import _constraint, _hold
from .test_start_plan import A, ADJUST, START
from .test_workout_logger import W, now, started

client = ml.client                   # the fixtures
cipher = ml.cipher
loaded = ml.loaded
user = wl.user
LOCAL = "http://localhost:3000"


# ---------- IRONPATH_ENV ----------
@pytest.mark.parametrize("raw, name", [("Production", "production"), (" PRODUCTION ", "production"), ("production\n", "production"),
                                       ("Development", "development"), ("", "development"), ("  ", "development"), ("Staging", "staging")])
def test_the_environment_is_read_one_way(monkeypatch, raw, name):
    monkeypatch.setenv("IRONPATH_ENV", raw)
    assert environment_name() == environment_name(raw) == Settings().environment == name


def test_nothing_else_reads_it():
    from pathlib import Path
    app = Path(__file__).resolve().parents[1] / "app"
    readers = [p.name for p in app.rglob("*.py") for line in p.read_text().splitlines()
               if "IRONPATH_ENV" in line and ("environ." in line or "env(" in line)]
    assert readers == ["config.py"]


@pytest.mark.parametrize("raw", ["Production", " PRODUCTION "])
def test_openrouter_refuses_allow_in_production_however_it_is_written(monkeypatch, raw):
    with pytest.raises(RuntimeError, match="refused in production"):
        OpenRouterProvider(api_key="k", data_collection="allow", environment=raw)
    monkeypatch.setenv("IRONPATH_ENV", raw)
    with pytest.raises(RuntimeError, match="refused in production"):
        OpenRouterProvider(api_key="k", data_collection="allow")


# ---------- CORS ----------
def test_which_origins_are_allowed_when_none_or_some_are_set(monkeypatch):
    assert cors_origins("", "development") == (LOCAL,) == cors_origins(" , ", "Development")
    assert cors_origins("", "production") == () == cors_origins("", "Production") == cors_origins("", "staging")
    assert cors_origins(f" https://a.example , {LOCAL},https://a.example", "production") == ("https://a.example", LOCAL)
    monkeypatch.setenv("IRONPATH_ENV", " Production")
    assert Settings().cors_origins == ()
    monkeypatch.setenv("IRONPATH_CORS_ORIGINS", "https://a.example")
    assert Settings().cors_origins == ("https://a.example",)


@pytest.mark.parametrize("origin", ["*", "https://*.example.com", "https://a.example/", "https://a.example/app", "a.example", "null",
                                    "ftp://a.example", "https://A.example", "https://a.example:port", "https://user@a.example"])
@pytest.mark.parametrize("environment", ["development", "production"])
def test_an_unsafe_origin_stops_the_server(origin, environment):
    problems = startup_problems(_s(cors_origins=("https://ok.example", origin), environment=environment), "gemini")
    assert len(problems) == 1 and "IRONPATH_CORS_ORIGINS" in problems[0]


@pytest.mark.parametrize("origin, starts", [("https://app.example.com", True), ("https://app.example.com:8443", True), ("http://app.example.com", False),
                                            (LOCAL, False), ("https://localhost:3000", False), ("https://127.0.0.1", False), ("https://x.localhost", False)])
def test_production_takes_only_https_origins_that_are_not_local(origin, starts):
    for name in ("production", "Production "):
        assert (startup_problems(_s(cors_origins=(origin,), environment=name), "gemini") == []) is starts
    assert startup_problems(_s(cors_origins=(origin,), environment="development"), "gemini") == []


def browser(**kw):
    app = FastAPI()
    allow_origins(app, _s(**{"cors_origins": (LOCAL,), "environment": "development", **kw}))

    @app.get("/x")
    async def x():
        return {}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def preflight(c, method="GET", headers="authorization,content-type", origin=LOCAL):
    return await c.options("/x", headers={"Origin": origin, "Access-Control-Request-Method": method, "Access-Control-Request-Headers": headers})


async def test_a_listed_page_may_call_and_another_may_not():
    async with browser() as c:
        ok = await c.get("/x", headers={"Origin": LOCAL})
        assert ok.headers["access-control-allow-origin"] == LOCAL and "access-control-allow-credentials" not in ok.headers
        for other in ("http://localhost:3001", "http://127.0.0.1:3000", "https://evil.example", "http://localhost:3000.evil.example", "null"):
            assert "access-control-allow-origin" not in (await c.get("/x", headers={"Origin": other})).headers
            assert (await preflight(c, origin=other)).status_code == 400
        for m in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            r = await preflight(c, m)
            assert r.status_code == 200 and r.headers["access-control-allow-origin"] == LOCAL and "access-control-allow-credentials" not in r.headers
        assert (await preflight(c, "TRACE")).status_code == 400
    async with browser(cors_origins=()) as c:
        assert "access-control-allow-origin" not in (await c.get("/x", headers={"Origin": LOCAL})).headers


async def test_the_dev_sign_in_header_is_allowed_only_with_dev_sign_in():
    async with browser(dev_auth=True) as c:
        assert (await preflight(c, headers="x-user-id")).status_code == 200
    async with browser(dev_auth=False) as c:
        assert (await preflight(c, headers="x-user-id")).status_code == 400
        assert (await preflight(c)).status_code == 200


@needs_db
async def test_the_app_itself_answers_the_local_page_also_on_a_refusal_and_a_stream(client):
    from uuid import uuid4
    h = {"Origin": LOCAL}
    r = await client.get("/api/v1/dashboard", headers=h)
    assert (r.status_code, r.headers["access-control-allow-origin"]) == (401, LOCAL)          # the page can read why
    r = await client.get(f"/api/v1/coach/stream/{uuid4()}", headers=h)
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == LOCAL
    r = await client.options("/api/v1/coach/chat", headers={**h, "Access-Control-Request-Method": "POST",
                                                            "Access-Control-Request-Headers": "authorization,content-type"})
    assert r.status_code == 200


# ---------- the dashboard ----------
async def cards(u):
    return (await u.get("/api/v1/dashboard"))["cards"]


async def today(u, state):
    """The card, after checking that it says what the logger's own screen says."""
    card, t = (await cards(u))["today"], await u.get(f"{W}/today")
    assert (card["state"], card["blocked"], card["notes"]) == (t["state"], t["blocked"], t["notes"]) and card["state"] == state
    p = t["planned"]
    assert card["planned"] == (p and {"kind": "REC", "ref": p["plan_session_id"], "name": p["name"], "est_minutes": p["est_minutes"],
                                      "exercise_count": len(p["exercises"])})
    o = t["open_session"]
    assert (card["open_session"] and card["open_session"]["ref"]) == (o and o["id"])
    return card


async def food(u):
    """The card, after checking that it says what the day's own screen says."""
    card, d = (await cards(u))["food"], (await u.client.get(DAY, headers=u.h)).json()
    assert card["meals_logged"] == len(d["meals"])
    if card["state"] == "supportive":
        assert set(card) == {"state", "meals_logged"} and set(d) == {"date", "meals"}
        return none_shown(card)
    assert {k: card[k] for k in ("estimated", "target_state", "remaining", "notes")} == {
        k: d[k] for k in ("estimated", "target_state", "remaining", "notes")}
    assert card["uncounted_count"] == len(d["uncounted"]) and card["state"] == ("logged" if d["meals"] else "empty")
    return card


@needs_db
async def test_the_today_card_from_ready_to_done(user):
    u = await user()
    card = await today(u, "ready")
    assert card["planned"]["name"] == "Test day" and card["planned"]["exercise_count"] == len(wl.KINDS)
    s = await started(u)
    assert (await today(u, "in_progress"))["open_session"]["kind"] == "FACT"
    await u.client.put(f"{W}/{s.id}/notes", headers=u.h, json={"text": "felt fine"})
    assert "felt fine" not in json.dumps(await cards(u))
    await _hold(u.db, u.uid)
    card = await today(u, "in_progress")                                                # it can still be finished
    assert (card["blocked"], card["planned"]) == ("on_hold", None)
    await s.set((await wl.names(u.db))["plank"], duration_seconds=40)
    await u.post(f"{W}/{s.id}/finish", {"finished_at": now()})
    await today(u, "done")


@needs_db
async def test_the_today_card_on_a_rest_day_and_before_the_plan_starts(user, owner):
    from datetime import datetime
    u = await user(start=False)
    assert (await today(u, "not_started"))["planned"] is None
    u = await user(today_session=False)
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE plan_sessions SET day_of_week = NULL WHERE user_id = $1 AND day_of_week = $2", u.uid,
                            datetime.now(wl.TZ).isoweekday())
    assert (await today(u, "rest_day"))["planned"] is None


@needs_db
@pytest.mark.parametrize("why", ["on_hold", "clearance_pending", "pregnancy", "no_safe_exercises"])
async def test_the_today_card_shows_no_session_when_health_says_wait(user, why):
    u = await user()
    if why == "on_hold":
        await _hold(u.db, u.uid)
    else:
        await _constraint(u.db, u.uid, *{"clearance_pending": ("parq_positive",), "pregnancy": ("pregnancy",),
                                         "no_safe_exercises": ("pain", "shin", (), 5)}[why])
    card = await today(u, why)
    assert (card["blocked"], card["planned"], len(card["notes"])) == (why, None, 1) and "Test day" not in json.dumps(card)


@needs_db
async def test_the_food_card_counts_and_never_hides_what_it_left_out(user, loaded):
    u = await user()
    assert (await food(u))["remaining"]["kcal"]["value"] == u.targets["value"]["kcal"]
    await chat_meal(u, "ate dosa at a wedding")
    card = await food(u)
    assert (card["estimated"], card["remaining"], card["uncounted_count"]) == (None, None, 1)
    await put(u, meal(await roti(u), await paneer(u), eaten_at=now()))
    card = await food(u)
    assert card["meals_logged"] == 2 and card["estimated"]["partial"] and card["remaining"]["kcal"]["text"].startswith("Up to about")
    await put(u, meal(await paneer(u, 2500), eaten_at=now()))
    assert "above today's target" in (await food(u))["remaining"]["kcal"]["text"]


@needs_db
@pytest.mark.parametrize("goal, kind, state", [("general_fitness", "condition", "calories_only"), ("general_fitness", "pregnancy", "calories_only"),
                                               ("fat_loss", "pregnancy", "paused"), ("fat_loss", "parq_positive", "paused")])
async def test_the_food_card_shows_the_target_only_as_the_plan_screen_does(user, loaded, goal, kind, state):
    u = await user(goal=goal)
    await _constraint(u.db, u.uid, kind)
    await put(u, meal(await paneer(u), eaten_at=now()))
    card, screen = await food(u), (await u.get(A))["targets"]
    assert card["target_state"] == state
    if state == "paused":
        assert card["remaining"] is None and screen is None
    else:
        assert set(card["remaining"]) == {"kind", "ref", "set_by", "kcal"} and card["remaining"]["kcal"]["target"] == screen["value"]["kcal"]


@needs_db
@pytest.mark.parametrize("changes, set_by", [((), "coach"), ((-50,), "user"), ((-50, 0), "coach"), ((0,), "coach")])
async def test_the_food_card_says_whose_target_it_is(user, loaded, changes, set_by):
    u = await user(start=False, today_session=False)
    was = u.targets["value"]["kcal"]
    for by in changes:                                               # 0: the coach's own figures, sent back
        u.targets = (await u.post(ADJUST, u.adjust_body(kcal=was + by)))["targets"]
    await u.post(START, u.ids())
    left = (await food(u))["remaining"]
    assert (left["set_by"], left["kcal"]["target"]) == (set_by, was + (changes[-1] if changes else 0))


@needs_db
async def test_calories_the_user_set_stay_theirs_when_only_calories_show(user, loaded):
    u = await user(start=False, today_session=False, goal="general_fitness")
    u.targets = (await u.post(ADJUST, u.adjust_body(kcal=u.targets["value"]["kcal"] - 50)))["targets"]
    await u.post(START, u.ids())
    await _constraint(u.db, u.uid, "condition")
    card = await food(u)
    assert (card["target_state"], set(card["remaining"]), card["remaining"]["set_by"]) == ("calories_only", {"kind", "ref", "set_by", "kcal"}, "user")


@needs_db
async def test_an_unstarted_target_is_not_on_the_food_card(user, loaded):
    u = await user(start=False, today_session=False)
    assert ((await food(u))["target_state"], (await food(u))["remaining"]) == ("not_started", None)


@needs_db
async def test_a_trigger_takes_every_figure_off_the_dashboard_at_once(user, loaded, cipher):
    u = await user()
    await put(u, meal(await paneer(u), eaten_at=now()))
    assert (await food(u))["estimated"]["kcal"]["value"] > 0
    await put(u, meal(await roti(u), eaten_at=now(), notes="skipped dinner to make up for lunch"))
    assert await food(u) == {"state": "supportive", "meals_logged": 2}
    text = json.dumps(await cards(u)).lower()
    assert not any(w in text for w in ("kcal", "calori", "protein", str(u.targets["value"]["kcal"])))
    assert (await today(u, "ready"))["planned"]["name"] == "Test day"                   # training is not paused by it


@needs_db
async def test_the_cards_are_in_the_specs_order_and_a_read_writes_nothing(user, loaded):
    u, other = await user(), await user()
    await put(u, meal(await paneer(u), eaten_at=now()))
    before = await wl.rows(u)
    assert list(await cards(u)) == ["safety", "readiness", "today", "coach_note", "food", "progress"]
    assert await wl.rows(u) == before
    theirs = await cards(other)
    assert theirs["food"]["meals_logged"] == 0 and theirs["today"]["planned"]["ref"] != (await cards(u))["today"]["planned"]["ref"]


@needs_db
async def test_both_cards_use_the_users_own_day(user, loaded, owner):
    """UTC+14 and UTC-11 are never on the same date."""
    u = await user()
    for tz in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
        await owner.execute("UPDATE users SET timezone = $2 WHERE id = $1", u.uid, tz)
        local = await owner.fetchrow("SELECT (now() AT TIME ZONE $1)::date AS d", tz)
        body = await u.get("/api/v1/dashboard")
        t = await u.get(f"{W}/today")
        assert body["local_date"] == t["local_date"] == str(local["d"]) == (await u.client.get(DAY, headers=u.h)).json()["date"]
        assert body["cards"]["today"]["state"] == t["state"] and (await food(u))["target_state"] == "all"
