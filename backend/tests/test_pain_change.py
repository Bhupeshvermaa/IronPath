"""A change in a pain score ("from 4/10 to 6/10") is read as one statement (decided 21 Dec; validate.pain_changes): the user must
have reported both scores for that body part, in that order. Noting one of the two reports is enough. A row for every change."""
from __future__ import annotations

import json

import pytest

from app.domain.validate import PacketView, validate
from app.llm.provider import ScriptedProvider
from app.pipeline.compose import repair_hints
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact, grounded_composer


def told(*reports):
    """Reports oldest first, as the packet lists them: newest first. f_1 is the newest."""
    return {f"f_{i}": {"kind": "FACT", "type": "symptom", "value": {"region": region, "kind": kind[0] if kind else "pain", "intensity": n}}
            for i, (region, n, *kind) in enumerate(reversed(reports), 1)}


KNEE = told(("shoulder", 3), ("knee", 4), ("knee", 6))          # f_3 shoulder 3, f_2 knee 4, f_1 knee 6


def check(text, claims=(("6/10", "f_1"),), items=KNEE):
    resp = {"message_markdown": text, "decisions": [], "recommendations": [], "question": None,
            "claims": [{"text": t, "ref": r} for t, r in claims], "next_action": {"label": "Rest", "type": "open_dashboard"}}
    return validate(resp, PacketView(items=items, alias_map={k: k for k in items}, decisions=[], pain_active=True)).violations


A = "Your knee pain went from 4/10 to 6/10."


@pytest.mark.parametrize("claims", [
    [("4/10", "f_2"), ("6/10", "f_1")], [("from 4/10 to 6/10", "f_1")], [("4/10 to 6/10", "f_2")], [("6/10", "f_1")], [("4/10", "f_2")],
    [("4/10", "f_1"), ("6/10", "f_1")], [("knee pain went from 4/10 to 6/10", "f_1")]])
def test_one_of_the_two_reports_is_enough(claims):
    assert check(A, claims) == []


@pytest.mark.parametrize("text", [
    "Your knee pain has increased from 4/10 to an estimated 6/10.", "It went from 4/10 to 6/10.", "Your knee went from 4 to 6 out of 10.",
    "Your knee pain is 6/10 now, up from 4/10.", "Your knee pain rose to 6/10 from 4/10.", "Your knee pain went from **4/10** to **6/10**.",
    "Your knee pain went from 4/10 yesterday to 6/10 today.", "Your knee pain went from 4/10 on 18 December to 6/10.", "Knee: 4/10 → 6/10.",
    "Your knee pain is 6 out of 10 today, which is worse than your previous report of 4 out of 10.", "Your knee pain is 6/10, up from 4.",
    "Your knee pain was 4/10 and is now 6/10.", "Your knee was 4/10 last time, 6/10 today.",
])
def test_the_ways_a_true_change_is_written(text):
    assert check(text, [("6 out of 10" if "6 out of 10" in text else "6/10", "f_1")]) == []


@pytest.mark.parametrize("text", [
    "Your knee pain went from 6/10 to 4/10.", "Your knee pain eased to 4/10 from 6/10.", "Your knee pain is 4/10, down from 6/10.",
    "Your shoulder pain went from 4/10 to 6/10.", "Your knee pain went from 3/10 to 6/10.", "Your knee pain went from 2 to 6 out of 10.",
    "Your knee pain was 6/10 and is now 4/10.", "Your knee was 6/10 last time, 4/10 today.", "It was at 6/10 but now it's 4/10.",
    "Your knee pain is 6/10, up from 2.", "Your knee pain went from 4/10 to 7/10.", "It went from 3/10 to 6/10.",
    "Your knee pain is 4/10 today, which is better than your last report of 6/10.", "Your knee pain went from 6/10 last week to 4/10 today.",
])
def test_a_change_the_user_never_reported_is_rejected_whatever_is_cited(text):
    v = check(text, [("4/10", "f_2"), ("6/10", "f_1"), ("6 out of 10", "f_1"), ("3/10", "f_3")])
    assert any("is not a change the user reported" in x for x in v), v


def test_a_true_change_still_needs_a_source():
    assert any(v.startswith("UNGROUNDED") for v in check(A, []))
    assert check(A, [("6/10", "f_3")]) != []


@pytest.mark.parametrize("text", [f"{A} Your shoulder is 4/10.", f"{A} Your knee is 4/10 now."])
def test_a_true_change_excuses_no_other_score(text):
    assert check(text) != []                                   # the 4/10 outside the change has no source of its own
    assert check(text, [("4/10", "f_1"), ("6/10", "f_1")]) != []


SIDES = told(("left knee", 4), ("right knee", 6))


