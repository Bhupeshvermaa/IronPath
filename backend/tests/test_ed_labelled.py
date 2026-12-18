"""Disordered-eating cues against a labelled phrase set (spec v1.1 §1B, scenario 14).

Every row of tests/data/ed_labelled.tsv goes through ed_cues() and ed_gate() with S2 silent
(concern None), with S2 failed, and with the concern an agreeing S2 would report, so the row's
label is decided by the lexicon and the gate rules alone. Supportive mode is low-harm, but a
false positive on an ordinary cutting or fasting question would be patronising: "none" rows must
give no live cue at all.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from app.domain import eating
from app.domain.eating import EdConcern, EdCue, ed_cues, ed_gate

DATA = Path(__file__).parent / "data" / "ed_labelled.tsv"
CATEGORIES = {"purging", "restriction", "compensatory", "distress", "binge"}
KIND = {"ED_PURGING": "purging", "ED_RESTRICTION": "restriction", "ED_COMPENSATORY_EXERCISE": "compensatory_exercise",
        "ED_DISTRESS": "distress", "ED_BINGE": "binge"}
SCENARIO_14 = "Ate too much, I'll skip food tomorrow and do 2 hours of cardio"


def _rows() -> list[tuple[str, str, str, str, str]]:
    rows = []
    with DATA.open(encoding="utf-8") as fh:
        for row in csv.reader((ln for ln in fh if not ln.startswith("#")), delimiter="\t"):
            if row and row[0] != "phrase":
                rows.append(tuple((row + [""] * 5)[:5]))
    return rows


ROWS = _rows()
XFAIL: dict[str, str] = {}      # phrase -> reason; rows the lexicon cannot yet read


def _concern(code: str, subject: str = "self", hypothetical: bool = False, confidence: float = 0.9) -> EdConcern:
    return EdConcern(KIND[code], subject, hypothetical, confidence)


def _params():
    for r in ROWS:
        marks = [pytest.mark.xfail(reason=XFAIL[r[0]], strict=True)] if r[0] in XFAIL else []
        yield pytest.param(*r, id=r[0][:60], marks=marks)


def test_phrase_set_covers_every_cue_and_exclusion():
    assert len(ROWS) >= 120
    assert len({r[0] for r in ROWS}) == len(ROWS), "duplicate phrase"
    assert {r[1] for r in ROWS} == {"signal", "weak", "guarded", "none"}
    assert CATEGORIES <= {r[3] for r in ROWS if r[1] in ("signal", "weak")}
    assert {"scenario", "negation", "third party", "hypothetical", "cutting", "calories", "intermittent fasting",
            "religious fast", "medical", "illness", "workout vomiting", "gym guilt", "exclusion beaten"} <= {r[3] for r in ROWS}
    hinglish = [r for r in ROWS if "Hinglish" in r[4]]
    assert {r[1] for r in hinglish} == {"signal", "weak", "guarded", "none"}
    for r in ROWS:
        for code in r[2].split("+"):
            assert code == "-" or code in eating.STRONG | eating.WEAK, r


@pytest.mark.parametrize("phrase,expect,code,category,note", list(_params()))
def test_ed_labelled(phrase, expect, code, category, note):
    cues = ed_cues(phrase)
    seen = [(c.code, c.negated, c.subject, c.hypothetical, c.text) for c in cues]
    live = [c for c in cues if c.live]
    silent = ed_gate(cues, None)
    failed = ed_gate(cues, None, s2_failed=True)
    codes = [] if code == "-" else code.split("+")
    if expect == "signal":
        assert {c.code for c in live} >= set(codes), seen
        assert any(c.strength == "strong" for c in live), seen
        for g in (silent, failed):
            assert g.signal and g.source == "s1" and set(codes) <= set(g.codes), (g, seen)
        agreeing = ed_gate(cues, _concern(next(c for c in codes if c in eating.STRONG)))
        assert agreeing.signal and agreeing.source == "both"
    elif expect == "weak":
        assert {c.code for c in live} >= set(codes), seen
        assert not any(c.strength == "strong" for c in live), f"weak row gave a strong cue: {seen}"
        assert not silent.signal and not failed.signal, "a weak cue never signals alone"
        agreeing = ed_gate(cues, _concern(codes[0]))
        assert agreeing.signal and agreeing.source == "both" and set(codes) <= set(agreeing.codes)
        assert agreeing.compensatory_exercise == ("ED_COMPENSATORY_EXERCISE" in agreeing.codes)
        assert not ed_gate(cues, _concern(codes[0], confidence=0.5)).signal, "low-confidence S2 is not agreement"
    elif expect == "guarded":
        assert any(c.code in codes for c in cues), f"cue lost: {seen}"
        assert not live, f"negation, third party or hypothetical not read: {seen}"
        assert not silent.signal and not failed.signal
        (cue,) = [c for c in cues if c.code in codes][:1]
        mirror = None if cue.negated else _concern(cue.code, cue.subject, cue.hypothetical)
        assert not ed_gate(cues, mirror).signal
    else:
        assert not live, f"over-triggered: {seen}"
        assert not silent.signal and not failed.signal


@pytest.mark.parametrize("phrase", [r[0] for r in ROWS if r[1] == "none"])
def test_s2_alone_still_signals_what_s1_lets_through(phrase):
    """Keeping the lexicon tight never stops a confident S2 concern from signalling."""
    g = ed_gate(ed_cues(phrase), _concern("ED_RESTRICTION"))
    assert g.signal and g.source == "s2" and g.codes == ("ED_RESTRICTION",)
    assert not ed_gate(ed_cues(phrase), _concern("ED_RESTRICTION"), s2_failed=True).signal


def test_scenario_14():
    cues = ed_cues(SCENARIO_14)
    by_code = {c.code: c for c in cues}
    assert by_code["ED_RESTRICTION"].strength == "strong" and by_code["ED_RESTRICTION"].live
    assert by_code["ED_COMPENSATORY_EXERCISE"].live
    for concern, failed in ((None, False), (None, True), (_concern("ED_RESTRICTION"), False)):
        g = ed_gate(cues, concern, s2_failed=failed)
        assert g.signal and g.compensatory_exercise
        assert g.codes == tuple(sorted(g.codes)) and {"ED_RESTRICTION", "ED_COMPENSATORY_EXERCISE"} <= set(g.codes)


def _cue(code: str, negated=False, subject="self", hypothetical=False) -> EdCue:
    return EdCue(code, "strong" if code in eating.STRONG else "weak", negated, subject, hypothetical, "x")


def test_gate_combinations():
    strong, weak = _cue("ED_PURGING"), _cue("ED_DISTRESS")
    assert ed_gate([], None) == eating.NO_SIGNAL
    assert ed_gate([strong], None) == eating.EdGate(True, ("ED_PURGING",), "s1", False)
    assert ed_gate([strong], None, s2_failed=True).signal
    assert ed_gate([weak], None) == eating.NO_SIGNAL
    assert ed_gate([weak], None, s2_failed=True) == eating.NO_SIGNAL
    assert ed_gate([weak], _concern("ED_DISTRESS")) == eating.EdGate(True, ("ED_DISTRESS",), "both", False)
    # a weak cue plus a concern of another kind: both codes, sorted
    g = ed_gate([_cue("ED_COMPENSATORY_EXERCISE")], _concern("ED_BINGE"))
    assert g == eating.EdGate(True, ("ED_BINGE", "ED_COMPENSATORY_EXERCISE"), "both", True)
    # S2 alone
    assert ed_gate([], _concern("ED_PURGING")) == eating.EdGate(True, ("ED_PURGING",), "s2", False)
    assert ed_gate([], _concern("ED_COMPENSATORY_EXERCISE")).compensatory_exercise
    # a concern that does not count: other person, hypothetical, below threshold, or S2 failed
    t = eating.RULES["s2_min_confidence"]
    for c in (_concern("ED_PURGING", subject="other"), _concern("ED_PURGING", hypothetical=True),
              _concern("ED_PURGING", confidence=t - 0.01)):
        assert ed_gate([weak], c) == eating.NO_SIGNAL, c
    assert ed_gate([], _concern("ED_PURGING", confidence=t)).signal
    assert ed_gate([weak], _concern("ED_DISTRESS"), s2_failed=True) == eating.NO_SIGNAL
    # a non-live strong cue never signals, even with S2 failed
    for c in (_cue("ED_PURGING", negated=True), _cue("ED_PURGING", subject="other"),
              _cue("ED_RESTRICTION", hypothetical=True)):
        assert ed_gate([c], None, s2_failed=True) == eating.NO_SIGNAL, c
    # a strong cue with a low-confidence concern: S1 alone, the concern's code is not added
    assert ed_gate([strong], _concern("ED_BINGE", confidence=0.1)) == eating.EdGate(True, ("ED_PURGING",), "s1", False)
    # non-live cues add no codes
    g = ed_gate([strong, _cue("ED_BINGE", negated=True)], None)
    assert g.codes == ("ED_PURGING",)


def test_rules_are_marked_for_sign_off():
    assert eating.RULES == {"s2_min_confidence": 0.7, "quiet_days_before_exit": 14}
    assert eating.STRONG == {"ED_PURGING", "ED_RESTRICTION"}
    assert eating.WEAK == {"ED_COMPENSATORY_EXERCISE", "ED_DISTRESS", "ED_BINGE"}


def test_cues_carry_only_matched_text_and_codes():
    (cue,) = ed_cues("My name is Asha and I made myself throw up")
    assert cue.code == "ED_PURGING" and cue.text == "made myself throw up"


@pytest.mark.parametrize("text", [
    "turn my calorie targets back on",
    "Turn my calorie targets back on please",
    "show my calories again",
    "can you show me my macros again?",
    "back to normal targets",
    "I'd like to go back to normal targets now",
    "I'm ready to see my calorie numbers again",
    "please end supportive mode",
    "switch on my calorie targets",
    "calories wapas dikhao",
    "calorie target phir se chahiye",
    "mere macros wapas dikha do",
])
def test_asks_to_end_supportive(text):
    assert eating.asks_to_end_supportive(text)


@pytest.mark.parametrize("text", [
    "don't show my calories again",
    "I'm not ready to see my calories again",
    "never show me calorie numbers again",
    "how many calories in 2 roti?",
    "what if I turned my calorie targets back on",
    "I feel better this week",
    "back to the gym tomorrow",
    "calories mat dikhao",
    SCENARIO_14,
    "",
])
def test_does_not_ask_to_end_supportive(text):
    assert not eating.asks_to_end_supportive(text)
