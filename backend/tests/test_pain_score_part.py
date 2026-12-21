"""A single pain score is the user's latest one for the body part the sentence names (decided 21 Dec; validate._score_violations).
Changes ("from 4/10 to 6/10") have their own check (tests/test_pain_change.py). A row for every change of the word lists."""
from __future__ import annotations

import json

import pytest

from app.domain.health import body_parts
from app.llm.provider import ScriptedProvider
from app.pipeline.compose import repair_hints
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pain_change import check, told
from .test_pipeline import extraction, fact, grounded_composer

USUAL = told(("shoulder", 3), ("knee", 4), ("knee", 6))
SIDES = told(("left knee", 2), ("right knee", 6))
SORE = told(("knee", 2, "doms"), ("knee", 6))
WRONG = "is not the user's"


def said(text, items):
    """Every score in the text, each cited to a report that holds it, so only the new check can object."""
    by = {i["value"]["intensity"]: k for k, i in items.items()}
    return check(text, [(f"{n}{form}", ref) for n, ref in by.items() for form in ("/10", " out of 10") if f"{n}{form}" in text], items)


@pytest.mark.parametrize("text, items", [
    ("Your knee pain is 6/10.", USUAL), ("Your shoulder pain is 3/10.", USUAL), ("Your knee is 6/10 and your shoulder is 3/10.", USUAL),
    ("You have 6/10 in your knee and 3/10 in your shoulder.", USUAL), ("Knee: 6/10. Shoulder: 3/10.", USUAL), ("Shoulder: 3/10, knee: 6/10.", USUAL),
    ("At 6/10, your knee needs rest.", USUAL), ("Your shoulder is better, and at 6/10 your knee needs rest.", USUAL),
    ("6/10 knee pain and 3/10 shoulder pain.", USUAL), ("With knee pain at 6/10, skip shoulder work.", USUAL), ("Your sore knee is 6/10.", USUAL),
    ("Skip the leg press while your pain is 6/10.", USUAL), ("On the other hand, your pain is 6/10.", USUAL), ("Your **knee** pain is **6/10**.", USUAL),
    ("Your knee hurts more than the 3/10 in your shoulder.", USUAL), ("You told me your knee pain is 6/10 today.", USUAL),
    # the past
    ("Your knee pain was 4/10 last time.", USUAL), ("You reported 4/10 on Friday.", USUAL), ("You reported 4/10 for your knee.", USUAL), ("Your knee was 4/10.", USUAL),
    ("Your previous knee score of 4/10 has gone up.", USUAL),
    # no body part: the latest score of any pain
    ("Your pain is 6/10.", USUAL), ("Your pain is 3/10.", USUAL),
    ("Your right knee is 6/10.", SIDES), ("Your left knee is 2/10 and your right knee is 6/10.", SIDES),
    ("Your knee pain is 6/10.", told(("left knee", 6), ("right knee", 6))), ("Your knee pain is 6/10.", told(("left knee", 6))),
    ("Your lower back is 5/10.", told(("low_back", 5))), ("Your back pain is 5/10.", told(("lower back", 5))),
    ("Your knee pain is 6/10.", SORE), ("Your knee soreness is 2/10.", SORE), ("Your knee is 6/10.", SORE), ("Your knee is 2/10.", told(("knee", 2, "doms"))),
    ("Your knee pain is 6/10.", told(("knee", 6), ("knee", None))),
    # from the saved Gemini replies
    ("Since your knee pain is at 6 out of 10 and has worsened, please have a physiotherapist or doctor look at your knee.", USUAL),
    ("Since your knee pain has increased to an intensity of 6 out of 10 compared to your earlier log of 4 out of 10, please have a "
     "physiotherapist or doctor look at your knee.", USUAL),
    ("Since your knee pain is estimated at 6 out of 10 today, which is worse than your previous report of 4 out of 10, please swap any "
     "exercise that hurts your knee for one that doesn't.", USUAL),
])
def test_right_scores_pass(text, items):
    assert said(text, items) == []


