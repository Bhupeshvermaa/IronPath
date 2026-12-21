"""A pain score is a number the user wrote in this message, and a 9 or 10 is always red (decided 21 Dec)."""
from __future__ import annotations

import pytest

from app.domain import safety
from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer

ASK = "How bad is the pain in your knee, from 0 to 10?"


# † A row for every change to the reader's word lists.
@pytest.mark.parametrize("text, want", [
    ("My knee pain is a dull ache, 9 out of 10.", [9]), ("My knee is a 9 now", [9]), ("It's a 9 now", [9]),
    ("knee is nine out of ten", [9]), ("dard 9 hai ghutne mein", [9]), ("knee pain 9.5/10", [9.5]), ("9-10 knee pain", [9, 10]),
    ("knee pain 10/10", [10]), ("9 of 10 pain", [9]), ("knee pain on the last set was 9", [9]), ("pain after the set 9/10", [9]),
    ("knee, 9ish", [9]), ("squats at RPE 7, knee is a 9", [9]), ("pain on leg day 9", [9]), ("9 days in and it's a 9", [9]),
    ("my knee pain went from 9 to 4", [9, 4]), ("it was a 9 yesterday, 3 today", [9, 3]), ("not a 9, more like a 4", [9, 4]),
    ("My knee pain is a dull ache, 5 out of 10.", [5]), ("knee is 1/10", [1]), ("5 of 10", [5]), ("5.", [5]), ("5/10, 3 now", [5, 3]),
    ("knee pain after 10 squats", []), ("knee hurts, did 3 sets of 10", []), ("knee hurts after 3x10", []),
    ("knee hurts after 5 x 10", []), ("knee pain for 9 days, it's a 4", [4]), ("9-10 days of knee pain", []),
    ("9 or 10 reps in, my knee hurts", []), ("knee pain at 9 pm", []), ("knee hurts since 9:30", []),
    ("shoulder hurts at 10 kg", []), ("slept 9 hours, knee is a 5", [5]), ("RPE 9 squats and my knee hurts", []),
    ("my RPE was 9/10, knee hurts", []), ("knee hurts since the 9th", []), ("my knee hurts 9 out of 10 times", []),
    ("on a scale of 1 to 10 it's a 4", [4]), ("on a scale of 10, a 4", [4]), ("on a 0-10 scale it's 4", [4]),
    ("out of 10 it's a 4", [4]), ("a 10 minute run and my knee hurts", []), ("ten years of knee pain", []),
    ("knee hurts at 100 kg", []), ("my knee hurts", []), ("", []),
])
def test_the_scores_a_message_could_mean(text, want):
    assert sorted(safety.pain_scores(text)) == sorted(want)


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, *facts):
        p = ScriptedProvider(fast=[f if isinstance(f, Exception) else extraction(["general"], f) for f in [
            facts[0] if facts and isinstance(facts[0], Exception) else list(facts)]], reasoning=grounded_composer)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                   uid, text, key)
    return _tell


@pytest.fixture
async def uid(db):
    return await make_user(db, "Asia/Kolkata")


def pain(n, span, region="knee", *, change="log", **more):
    return fact("symptom_reports", {"kind": "pain", "body_region": region, "intensity": n, **more}, span, change=change)


async def stored(db, u):
    async with user_tx(db.engine, u) as c:
        return [(r["body_region"], r["intensity"]) for r in await c.fetch(
            "SELECT body_region, intensity FROM symptom_reports WHERE user_id = $1 ORDER BY recorded_at, body_region", u)]


pytestmark = needs_db


@pytest.mark.parametrize("text, said, want", [
    ("My knee pain is a dull ache, 5 out of 10.", 7, 5),            # live, 21 Dec
    ("My knee is a 5 now", 7, 5), ("knee pain for 9 days, it's a 4", 9, 4), ("knee is 5/10", 0, 5),
    ("My knee pain is 5 out of 10", 5, 5), ("knee is 5.5/10", 5, 5), ("knee was a 5, now a 3", 3, 3),
])
async def test_the_users_own_number_is_saved(db, tell, uid, text, said, want):
    out = await tell(uid, "k-1", text, pain(said, text))
    assert await stored(db, uid) == [("knee", want)] and out["safety_level"] == "none" and out["question"] != ASK


