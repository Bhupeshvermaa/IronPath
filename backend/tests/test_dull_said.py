""""Dull" can end a sharp pain, so it is stored only when the user says it (decided 21 Dec)."""
from __future__ import annotations

import pytest

from app.domain import health
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.stages import UNCLEAR_PAIN_QUESTION, active_pain
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer


@pytest.mark.parametrize("text, said", [
    ("My knee is a dull ache, 2/10", True), ("it's just achy now", True), ("the muscle is sore, about a 2", True),
    ("It feels TIGHT, 2/10", True), ("not sharp just a dull ache now, 2/10", True), ("not sharp, it aches", True),
    ("My knee pain is 2 out of 10 today", False), ("still hurts", False),
    ("It's not dull, 2 out of 10", False), ("it isn’t a dull ache, 2/10", False), ("not really a dull ache, 2/10", False),
    ("my doctor had a consoredated view, 2/10", False), ("", False),
])
def test_what_counts_as_saying_dull(text, said):
    assert health.says_dull(text) is said


def report(n, quality, table="symptom_reports", **more):
    p = {"body_region": "knee", **({"intensity": n} if n is not None else {}), **({"quality": quality} if quality else {})}
    return p | ({"kind": "pain"} if table == "symptom_reports" else {"constraint_type": "pain", "status": "resolved"}) | more


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, payload, table="symptom_reports", change="log"):
        ex = extraction(["general"], [fact(table, payload, text, change=change)])
        provider = ScriptedProvider(fast=[ex], reasoning=grounded_composer)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis),
                                        settings=settings), uid, text, key)
    return _tell


async def state(db, uid):
    """The newest report's quality, and whether a pain is active."""
    async with user_tx(db.engine, uid) as c:
        q = await c.fetchval("SELECT quality FROM symptom_reports WHERE user_id = $1 AND voided_at IS NULL "
                             "ORDER BY recorded_at DESC LIMIT 1", uid)
        return q, bool(await active_pain(c, uid))


@needs_db
@pytest.mark.parametrize("text, n, word, stored, active", [
    ("My knee is 2 out of 10 now", 2, "dull", None, True),               # borrowed: the sharp pain stays
    ("My knee is 2 out of 10 now", 2, "Dull ache", None, True),
    ("It's not dull, 2 out of 10", 2, "dull", None, True),
    ("Just a dull ache now, 2 out of 10", 2, "dull", "dull", False),
    ("It's like a knife, 2 out of 10", 2, "sharp", "sharp", True),       # never removed: only more careful
    ("Deep inside the knee, 2 out of 10", 2, "joint", "joint", True),
])
async def test_only_a_said_dull_ends_a_sharp_pain(db, tell, text, n, word, stored, active):
    uid = await make_user(db, "Asia/Kolkata")
    await tell(uid, "k-1", "sharp pain in my knee, 5 out of 10", report(5, "sharp"))
    await tell(uid, "k-2", text, report(n, word))
    assert await state(db, uid) == (stored, active)


@needs_db
async def test_a_borrowed_dull_with_no_score_is_asked_about(db, tell):
    uid = await make_user(db, "Asia/Kolkata")
    await tell(uid, "k-1", "sharp pain in my knee", report(None, "sharp"))
    await tell(uid, "k-2", "my knee still hurts", report(None, "dull"))
    assert await state(db, uid) == (None, True)
    fresh = await make_user(db, "Asia/Kolkata")
    assert (await tell(fresh, "k-3", "my knee hurts", report(None, "dull")))["question"] == UNCLEAR_PAIN_QUESTION


@needs_db
async def test_an_answer_to_the_coachs_question_counts(db, tell):
    uid = await make_user(db, "Asia/Kolkata")
    out = await tell(uid, "k-1", "my knee hurts", report(None, None))
    assert out["question"] == UNCLEAR_PAIN_QUESTION
    out = await tell(uid, "k-2", "the first one", report(None, "dull"))
    assert await state(db, uid) == ("dull", False) and out["question"] != UNCLEAR_PAIN_QUESTION
    await tell(uid, "k-3", "my knee is 3 out of 10", report(3, "dull"))     # the question is no longer the last one
    assert (await state(db, uid))[0] is None


@needs_db
async def test_a_pain_told_as_easing_is_read_the_same_way(db, tell):
    uid = await make_user(db, "Asia/Kolkata")
    await tell(uid, "k-1", "sharp pain in my knee, 5 out of 10", report(5, "sharp"))
    await tell(uid, "k-2", "my knee is better, 2 out of 10", report(2, "dull", "health_constraints"),
               table="health_constraints", change="relax_or_reset")
    assert await state(db, uid) == (None, True)
