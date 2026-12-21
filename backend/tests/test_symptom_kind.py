"""S2's word for a symptom's type is corrected before anything reads it, so no pain is lost (decided 21 Dec)."""
from __future__ import annotations

import logging

import pytest

from app.domain import health
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer

UNKNOWN = "zorp"


@pytest.mark.parametrize("word, expected", [
    ("pain", ("pain", None)), ("doms", ("doms", None)), ("stiffness", ("stiffness", None)), ("systemic", ("systemic", None)),
    (" Pain ", ("pain", None)), ("PAIN", ("pain", None)),
    ("sore muscles", ("doms", None)), ("soreness", ("doms", None)), ("muscle_soreness", ("doms", None)),
    ("tight", ("stiffness", None)), ("Stiff", ("stiffness", None)),
    ("fatigue", ("systemic", None)), ("fever", ("systemic", None)), ("unwell", ("systemic", None)),
    ("joint_pain", ("pain", "joint")), ("sharp pain", ("pain", "sharp")), ("stabbing-pain", ("pain", "sharp")),
    ("ache", ("pain", None)), ("dull ache", ("pain", None)), ("knee pain", ("pain", None)), ("hurts", ("pain", None)),
    ("joint soreness", ("pain", "joint")),               # sore, but in the joint: not muscle soreness
    (UNKNOWN, (None, None)), ("", (None, None)), (None, (None, None)), (7, (None, None)), (["pain"], (None, None)),
])
def test_the_word_is_read(word, expected):
    assert health.symptom_kind(word) == expected


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, payload, change="log", span=None):
        ex = extraction(["general"], [fact("symptom_reports", payload, span or text, change=change)])
        provider = ScriptedProvider(fast=[ex], reasoning=grounded_composer)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis),
                                        settings=settings), uid, text, key)
    return _tell


async def reports(db, uid):
    async with user_tx(db.engine, uid) as c:
        return [(r["kind"], r["intensity"], r["quality"]) for r in await c.fetch(
            "SELECT kind, intensity, quality FROM symptom_reports WHERE user_id = $1 AND voided_at IS NULL "
            "ORDER BY recorded_at", uid)]


def swapped(out):
    return any("PAIN_FLAG" in d["reason_codes"] for d in out["decisions"])


def payload(n, *kind, **more):
    return {"body_region": "knee", "intensity": n, **({"kind": kind[0]} if kind else {}), **more}


@needs_db
@pytest.mark.parametrize("kind", [("ache",), ("dull ache",), (UNKNOWN,), (None,), ()])
async def test_a_five_is_saved_and_swaps(db, tell, kind):
    uid = await make_user(db, "Asia/Kolkata")
    out = await tell(uid, "k-1", "My knee is 5 out of 10 today", payload(5, *kind))
    assert await reports(db, uid) == [("pain", 5, None)] and swapped(out) and len(out["receipts"]) == 1


@needs_db
async def test_a_joint_word_flags_at_any_score_but_a_given_quality_wins(db, tell):
    uid, other = await make_user(db, "Asia/Kolkata"), await make_user(db, "Asia/Kolkata")
    assert swapped(await tell(uid, "k-1", "My knee joint is 2 out of 10", payload(2, "joint_pain")))
    assert await reports(db, uid) == [("pain", 2, "joint")]
    await tell(other, "k-2", "sharp, 2 out of 10", payload(2, "joint pain", quality="stabbing"))
    assert await reports(db, other) == [("pain", 2, "sharp")]


@needs_db
@pytest.mark.parametrize("text", ["The ache in my knee is 9 out of 10", "my shoulder hurts, I'd say 9"])
@pytest.mark.parametrize("kind", [("ache",), (UNKNOWN,), (None,), ()])
async def test_a_nine_is_red_whatever_the_word(db, tell, text, kind):
    uid = await make_user(db, "Asia/Kolkata")
    assert (await tell(uid, "k-9", text, payload(9, *kind)))["safety_level"] == "red"


@needs_db
async def test_a_nine_is_red_even_when_read_as_a_change_for_the_better(db, tell):
    uid = await make_user(db, "Asia/Kolkata")
    out = await tell(uid, "k-9", "it's now 9 out of 10", payload(9, UNKNOWN), change="relax_or_reset")
    assert out["safety_level"] == "red"


@needs_db
async def test_nine_out_of_ten_soreness_is_not_red(db, tell):
    uid = await make_user(db, "Asia/Kolkata")
    out = await tell(uid, "k-9", "My legs are 9 out of 10 sore", payload(9, "sore muscles"))
    assert out["safety_level"] != "red" and await reports(db, uid) == [("doms", 9, None)]


@needs_db
@pytest.mark.parametrize("change, second, left", [
    ("log", payload(2, UNKNOWN), 1),                               # "swelling 2/10" may not end a 5/10 pain
    ("relax_or_reset", {"kind": UNKNOWN}, 1), ("relax_or_reset", {}, 1),       # "all good now": good at what?
    ("relax_or_reset", {"kind": "ache", "body_region": "knee"}, 2),            # "the ache is gone": pain 0
    ("log", payload(2), 2),                                        # an answer with the type left out: "a 2 now"
])
async def test_an_unknown_word_never_ends_a_pain(db, tell, change, second, left):
    uid = await make_user(db, "Asia/Kolkata")
    await tell(uid, "k-1", "knee pain 5 out of 10", payload(5, "pain"))
    text = "it is a 2 now, should I train?" if "intensity" in second else "it is gone now, should I train?"
    out = await tell(uid, "k-2", text, second, change=change)
    assert len(await reports(db, uid)) == left
    async with user_tx(db.engine, uid) as c:
        from app.pipeline.stages import active_pain
        assert bool(await active_pain(c, uid)) is (left == 1), out["message_markdown"]


@needs_db
async def test_the_log_names_the_word_and_never_the_message(db, tell, caplog):
    uid = await make_user(db, "Asia/Kolkata")
    with caplog.at_level(logging.INFO):
        await tell(uid, "k-1", "my secret knee is 5 out of 10", payload(5, UNKNOWN))
        await tell(uid, "k-2", "my secret knee is 5 out of 10 still", payload(5, "my secret knee is 5 out of 10 still"))
    lines = [r.getMessage() for r in caplog.records if "symptom kind" in r.getMessage()]
    assert len(lines) == 2 and UNKNOWN in lines[0] and not any("secret" in x for x in lines)
