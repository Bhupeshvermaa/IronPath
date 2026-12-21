"""A pain that was lost or could not be placed: never a weight increase, never "Got it" (decided 21 Dec)."""
from __future__ import annotations

import json

import pytest

from app.domain.decide import Decision, DecideInputs, decide
from app.domain.training import Progression, Readiness
from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline import stages
from app.pipeline.compose import fallback_reply
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact

UP = Progression(Decision.PROGRESS, ("TOP_OF_RANGE",), None)
REST = Progression(Decision.RECOVER, ("DELOAD",), None)


def training(**kw):
    kw = {"intents": ["general"], "pain_unclear": True, **kw}
    return next((d.decision.value, d.reason_codes) for d in decide(DecideInputs(**kw)) if d.domain == "training")


def test_no_weight_goes_up_while_a_pain_is_unclear():
    assert training(progressions=[UP]) == ("maintain", ("PAIN_UNCLEAR",))
    assert training(progressions=[UP], intents=["workout_question"]) == ("maintain", ("PAIN_UNCLEAR",))
    assert training() == ("maintain", ("PAIN_UNCLEAR",))
    assert training(progressions=[UP], pain_unclear=False, symptom_reported=True)[0] == "progress"


@pytest.mark.parametrize("kw, want", [
    ({"readiness": Readiness.YELLOW}, ("modify", ("READINESS_YELLOW",))),
    ({"progressions": [UP, REST]}, ("recover", ("DELOAD_WEEK",))),
    ({"constraint_changed": {"training"}}, ("modify", ("CONSTRAINT_CHANGED",))),
    ({"pain_flags": ["knee"], "progressions": [UP]}, ("modify", ("PAIN_FLAG",))),
    ({"clearance_pending": True}, ("maintain", ("CLEARANCE_PENDING",))),
])
def test_every_safer_decision_still_comes_first(kw, want):
    assert training(**kw) == want


def test_a_hold_and_a_red_turn_are_as_before():
    assert training(safety_hold=True)[0] == "escalate"
    assert [d.domain for d in decide(DecideInputs(intents=["general"], pain_unclear=True, safety_level="red"))] == ["safety"]


def test_the_fixed_reply_says_the_plan_is_unchanged():
    ds = decide(DecideInputs(intents=["general"], pain_unclear=True, progressions=[UP]))
    for decisions in (ds, []):
        assert fallback_reply(decisions, "Q?", safety_hold=False, unread=True)["message_markdown"] == "I haven't changed your plan."
    assert fallback_reply([], None, safety_hold=False)["message_markdown"].startswith("Got it.")


@pytest.fixture
def turn(db, redis, settings, monkeypatch):
    async def _turn(uid, key, text, *facts, ready=False):
        """The reasoning model is down, so the user sees the fixed reply. ready: a heavier weight is earned."""
        if ready:
            real = stages.s5_compute

            async def earned(*a, **k):
                comp = await real(*a, **k)
                comp.progressions = [UP]
                return comp
            monkeypatch.setattr(stages, "s5_compute", earned)
        ex = extraction(["general"], list(facts))
        p = ScriptedProvider(fast=[ex, ex], reasoning=[ProviderError("down")] * 2)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                   uid, text, key)
    return _turn


@pytest.fixture
async def uid(db):
    return await make_user(db, "Asia/Kolkata")


def pain(n, span, **more):
    return fact("symptom_reports", {"kind": "pain", "intensity": n, **more}, span)


def codes(out):
    return {d["domain"]: d["reason_codes"] for d in out["decisions"]}


OLD = "My knee pain is 5 out of 10"
OLD_LOW = "My knee pain is 2 out of 10"
OLD_WEIGHT = "I weighed 81.5 kg"


@needs_db
async def test_a_lost_pain_keeps_the_advice_for_the_active_one(turn, uid):
    await turn(uid, "k-1", OLD, pain(5, OLD, body_region="knee"))
    out = await turn(uid, "k-2", "it is 6 out of 10 at the moment", pain(5, OLD, body_region="knee"), ready=True)
    assert codes(out) == {"training": ["PAIN_FLAG"]} and out["question"] == stages.UNREAD_QUESTION
    assert "swap them" in out["message_markdown"] and "Got it" not in json.dumps(out)


@needs_db
async def test_a_lost_pain_with_none_active_never_raises_the_weights(turn, uid):
    await turn(uid, "k-1", OLD_LOW, pain(2, OLD_LOW, body_region="knee"))
    out = await turn(uid, "k-2", "it is 6 out of 10 at the moment", pain(2, OLD_LOW, body_region="knee"), ready=True)
    assert codes(out) == {"training": ["PAIN_UNCLEAR"]} and out["question"] == stages.UNREAD_QUESTION
    assert out["message_markdown"] == "I haven't changed your plan."


@needs_db
async def test_a_pain_that_cannot_be_placed_never_raises_the_weights(turn, uid):
    out = await turn(uid, "k-1", "it hurts, 6 out of 10", pain(6, "it hurts, 6 out of 10"), ready=True)
    assert codes(out) == {"training": ["PAIN_UNCLEAR"]} and out["question"] == stages.WHERE_QUESTION
    assert out["message_markdown"] == "I haven't changed your plan."


@needs_db
async def test_a_lost_weight_adds_no_training_advice(turn, uid):
    w = fact("measurements", {"metric": "body_weight", "value": 81.5, "unit": "kg", "series": "unspecified"},
             OLD_WEIGHT)
    await turn(uid, "k-1", OLD_WEIGHT, w)
    out = await turn(uid, "k-2", "same as before I think", w, ready=True)
    assert out["decisions"] == [] and out["question"] == stages.UNREAD_QUESTION
    assert out["message_markdown"] == "I haven't changed your plan."


@needs_db
async def test_a_lost_nine_is_still_red(turn, uid):
    await turn(uid, "k-1", OLD, pain(5, OLD, body_region="knee"))
    assert (await turn(uid, "k-2", "it is a 9 at the moment", pain(5, OLD, body_region="knee")))["safety_level"] == "red"
