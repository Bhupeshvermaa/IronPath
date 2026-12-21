"""S8 reads "2 out of 5" as an energy, stress or sleep quality score (decided 21 Dec): the user's own score passes, any other
is rejected, cited or not. Seen in the free Gemini run: a correct "2 out of 5" was rejected, while an uncited "5 out of 5"
passed. A row here for every change."""
from __future__ import annotations

import pytest

from app.domain.validate import PacketView, scores_of_five, validate

ITEMS = {"f_1": {"type": "recovery_log", "kind": "FACT", "value": {"sleep_hours": 4, "energy": 2}},
         "f_2": {"type": "recovery_log", "kind": "FACT", "value": {"sleep_quality": 3, "stress": 5}},
         "f_3": {"type": "symptom", "kind": "FACT", "value": {"region": "knee", "kind": "pain", "intensity": 5}}}


def check(text, *claims):
    resp = {"message_markdown": text, "decisions": [], "recommendations": [], "question": None, "next_action": None,
            "claims": [{"text": t, "ref": r} for t, r in claims]}
    return [v for v in validate(resp, PacketView(items=ITEMS, alias_map={}, decisions=[])).violations if v.startswith(("MISMATCH", "UNGROUNDED"))]


@pytest.mark.parametrize("text, claims", [
    ("Your energy was 2 out of 5.", [("2 out of 5", "f_1")]), ("Your energy was 2/5.", [("2/5", "f_1")]),
    ("Your energy was 2 of 5.", [("energy was 2 of 5", "f_1")]), ("Your energy was 2 out of 5.", [("2", "f_1")]),
    ("You slept 4 hours and your energy was 2 out of 5.", [("4 hours", "f_1"), ("2 out of 5", "f_1")]),
    ("You slept 4 hours and your energy was 2 out of 5.", [("slept 4 hours and your energy was 2 out of 5", "f_1")]),
    ("Energy 2/5 and stress 5/5.", [("2/5", "f_1"), ("5/5", "f_2")]),
    ("You gave 2/5 for energy and 5/5 for stress.", [("2/5", "f_1"), ("5/5", "f_2")]),
    ("With 2/5 for energy, stress was 5/5.", [("2/5", "f_1"), ("5/5", "f_2")]),
    ("Your sleep was 3 out of 5.", [("3 out of 5", "f_2")]), ("You slept badly, 3 out of 5.", [("3 out of 5", "f_2")]),
    ("You rated it 2 out of 5.", [("2 out of 5", "f_1")]), ("After 4 hours of sleep you felt 2 out of 5.", [("4 hours", "f_1"), ("2 out of 5", "f_1")]),
    ("Your knee pain is 5 out of 10.", [("5 out of 10", "f_3")]),                                  # pain keeps its own scale
])
def test_what_the_user_gave_passes(text, claims):
    assert check(text, *claims) == []


@pytest.mark.parametrize("text, claims", [
    ("Your energy was 2 out of 5.", []), ("Your energy was 5 out of 5.", []), ("Your energy was 2 of 5.", []),              # no source noted
    ("Your energy was 3 out of 5.", [("3 out of 5", "f_1")]), ("Your energy was 7 out of 5.", [("7 out of 5", "f_1")]),
    ("Your energy was 4 out of 5.", [("4 out of 5", "f_1")]), ("Your energy was 4 out of 5.", [("4", "f_1")]),              # the sleep hours
    ("Your stress was 2 out of 5.", [("2 out of 5", "f_1")]), ("Your stress was 2 out of 5.", [("2", "f_1")]),              # the energy
    ("You gave 5/5 for energy and 2/5 for stress.", [("5/5", "f_2"), ("2/5", "f_1")]),                                      # swapped
    ("Your energy was 2 out of 10.", [("2 out of 10", "f_1")]), ("Your energy was 2 out of 5.", [("2 out of 5", "f_3")]),
    ("Your knee pain is 5 out of 5.", [("5 out of 5", "f_3")]), ("Your knee pain is 2 out of 5.", [("2 out of 5", "f_1")]),
    ("You rated it 4 out of 5.", [("4 out of 5", "f_1")]),
])
def test_any_other_score_is_rejected(text, claims):
    assert check(text, *claims) != []


def test_a_score_that_was_never_given_is_rejected():
    resp = {"message_markdown": "Your stress was 2 out of 5.", "decisions": [], "recommendations": [], "question": None,
            "next_action": None, "claims": [{"text": "2 out of 5", "ref": "f_1"}]}
    assert validate(resp, PacketView(items={"f_1": ITEMS["f_1"]}, alias_map={}, decisions=[])).violations != []


@pytest.mark.parametrize("text", ["Do 3 of 5 sets.", "You did 3 out of 5 sessions.", "Train 3 of 5 days.", "You did 3 of 5 planned workouts.",
                                  "It took 2 of 50 tries.", "On 2/5/2026.", "Add 2 of 5 kg.", "From 1 to 5?", "2 out of 5.5"])
def test_what_is_not_a_score(text):
    assert scores_of_five(text) == []
