"""The same weight told twice on one day is one weigh-in (decided 21 Dec)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from app.domain import progress
from app.llm.provider import ScriptedProvider
from app.pipeline import orchestrator
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.retrieve import weight_points
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer

pytestmark = needs_db
TZ = "Asia/Kolkata"


def today() -> date:
    return datetime.now(ZoneInfo(TZ)).date()


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, *facts):
        provider = ScriptedProvider(fast=[extraction(["general"], list(facts))], reasoning=grounded_composer)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis),
                                        settings=settings), uid, text, key)
    return _tell


def weight(value, span, series="unspecified", **more):
    return fact("measurements", {"metric": "body_weight", "value": value, "unit": "kg", "series": series, **more}, span)


async def stored(db, uid):
    async with user_tx(db.api, uid) as c:
        return [(float(r["value"]), r["series"]) for r in await c.fetch(
            "SELECT value, series FROM measurements WHERE user_id = $1 AND voided_at IS NULL "
            "ORDER BY recorded_at", uid)]


async def by_form(db, uid, value, day, series="morning_fasted"):
    async with user_tx(db.api, uid) as c:
        return await c.fetchval(
            "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
            "VALUES ($1,'body_weight',$2,'kg',now(),$3,$4,'form') RETURNING id", uid, value, day, series)


@pytest.mark.parametrize("first, second, n", [
    ((81.5, "unspecified"), (81.5, "unspecified"), 1),
    ((81.5, "morning_fasted"), (81.5, "unspecified"), 1),
    ((81.5, "morning_fasted"), (81.5, "morning_fasted"), 1),
    ((81.5, "unspecified"), ("81.50", "unspecified"), 1),
    ((81.5, "unspecified"), (82.1, "unspecified"), 2),
    ((81.5, "morning_fasted"), (81.5, "evening"), 2),
    # the second one says when: the trend follows morning weights, so it must not be lost
    ((81.5, "unspecified"), (81.5, "morning_fasted"), 2),
])
async def test_a_repeat_is_stored_once(db, tell, first, second, n):
    uid = await make_user(db, TZ)
    a = await tell(uid, "w-1", "I'm 81.5 kg", weight(first[0], "81.5 kg", first[1]))
    b = await tell(uid, "w-2", f"{second[0]} kg today", weight(second[0], f"{second[0]} kg", second[1]))
    assert len(await stored(db, uid)) == n
    [ra], [rb] = a["receipts"], b["receipts"]                     # the repeat still shows as logged
    assert rb["summary"] == f"{second[0]} kg" and (ra["id"] == rb["id"]) is (n == 1)


async def test_another_day_or_another_user_is_not_a_repeat(db, tell):
    uid, other = await make_user(db, TZ), await make_user(db, TZ)
    await by_form(db, other, 81.5, today())
    await by_form(db, uid, 81.5, today() - timedelta(days=1))
    await tell(uid, "w-1", "81.5 kg", weight(81.5, "81.5 kg"))
    assert len(await stored(db, uid)) == 2 and len(await stored(db, other)) == 1


async def test_a_told_day_is_compared_with_that_day(db, tell):
    uid, yesterday = await make_user(db, TZ), today() - timedelta(days=1)
    await by_form(db, uid, 81.5, yesterday)
    await tell(uid, "w-1", "yesterday I was 81.5 kg", weight(81.5, "81.5 kg", local_date=yesterday.isoformat()))
    assert len(await stored(db, uid)) == 1


async def test_a_weight_from_the_form_counts(db, tell):
    uid = await make_user(db, TZ)
    row = await by_form(db, uid, 81.5, today())
    out = await tell(uid, "w-1", "81.5 kg", weight(81.5, "81.5 kg", "morning_fasted"))
    assert len(await stored(db, uid)) == 1 and out["receipts"][0]["id"] == str(row)


async def test_an_undone_weight_can_be_told_again(db, tell):
    uid = await make_user(db, TZ)
    out = await tell(uid, "w-1", "81.5 kg", weight(81.5, "81.5 kg"))
    async with user_tx(db.api, uid) as c:
        await c.execute("UPDATE measurements SET voided_at = now() WHERE id = $1", UUID(out["receipts"][0]["id"]))
    again = await tell(uid, "w-2", "81.5 kg", weight(81.5, "81.5 kg"))
    assert len(await stored(db, uid)) == 1 and again["receipts"][0]["id"] != out["receipts"][0]["id"]


@pytest.mark.parametrize("waist_too", [False, True])
async def test_a_retried_repeat_stores_nothing_and_keeps_its_receipts(db, tell, monkeypatch, waist_too):
    """The first run dies after S3; its retry (same key) must not store the weight, nor drop its receipt."""
    uid = await make_user(db, TZ)
    row = await by_form(db, uid, 81.5, today())
    facts = [weight(81.5, "81.5 kg")]
    if waist_too:                                    # with a row of this message's own, S3 takes the retry path
        facts.append(fact("measurements", {"metric": "waist", "value": 90, "unit": "cm"}, "waist 90 cm"))

    async def killed(*a, **k):
        raise RuntimeError("killed after S3")
    with monkeypatch.context() as m:
        m.setattr(orchestrator, "build_packet", killed)
        with pytest.raises(RuntimeError):
            await tell(uid, "w-1", "81.5 kg, waist 90 cm", *facts)
    before = await stored(db, uid)
    out = await tell(uid, "w-1", "81.5 kg, waist 90 cm", *facts)
    assert await stored(db, uid) == before and len(before) == len(facts)
    assert len(out["receipts"]) == len(facts) and str(row) in {r["id"] for r in out["receipts"]}


@pytest.mark.parametrize("bad", [{"value": "eighty"}, {"local_date": "2026-13-45"}, {"value": None}, {"value": "NaN"}, {"value": "Infinity"}, {"value": "sNaN"}])
async def test_a_weight_that_cannot_be_read_is_still_asked_about(db, tell, bad):
    uid = await make_user(db, TZ)
    await by_form(db, uid, 81.5, today())
    f = weight(81.5, "81.5 kg")
    f["payload"].update(bad)
    out = await tell(uid, "w-1", "81.5 kg", f)
    assert out["receipts"] == [] and len(await stored(db, uid)) == 1


async def test_a_repeat_never_completes_a_trend(db, tell):
    uid = await make_user(db, TZ)
    for ago, kg in ((12, 82.5), (6, 82), (0, 81.5)):
        await by_form(db, uid, kg, today() - timedelta(days=ago))
    await tell(uid, "w-1", "81.5 kg", weight(81.5, "81.5 kg", "morning_fasted"))
    async with user_tx(db.engine, uid) as c:
        points = (await weight_points(c, uid, today()))["morning_fasted"]
    t = progress.weight_trend([progress.WeightPoint(d, v, "morning_fasted") for d, v in points], today())
    assert (t.status, t.points, t.needed_points) == ("insufficient_data", 3, 1)
