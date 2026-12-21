"""Plain wording and its numbers (decided 21 Dec): the prompt asks for everyday words ("3 reps left", not "RIR 3"), and S8
reads every number of sets, reps, reps left or RIR, so a wrong one is rejected however it is written. A row for every change."""
from __future__ import annotations

import pytest

from app.domain.validate import PacketView, validate
from app.llm.prompts import COACH_SYSTEM_PROMPT
from app.pipeline.packet import Packet

ITEMS = {"p_1": {"type": "session_modification", "kind": "RULE", "domain": "training", "value": {"min_rir": 3, "sets_change_pct": -40}},
         "f_1": {"type": "recovery_log", "kind": "FACT", "value": {"sleep_hours": 4}}}
ITEMS_TODAY = {**ITEMS, "e_1": {"type": "readiness", "kind": "EST", "value": "yellow"}}
DECISION = {"domain": "training", "decision": "modify", "reason_codes": ["READINESS_YELLOW"], "allowed_alternatives": ["recover"],
            "proposed_changes": [{"type": "session_modification", "min_rir": 3, "sets_change_pct": -40}]}


def check(text, *claims):
    resp = {"message_markdown": text, "decisions": [{k: DECISION[k] for k in ("domain", "decision", "reason_codes")}],
            "recommendations": [], "question": None, "next_action": {"label": "Open today's plan", "type": "open_dashboard"},
            "claims": [{"text": t, "ref": r} for t, r in claims]}
    return validate(resp, PacketView(items=ITEMS_TODAY, alias_map={k: k for k in ITEMS_TODAY}, decisions=[DECISION])).violations


@pytest.mark.parametrize("text, claims", [
    ("Train lighter today: do 40% fewer sets and stop each set with about 3 reps left in you.", [("40% fewer sets", "p_1"), ("3 reps left", "p_1")]),
    ("Stop each set when you could still do 3 more reps.", [("3 more reps", "p_1")]), ("Keep 3 reps in reserve.", [("3 reps", "p_1")]),
    ("Keep a minimum RIR of 3.", [("RIR of 3", "p_1")]), ("Keep 3 RIR.", [("3 RIR", "p_1")]),
    ("You slept 4 hours, so you're not fully recovered today. Train lighter.", [("4 hours", "f_1")]),
    ("Swap any exercise that hurts your knee for one that doesn't.", []), ("Do fewer sets and leave a few reps in you.", []),
])
def test_plain_and_right_passes(text, claims):
    assert check(text, *claims) == []


@pytest.mark.parametrize("text", [
    "Keep a minimum RIR of 8.", "Keep 8 RIR.", "Keep RIR 8.", "Keep your RIR at 8.", "Keep RIR at least 8.", "Stop each set with about 8 reps left in you.",
    "Stop when you could do 8 more reps.", "Leave 8 reps in reserve.", "Do 3 sets instead of 5.", "Do 3 sets of 8 reps.", "Do 4 hard sets.",
    "Do 6-8 reps.", "Do 6 to 8 repetitions.", "Do 2 fewer sets.",
])
def test_a_number_with_no_source_is_rejected(text):
    assert any(v.startswith("UNGROUNDED") for v in check(text))


@pytest.mark.parametrize("text, claim", [("Stop with 8 reps left.", "8 reps left"), ("Keep an RIR of 8.", "RIR of 8"),
                                         ("Do 40 fewer sets.", "40 fewer sets"), ("Stop with 40 reps left.", "40 reps left")])
def test_a_wrong_number_is_rejected_with_a_source(text, claim):
    assert any(v.startswith("MISMATCH") for v in check(text, (claim, "p_1")))


def test_whole_numbers_reach_the_model_without_a_decimal():
    pkt = Packet(user={"weight": 81.0}, intents=[], safety={})
    pkt.add("FACT", "00000000-0000-0000-0000-000000000001", "recovery_log", {"sleep_hours": 4.0, "energy": 2, "note": None})
    pkt.add("FACT", "00000000-0000-0000-0000-000000000002", "measurement", 81.5, ok=True)
    seen = pkt.for_model()
    assert str(seen["user"]["weight"]) == "81" and str(seen["items"][0]["value"]["sleep_hours"]) == "4"
    assert seen["items"][1]["value"] == 81.5 and seen["items"][1]["ok"] is True


def test_the_prompt_gives_plain_examples_only():
    prompt = " ".join(COACH_SYSTEM_PROMPT.split())
    assert "readiness check is yellow" not in prompt and "3 reps left" in prompt


def readiness(text, level):
    items = {**ITEMS, **({"e_1": {"type": "readiness", "kind": "EST", "value": level}} if level else {})}
    resp = {"message_markdown": text, "decisions": [{k: DECISION[k] for k in ("domain", "decision", "reason_codes")}],
            "recommendations": [], "question": None, "next_action": {"label": "Open today's plan", "type": "open_dashboard"}, "claims": []}
    found = validate(resp, PacketView(items=items, alias_map={k: k for k in items}, decisions=[DECISION])).violations
    return [v for v in found if v.startswith("READINESS")]


NOT_YET = ["You're not fully recovered today.", "You are not recovered yet.", "You don't look fully recovered.", "You haven't fully recovered.",
           "You look under-recovered.", "You aren't quite recovered today."]
READY = ["You look recovered today.", "You're well recovered.", "You are fully recovered today.", "You seem to be recovered.", "You've recovered well."]


@pytest.mark.parametrize("text, level", [(t, x) for t in NOT_YET for x in ("yellow", "red")] + [(t, "green") for t in READY] + [
    ("Go harder once you're fully recovered.", "yellow"), ("Rest until you are recovered.", "yellow"), ("When you're recovered, add weight.", "yellow"),
    ("You're not fully recovered from your injury.", "green"), ("Tell me if you feel recovered tomorrow.", "yellow"), ("Your knee has recovered.", "yellow")])
def test_plain_readiness_words_that_agree(text, level):
    assert readiness(text, level) == []


@pytest.mark.parametrize("text, level", [(t, "green") for t in NOT_YET] + [(t, x) for t in READY for x in ("yellow", "red")]
                         + [(t, None) for t in NOT_YET + READY])
def test_plain_readiness_words_that_do_not(text, level):
    assert readiness(text, level) != []
