"""A pain told without a body part gets it from what is stored, or the coach asks (decided 21 Dec)."""
from __future__ import annotations

import pytest

from app.domain import health
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.stages import UNCLEAR_PAIN_QUESTION, WHERE_QUESTION, active_pain
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer


@pytest.mark.parametrize("text, named", [
    ("my shoulder is 6/10", True), ("Lower back is a 5", True), ("my chest hurts", True), ("head hurts, 4", True),
    ("both KNEES, 5/10", True), ("my back is worse", True), ("it hurts in my upper back again", True),
    ("It's worse now, 7 out of 10", False), ("the pain is back, 6/10", False), ("it came back, a 6", False),
    ("it's back again", False), ("7", False), ("", False),
])
def test_a_named_body_part_is_seen(text, named):
    assert health.names_body_part(text) is named


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, *payloads, change="log", span=None):
        ex = extraction(["general"], [fact("symptom_reports", {"kind": "pain", **p}, span or text, change=change) for p in payloads])
        p = ScriptedProvider(fast=[ex], reasoning=grounded_composer)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                   uid, text, key)
    return _tell


@pytest.fixture
async def uid(db):
    return await make_user(db, "Asia/Kolkata")


async def reports(db, u):
    async with user_tx(db.engine, u) as c:
        return [(r["body_region"], r["intensity"], r["kind"]) for r in await c.fetch(
            "SELECT body_region, intensity, kind FROM symptom_reports WHERE user_id = $1 ORDER BY recorded_at", u)]


async def pains(db, u):
    async with user_tx(db.engine, u) as c:
        return {a["region_said"]: a["intensity"] for a in await active_pain(c, u)}


def domains(out):
    return {d["domain"] for d in out["decisions"]}


pytestmark = needs_db
NO_REGION = [{}, {"body_region": None}, {"body_region": ""}, {"body_region": "unspecified"}, {"body_region": 3}]


@pytest.mark.parametrize("said", ["knee", "left knee"])
@pytest.mark.parametrize("blank", NO_REGION)
async def test_the_one_active_pain_gets_worse_and_is_referred(db, tell, uid, said, blank):
    await tell(uid, "k-1", f"{said} pain 5/10", {"body_region": said, "intensity": 5})
    out = await tell(uid, "k-2", "It's worse now, 7 out of 10", {"intensity": 7, **blank})
    assert (await reports(db, uid))[-1] == (said, 7, "pain") and await pains(db, uid) == {said: 7}
    assert "referral" in domains(out)


async def test_a_lower_score_ends_it(db, tell, uid):
    await tell(uid, "k-1", "knee pain 5/10", {"body_region": "knee", "intensity": 5})
    await tell(uid, "k-2", "it's a 2 now", {"intensity": 2})
    assert await pains(db, uid) == {}


async def test_two_pains_are_asked_about(db, tell, uid):
    await tell(uid, "k-1", "knee 5/10, left shoulder 6/10", {"body_region": "knee", "intensity": 5},
               {"body_region": "left shoulder", "intensity": 6})
    out = await tell(uid, "k-2", "It's worse now, 7 out of 10", {"intensity": 7})
    assert out["question"] == "Is that your knee or your left shoulder? Please say which, with a score from 0 to 10."
    assert len(await reports(db, uid)) == 2 and "PAIN_FLAG" in str(out["decisions"])


@pytest.mark.parametrize("blank", NO_REGION)
async def test_with_no_pain_on_record_it_asks_where(db, tell, uid, blank):
    out = await tell(uid, "k-1", "it hurts, 6 out of 10", {"intensity": 6, **blank})
    assert out["question"] == WHERE_QUESTION and await reports(db, uid) == [] and out["receipts"] == []


@pytest.mark.parametrize("span", [None, "7 out of 10"])          # S2 may quote only the score
async def test_a_body_part_s2_left_out_is_never_guessed(db, tell, uid, span):
    await tell(uid, "k-1", "knee pain 5/10", {"body_region": "knee", "intensity": 5})
    out = await tell(uid, "k-2", "my shoulder is 7 out of 10", {"intensity": 7}, span=span)
    assert out["question"] == WHERE_QUESTION and await pains(db, uid) == {"knee": 5}


@pytest.mark.parametrize("n", [9, 10])
@pytest.mark.parametrize("known", [[], ["knee"], ["knee", "shoulder"]])
async def test_a_nine_is_red_in_every_case(tell, uid, n, known):
    if known:
        await tell(uid, "k-1", "it hurts 5/10", *({"body_region": r, "intensity": 5} for r in known))
    assert (await tell(uid, "k-2", f"it's a {n} now", {"intensity": n}))["safety_level"] == "red"


@pytest.mark.parametrize("kind", ["pain", "doms"])
async def test_an_answer_is_about_the_pain_the_coach_asked_about(db, tell, uid, kind):
    """The shoulder was asked about, so "the first one" is not the knee, though that is the one active pain."""
    await tell(uid, "k-1", "knee pain 5/10", {"body_region": "knee", "intensity": 5})
    assert (await tell(uid, "k-2", "my shoulder hurts", {"body_region": "shoulder"}))["question"] == UNCLEAR_PAIN_QUESTION
    await tell(uid, "k-3", "the first one", {"quality": "dull", "kind": kind})
    assert (await reports(db, uid))[-1] == ("shoulder", None, kind) and await pains(db, uid) == {"knee": 5}


async def test_a_question_about_two_pains_at_once_is_not_guessed(db, tell, uid):
    await tell(uid, "k-1", "my knee and shoulder hurt", {"body_region": "knee"}, {"body_region": "shoulder"})
    out = await tell(uid, "k-2", "the second one", {"quality": "sharp"})
    assert len(await reports(db, uid)) == 2
    assert out["question"] == "Is that your knee or your shoulder? Please say which, with a score from 0 to 10."


async def test_the_score_question_names_its_pain(db, tell, uid):
    await tell(uid, "k-1", "knee 5/10", {"body_region": "knee", "intensity": 5})
    out = await tell(uid, "k-2", "sharp pain in my left elbow", {"body_region": "left elbow", "quality": "sharp"})
    assert out["question"] == "How bad is the sharp pain in your left elbow, from 0 to 10?"
    await tell(uid, "k-3", "about a 6", {"intensity": 6})
    assert await pains(db, uid) == {"knee": 5, "left elbow": 6}


async def test_an_old_question_no_longer_counts(db, tell, uid):
    await tell(uid, "k-1", "my shoulder hurts", {"body_region": "shoulder"})
    await tell(uid, "k-2", "knee pain 5/10", {"body_region": "knee", "intensity": 5})
    await tell(uid, "k-3", "it's a 6 now", {"intensity": 6})
    assert await pains(db, uid) == {"knee": 6}


async def test_soreness_without_a_place_is_no_pain(db, tell, uid):
    await tell(uid, "k-1", "knee pain 5/10", {"body_region": "knee", "intensity": 5})
    await tell(uid, "k-2", "a bit sore, 2/10", {"intensity": 2, "kind": "doms"})
    assert await pains(db, uid) == {"knee": 5} and len(await reports(db, uid)) == 1


async def test_a_named_region_is_kept(db, tell, uid):
    await tell(uid, "k-1", "knee pain 5/10", {"body_region": "knee", "intensity": 5})
    await tell(uid, "k-2", "elbow 6/10", {"body_region": "elbow", "intensity": 6})
    assert await pains(db, uid) == {"knee": 5, "elbow": 6}
