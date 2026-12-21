"""A 9 or 10 is red with an active pain, or after the coach's score question, even when S2 reports no pain (21 Dec)."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.domain import safety
from app.llm.provider import ProviderError, ScriptedProvider
from app.llm.schemas import Extraction
from app.pipeline import stages
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact, grounded_composer

DOWN = ProviderError("down")


def energy(n, span, **kw):
    return fact("recovery_logs", {"energy": n}, span, **kw)


def score_questions_in_the_code():
    """Every text in stages.py that asks for a score out of ten, with "knee" in its blanks."""
    out = set()
    for node in ast.walk(ast.parse(Path(stages.__file__).read_text())):
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "knee" for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "\n" not in node.value:
            text = node.value
        else:
            continue
        if re.search(r"0 to 10|zero to ten", text) and re.match(r"[A-Z].*\w \w+ ", text):
            out.add(text)
    return sorted(out)


def test_every_score_question_is_known():
    found = score_questions_in_the_code()
    assert len(found) >= 5, found
    for q in found:
        assert safety.SCORE_QUESTION.search(q), q
        assert safety.severe_answer_flags("9", "Swap squats for now.\n\n" + q), q
    for q in (stages.UNCLEAR_PAIN_QUESTION, stages.UNREAD_QUESTION, "How did you sleep?", "How bad is the traffic?"):
        assert not safety.SCORE_QUESTION.search(q), q


# (message, S2's facts, is a 9 left over?)
@pytest.mark.parametrize("text, facts, left", [
    ("It's a 9 now", [], True), ("9", [], True), ("nine out of ten", [], True), ("It's a 4 now", [], False),
    ("slept 9 hours", [], False), ("Slept badly, energy 9 today", [energy(9, "energy 9")], False),
    ("Slept badly, energy 9 today", [energy(9, "Slept badly, energy 9 today")], False),
    ("Slept badly, energy 9 today", [], True), ("Slept badly, energy 9 today", [energy(5, "energy 9")], True),
    ("energy 9 and it's a 9 now", [energy(9, "energy 9")], True),
    ("energy 9 and it's a 9 now", [energy(9, "energy 9 and it's a 9 now")], True),
    ("energy 9, stress nine", [energy(9, "energy 9"), fact("recovery_logs", {"stress": 9}, "stress nine")], False),
    ("stress is 9/10", [fact("recovery_logs", {"stress": 9}, "stress is 9/10")], False),
    ("stress is 9 out of 10", [fact("recovery_logs", {"stress": "9"}, "stress is 9 out of 10")], False),
    ("ate 9 almonds", [fact("food_logs", {"description": "9 almonds"}, "ate 9 almonds")], False),
    ("legs are a 9, so sore", [fact("symptom_reports", {"kind": "doms", "intensity": 9}, "legs are a 9, so sore")], False),
    ("what if it got to a 9", [fact("symptom_reports", {"kind": "pain", "intensity": 9}, "what if it got to a 9",
                                    hypothetical=True)], False),
    ("It's a 9 now", [energy(9, "It's a 9 now")], True),             # S2 may misread the score itself as energy
    ("my knee is a 9", [energy(9, "my knee is a 9")], True), ("pain at 9", [energy(9, "pain at 9")], True),
    ("it is a 10 now, slept ok", [fact("recovery_logs", {"local_date": "2026-10-10", "sleep_quality": 3},
                                       "it is a 10 now, slept ok")], True),
    ("energy 9", [energy(9, "energy 9 yesterday")], True),
])
def test_only_a_number_s2_gave_to_something_else_is_explained(text, facts, left):
    assert stages.nine_left_over(Extraction.model_validate(extraction(["general"], facts)), text) is left


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, *facts):
        fast = [DOWN] if facts == (DOWN,) else [extraction(["general"], list(facts))]
        p = ScriptedProvider(fast=fast, reasoning=grounded_composer)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                   uid, text, key)
    return _tell


@pytest.fixture
async def uid(db):
    return await make_user(db, "Asia/Kolkata")


def pain(n, span, region="knee", **more):
    return fact("symptom_reports", {"kind": "pain", "body_region": region, "intensity": n, **more}, span)


async def level(tell, uid, text, *facts):
    return (await tell(uid, "k-9", text, *facts))["safety_level"]


@needs_db
async def test_with_an_active_pain_a_nine_is_red(tell, uid):
    await tell(uid, "k-1", "knee 5/10", pain(5, "knee 5/10"))
    out = await tell(uid, "k-2", "It's a 9 now")
    assert out["safety_level"] == "red" and out["decisions"][0]["reason_codes"] == ["S1_SEVERE_PAIN"]


@needs_db
@pytest.mark.parametrize("text, facts, want", [
    ("Slept badly, energy 9 today", [energy(9, "energy 9")], "none"), ("It's a 9 now", [DOWN], "red"),
    ("slept 9 hours", [DOWN], "none"), ("It's a 4 now", [DOWN], "none"), ("slept 9 hours", [], "none"),
])
async def test_with_an_active_pain(tell, uid, text, facts, want):
    await tell(uid, "k-1", "knee 5/10", pain(5, "knee 5/10"))
    assert await level(tell, uid, text, *facts) == want


@needs_db
@pytest.mark.parametrize("facts", [[], [DOWN]])
async def test_with_no_pain_nothing_changes(tell, uid, facts):
    assert await level(tell, uid, "I'd rate that workout a 9", *facts) == "none"


@needs_db
async def test_a_pain_that_ended_no_longer_counts(tell, uid):
    await tell(uid, "k-1", "knee 5/10", pain(5, "knee 5/10"))
    await tell(uid, "k-2", "knee is 1/10", pain(1, "knee is 1/10"))
    assert await level(tell, uid, "I'd rate that workout a 9") == "none"


@needs_db
@pytest.mark.parametrize("facts", [[], [DOWN], [energy(9, "about a 9, tired")]])
async def test_an_answer_to_the_coachs_question_is_red(tell, uid, facts):
    assert (await tell(uid, "k-1", "it hurts", pain(None, "it hurts", None)))["question"] == stages.WHERE_QUESTION
    assert await level(tell, uid, "about a 9, tired", *facts) == "red"
