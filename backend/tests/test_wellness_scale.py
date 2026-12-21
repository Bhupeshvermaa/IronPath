"""Energy, stress and sleep quality told out of 10 are stored from 1 to 5; one bad score loses nothing else (21 Dec)."""
from __future__ import annotations

import pytest

from app.domain.recovery import to_five
from app.llm.provider import ScriptedProvider
from app.pipeline import stages
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer


@pytest.mark.parametrize("field, value, text, want", [
    *[("energy", n, f"energy {n} out of 10", (n + 1) // 2) for n in range(1, 11)],
    ("energy", 9, "energy 9", 5), ("energy", 6, "energy 6", 3), ("energy", 4, "energy 4", 4), ("energy", 4, "energy 4 out of 5", 4),
    ("stress", 7, "stress 7/10", 4), ("sleep_quality", 3, "sleep was 3/10", 2), ("energy", "4", "energy 4/10", 2),
    ("energy", 4, "energy four out of ten", 2), ("energy", 4, "on a scale of 1 to 10 my energy is 4", 2),
    ("energy", 4, "my energy is a 4 on a 10 point scale", 2), ("energy", 4, "energy: 4 of 10", 2),
    # two scales in one message: each score's own words decide
    ("energy", 4, "energy 4/5, stress 4/10", 4), ("stress", 4, "energy 4/5, stress 4/10", 2),
    ("energy", 4, "stress 4/10 and energy 4", 4), ("stress", 4, "4/10 stress but 4/5 energy", 2),
    ("energy", 4, "a 4/5 and a 4/10", None),                      # which is which?
    # S2 already converted it, or read words
    ("energy", 2, "energy 4/10", 2), ("energy", 2, "energy 4/10, stress 2/10", 2), ("energy", 2, "energy is low", 2),
    # numbers of something else
    ("sleep_quality", 4, "slept 4 hours, sleep quality 4/10", 2), ("energy", 5, "knee is 5/10, energy 5", 5),
    # not a score
    ("energy", 15, "energy 15", None), ("energy", 0, "energy 0 out of 10", None), ("energy", 0, "energy 0", None),
    ("energy", 7.5, "energy 7.5", None), ("energy", True, "energy", None), ("energy", "low", "low energy", None),
    ("energy", 7, "energy 7 out of 5", None), ("energy", 80, "energy 80 out of 100", None), ("energy", 5, "energy 5 out of 100", None),
])
def test_a_score_on_the_apps_scale(field, value, text, want):
    assert to_five(field, value, text) == want


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, *facts):
        p = ScriptedProvider(fast=[extraction(["general"], list(facts))], reasoning=grounded_composer)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                   uid, text, key)
    return _tell


@pytest.fixture
async def uid(db):
    return await make_user(db, "Asia/Kolkata")


def log(span, **payload):
    return fact("recovery_logs", payload, span)


async def stored(db, u):
    async with user_tx(db.engine, u) as c:
        return [tuple(r) for r in await c.fetch(
            "SELECT sleep_hours::float, energy, stress, sleep_quality FROM recovery_logs WHERE user_id = $1 "
            "ORDER BY recorded_at", u)]


@needs_db
async def test_scores_out_of_ten_are_stored(db, tell, uid):
    text = "energy 9, stress 7/10 and my sleep quality was 3/10"
    out = await tell(uid, "k-1", text, log(text, energy=9, stress=7, sleep_quality=3))
    assert await stored(db, uid) == [(None, 5, 4, 2)] and "Could you say that again" not in str(out)


@needs_db
async def test_a_tired_day_is_not_read_as_a_good_one(db, tell, uid):
    text = "energy 4 out of 10, can I train?"
    await tell(uid, "k-1", text, log("energy 4", energy=4))          # S2 quotes only part of it
    assert await stored(db, uid) == [(None, 2, None, None)]


@needs_db
@pytest.mark.parametrize("field, words", [("energy", "energy 15"), ("stress", "stress 15"), ("sleep_quality", "sleep quality 15")])
async def test_a_bad_score_keeps_the_sleep_and_asks_from_1_to_5(db, tell, uid, field, words):
    text = f"slept 4.5 hours, {words}"
    out = await tell(uid, "k-1", text, log(text, sleep_hours=4.5, **{field: 15}))
    assert await stored(db, uid) == [(4.5, None, None, None)] and len(out["receipts"]) == 1
    assert out["question"] == stages.WELLNESS_QUESTIONS[field] and "1 to 5" in out["question"]


@needs_db
async def test_nothing_is_stored_for_a_bad_score_alone(db, tell, uid):
    out = await tell(uid, "k-1", "energy 15", log("energy 15", energy=15, local_date=None))
    assert await stored(db, uid) == [] and out["receipts"] == []
    assert out["question"] == "How is your energy, from 1 to 5?"


@needs_db
async def test_the_nine_check_still_sees_the_users_number(db, tell, uid):
    await tell(uid, "k-1", "knee 5/10", fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": 5}, "knee 5/10"))
    assert (await tell(uid, "k-2", "energy 9 today", log("energy 9 today", energy=9)))["safety_level"] == "none"
    assert (await stored(db, uid))[-1][1] == 5
    out = await tell(uid, "k-3", "energy 9 and it's a 9 now", log("energy 9", energy=9))
    assert out["safety_level"] == "red"


@needs_db
async def test_a_description_does_not_hide_the_body_part(db, tell, uid):
    """The description used to replace the message, so the shoulder was not seen and the 7 went to the knee."""
    await tell(uid, "k-1", "knee 5/10", fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": 5}, "knee 5/10"))
    f = fact("symptom_reports", {"kind": "pain", "intensity": 7, "description": "it hurts a lot"}, "is 7/10")
    assert (await tell(uid, "k-2", "my shoulder is 7/10", f))["question"] == stages.WHERE_QUESTION