@pytest.mark.parametrize("text, items", [
    ("Your knee pain is 3/10.", USUAL), ("Your knee is 3/10 and your shoulder is 6/10.", USUAL), ("You have 3/10 in your knee and 6/10 in your shoulder.", USUAL),
    ("With knee pain at 3/10, swap squats.", USUAL), ("At 3/10, your knee is fine.", USUAL), ("Your knee pain is a 3 out of 10.", USUAL), ("Knee: 3/10.", USUAL),
    ("Your knee pain was 3/10 last time.", USUAL), ("Your hip pain is 3/10.", USUAL), ("Your **knee** pain is **3/10**.", USUAL),
    # not the latest
    ("Your knee pain is 4/10 now.", USUAL), ("Your knee pain is 4/10.", USUAL), ("Compared with last time, your knee is 4/10.", USUAL),
    ("You reported 4/10 in your knee today.", USUAL), ("Your pain is 4/10.", USUAL), ("Your knee pain is 6/10.", told(("knee", 6), ("knee", 2))),
    ("After your last set, your knee is 4/10.", USUAL), ("You've had knee pain at 4/10 all day.", USUAL), ("You said your knee is 4/10.", USUAL),
    ("You told me it's at 4/10.", USUAL),
    # sides and soreness
    ("Your right knee is 2/10.", SIDES), ("Your left knee is 6/10.", SIDES), ("Your knee pain is 2/10.", SIDES), ("Your knee pain is 6/10.", SIDES),
    ("Your knee pain is 2/10.", SORE), ("Your knee is 2/10.", SORE), ("Your knee soreness is 6/10.", SORE),
])
def test_wrong_scores_are_rejected(text, items):
    v = said(text, items)
    assert any(WRONG in x for x in v), v


def test_a_near_miss_is_not_the_score():
    assert any(WRONG in v for v in check("Your knee pain is 5.7/10.", [("5.7/10", "f_1")], USUAL))


def test_with_no_reports_and_for_energy_the_old_rules_decide():
    none = {"f_1": {"kind": "FACT", "type": "recovery_log", "value": {"sleep_hours": 7}}}
    assert not any(WRONG in v for v in check("Your knee pain is 3/10.", [], none))
    v = check("Your energy is 8/10 and your knee is 6/10.", [("6/10", "f_1")], USUAL)
    assert v == ["UNGROUNDED: '8/10'"]


def test_exercises_and_sayings_are_not_body_parts():
    assert body_parts("Do leg press, calf raises, hip thrusts and shoulder work; on the other hand, rest.") == []
    assert [p for _, p in body_parts("Your left knee, lower back and shoulder")] == ["left knee", "lower back", "shoulder"]


def test_the_repair_is_told_what_to_do():
    [hint] = repair_hints(["MISMATCH: '3/10' is not the user's latest pain score for the knee"], [])
    assert "latest" in hint and "body part" in hint


@needs_db
@pytest.mark.parametrize("score, drafts", [(6, 1), (3, 2)])
async def test_in_a_chat(db, redis, settings, score, drafts):
    uid = await make_user(db, "Asia/Kolkata")
    line = f"Your knee pain is {score}/10."

    def compose(messages, schema):
        items = json.loads(messages[-1]["content"])["context_packet"]["items"]
        ref = next(i["id"] for i in items if i["type"] == "symptom" and i["value"]["intensity"] == score)
        return {**grounded_composer(messages, schema), "message_markdown": f"{line} Swap any exercise that hurts it.",
                "claims": [{"text": f"{score}/10", "ref": ref}]}
    for i, (part, n) in enumerate((("shoulder", 3), ("knee", 6))):
        text = f"{part} is {n}/10"
        ex = extraction(["recovery_check"], [fact("symptom_reports", {"kind": "pain", "body_region": part, "intensity": n}, text)])
        p = ScriptedProvider(fast=[ex], reasoning=compose if i else grounded_composer)
        out = await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings), uid, text, f"k-{i}")
    assert sum(t.value == "reasoning" for t, _ in p.calls) == drafts and (line in out["message_markdown"]) is (score == 6)