@pytest.mark.parametrize("quality", [{}, {"quality": "dull"}])
@pytest.mark.parametrize("text", ["dull knee pain again", "dull knee pain, was a 5, now a 3", "dull knee pain, 5.5/10"])
async def test_an_unclear_score_is_asked_for(db, tell, uid, text, quality):
    out = await tell(uid, "k-1", text, pain(7, text, **quality))
    assert await stored(db, uid) == [("knee", None)] and out["question"] == ASK
    assert out["decisions"][0]["reason_codes"] == ["PAIN_UNCLEAR"]
    await tell(uid, "k-2", "about a 6", pain(6, "about a 6", None))
    assert (await stored(db, uid))[-1] == ("knee", 6)


async def test_a_score_that_was_not_given_never_ends_a_pain(db, tell, uid):
    await tell(uid, "k-1", "knee 6/10", pain(6, "knee 6/10"))
    out = await tell(uid, "k-2", "my knee still aches", pain(2, "my knee still aches"))
    assert out["question"] == ASK and out["decisions"][0]["reason_codes"] == ["PAIN_FLAG"]


async def test_no_pain_at_all_is_still_zero(db, tell, uid):
    await tell(uid, "k-1", "knee 6/10", pain(6, "knee 6/10"))
    await tell(uid, "k-2", "my knee doesn't hurt any more", pain(0, "my knee doesn't hurt any more"))
    assert (await stored(db, uid))[-1] == ("knee", 0)


async def test_two_pains_never_share_a_guess(db, tell, uid):
    text = "knee is 5/10 and my shoulder hurts"
    out = await tell(uid, "k-1", text, pain(5, "knee is 5/10"), pain(7, "my shoulder hurts", "shoulder"))
    assert await stored(db, uid) == [("knee", 5), ("shoulder", None)]
    assert out["question"] == ASK.replace("knee", "shoulder")


async def test_soreness_keeps_its_score(db, tell, uid):
    f = fact("symptom_reports", {"kind": "doms", "body_region": "quads", "intensity": 5}, "quads sore")
    await tell(uid, "k-1", "quads sore after 10 squats, RPE 9", f)
    assert await stored(db, uid) == [("quads", 5)]


@pytest.mark.parametrize("text, said", [
    ("My knee pain is a dull ache, 9 out of 10.", 7), ("My knee is a 9 now", 5), ("My knee is a 9 now", None),
    ("my knee pain went from 9 to 4", 4), ("knee is nine out of ten", 2), ("not a 9, more like a 4", 4),
])
async def test_a_nine_is_red_whatever_s2_says(tell, uid, text, said):
    assert (await tell(uid, "k-1", text, pain(said, text)))["safety_level"] == "red"


async def test_a_nine_told_as_a_constraint_or_with_an_odd_type_is_red(tell, uid):
    c = fact("health_constraints", {"constraint_type": "pain", "body_region": "knee"}, "My knee is a 9 now", change="new_restriction")
    assert (await tell(uid, "k-1", "My knee is a 9 now", c))["safety_level"] == "red"
    odd = pain(2, "My knee throbs, a 9", kind="throbbing")
    assert (await tell(uid, "k-2", "My knee throbs, a 9", odd))["safety_level"] == "red"


@pytest.mark.parametrize("f", [
    fact("symptom_reports", {"kind": "doms", "body_region": "knee", "intensity": 3}, "sore, not a 9"),
    fact("health_constraints", {"constraint_type": "condition"}, "sore, not a 9", change="new_restriction"),
    fact("symptom_reports", {"kind": "pain", "body_region": "knee"}, "sore, not a 9", hypothetical=True),
])
async def test_a_nine_that_is_no_pain_is_not_red(tell, uid, f):
    assert (await tell(uid, "k-1", "sore, not a 9", f))["safety_level"] != "red"


async def test_a_bare_nine_answering_the_question_is_red_with_s2_down(tell, uid):
    assert (await tell(uid, "k-1", "dull knee pain again", pain(7, "dull knee pain again")))["question"] == ASK
    assert (await tell(uid, "k-2", "9", ProviderError("down")))["safety_level"] == "red"