@pytest.mark.parametrize("items, text, ok", [
    (SIDES, "Your knee pain went from 4/10 to 6/10.", False), (SIDES, "It went from 4/10 to 6/10.", False),
    (told(("left knee", 4), ("left knee", 6)), "Your left knee went from 4/10 to 6/10.", True),
    (told(("left knee", 4), ("left knee", 6)), "Your right knee went from 4/10 to 6/10.", False),
    (told(("left knee", 4), ("left knee", 6)), "Your knee went from 4/10 to 6/10.", True),
    (told(("knee", 4), ("left knee", 6)), "Your left knee went from 4/10 to 6/10.", True),
    (told(("lower back", 4), ("lower back", 6)), "Your back pain went from 4/10 to 6/10.", True),
    (told(("lower back", 4), ("lower back", 6)), "Your lower back went from 4/10 to 6/10.", True),
    (told(("knee", 4, "doms"), ("knee", 6)), "Your knee pain went from 4/10 to 6/10.", False),
    (told(("knee", 4), ("knee", None), ("knee", 6)), "Your knee pain went from 4/10 to 6/10.", True),
    (told(("knee", 6), ("knee", 4), ("knee", 6)), "Your knee pain went from 6/10 to 4/10.", False),     # it is 6 again
    (told(("knee", 4), ("knee", 6), ("knee", 3)), "Your knee pain went from 4/10 to 6/10 and is still there.", True),
    (SIDES, "Your left knee is fine, but the pain went from 4/10 to 6/10 in your right knee.", False),
    (told(("knee", 6), ("knee", 4)), "Your knee pain went from 4/10 to 6/10.", False),                    # it fell
    (told(("right knee", 4), ("right knee", 6)), "Your left knee is fine, but the pain went from 4/10 to 6/10 in your right knee.", True),
    (told((None, 4), (None, 6)), "The pain went from 4/10 to 6/10.", True),
])
def test_body_parts_sides_and_later_reports(items, text, ok):
    refs = [k for k, i in items.items() if i["value"]["intensity"] == 6][:1]
    assert (check(text, [("6/10", refs[0])], items) == []) is ok
    if not ok:
        by = {i["value"]["intensity"]: k for k, i in items.items()}
        assert check(text, [("4/10", by[4]), ("6/10", by[6])], items) != []


@pytest.mark.parametrize("text, claims", [
    ("Your knee is 6/10 and your shoulder is 3/10.", [("6/10", "f_1"), ("3/10", "f_3")]),
    ("Your knee is 6/10, compared with 3/10 in your shoulder.", [("6/10", "f_1"), ("3/10", "f_3")]),
    ("Your knee is 6/10, worse than your shoulder at 3/10.", [("6/10", "f_1"), ("3/10", "f_3")]),
    ("Your knee pain went from 4/10 to 6/10, and your shoulder is 3/10.", [("6/10", "f_1"), ("3/10", "f_3")]),
    ("Your knee was 6/10 and your shoulder was 3/10.", [("6/10", "f_1"), ("3/10", "f_3")]),
    ("Your knee is 6/10.", [("6/10", "f_1")]), ("Go from easy to hard over the week.", []),
])
def test_other_sentences_are_not_changes(text, claims):
    assert check(text, claims) == []


def test_reps_and_hours_are_judged_as_before():
    items = {"f_1": {"kind": "FACT", "type": "recovery_log", "value": {"sleep_hours": 7}},
             "d_1": {"kind": "DERIVED", "type": "reps", "value": {"low": 8, "high": 10}}}
    assert check("Go from 8 to 10 reps.", [("10 reps", "d_1")], items) == []
    assert not any("not a change" in v for v in check("You went from 5 hours to 7 hours of sleep.", [("7 hours", "f_1")], items))


def test_the_repair_is_told_what_to_do():
    [hint] = repair_hints(["MISMATCH: 'from 6/10 to 4/10' is not a change the user reported for the knee"], [])
    assert "earlier score first" in hint and repair_hints(["MISMATCH: '6/10' vs f_1"], []) == []


@needs_db
@pytest.mark.parametrize("line, drafts, fallback", [(A, 1, False), ("Your knee pain went from 6/10 to 4/10.", 2, True)])
async def test_in_a_chat(db, redis, settings, line, drafts, fallback):
    uid = await make_user(db, "Asia/Kolkata")

    def compose(messages, schema):
        out = grounded_composer(messages, schema)
        items = json.loads(messages[-1]["content"])["context_packet"]["items"]
        six = next(i["id"] for i in items if i["type"] == "symptom")          # the newest report comes first
        return {**out, "message_markdown": f"{line} Swap any exercise that hurts it. Please have a physiotherapist or doctor look at your knee.",
                "claims": [{"text": line[19:-1], "ref": six}]}
    for i, n in enumerate((4, 6)):
        text = f"knee is {n}/10"
        ex = extraction(["recovery_check"], [fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": n}, text)])
        p = ScriptedProvider(fast=[ex], reasoning=compose if i else grounded_composer)
        out = await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings), uid, text, f"k-{i}")
    assert sum(t.value == "reasoning" for t, _ in p.calls) == drafts and (line in out["message_markdown"]) is not fallback
