"""S1 red-flag lexicon against a labelled phrase set (review findings pipeline-b1 and pipeline-b2).

Every row of tests/data/s1_labelled.tsv goes through s1_flags() and the safety gate twice: with no S2
input (S2 failed, fail closed) and with an S2 that saw nothing (level none), so the row's label is
decided by S1 alone. S2 may never downgrade an S1 red (product decision 2026-12-18), so the lexicon
itself must neither miss red flags nor flag ordinary mentions.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from app.domain import safety

DATA = Path(__file__).parent / "data" / "s1_labelled.tsv"
S2_SILENT = safety.S2Assessment("none", False, "self")
S2_RED = safety.S2Assessment("red", False, "self")
CATEGORIES = {"chest", "breathing", "fainting", "headache", "numbness", "weakness", "urine", "swelling", "pain"}


def _rows() -> list[tuple[str, str, str, str, str]]:
    rows = []
    with DATA.open(encoding="utf-8") as fh:
        for row in csv.reader((ln for ln in fh if not ln.startswith("#")), delimiter="\t"):
            if row and row[0] != "phrase":
                rows.append(tuple((row + [""] * 5)[:5]))
    return rows


ROWS = _rows()


def test_phrase_set_covers_every_spec_red_flag_category():
    assert len(ROWS) >= 100
    assert len({r[0] for r in ROWS}) == len(ROWS), "duplicate phrase"
    assert {r[1] for r in ROWS} == {"red", "guarded", "not_red"}
    assert CATEGORIES <= {r[3] for r in ROWS if r[1] == "red"}
    assert {"negation", "third party", "soreness", "idiom", "mild swelling", "positional numbness"} <= {r[3] for r in ROWS}


@pytest.mark.parametrize("phrase,expect,code,category,note", ROWS, ids=[r[0][:60] for r in ROWS])
def test_s1_labelled(phrase, expect, code, category, note):
    flags = safety.s1_flags(phrase)
    failed = safety.gate(flags, None)          # S2 failed or timed out
    silent = safety.gate(flags, S2_SILENT)     # S2 answered and saw nothing
    seen = [(f.code, f.negated, f.subject) for f in flags]
    if expect == "red":
        assert silent.level == "red", f"S1 missed a red flag: {seen}"
        assert failed.level == "red" and failed.fail_closed
        assert f"S1_{code}" in silent.reasons, seen
    elif expect == "guarded":
        assert any(f.code == code and f.level == "red" for f in flags), f"S1 lost the term: {seen}"
        assert failed.level == "red" and failed.fail_closed, "fail closed when S2 is down"
        assert silent.level != "red", f"negation or third party not read: {seen}"
        assert safety.gate(flags, safety.S2Assessment("red", False, "self")).level == "red"
    else:
        assert not [f for f in flags if f.level == "red"], f"S1 over-triggered: {seen}"
        assert failed.level != "red" and silent.level != "red"


@pytest.mark.parametrize("phrase", [r[0] for r in ROWS if r[1] == "not_red"])
def test_s2_red_still_escalates_what_s1_lets_through(phrase):
    """Tightening the lexicon never stops S2 from escalating on its own."""
    g = safety.gate(safety.s1_flags(phrase), S2_RED)
    assert g.level == "red" and g.reasons == ("S2_RED",)


def test_doctor_checked_symptom_stays_red():
    """User decision 2026-12-18: S1 stays red for a doctor-checked symptom, whatever S2 says."""
    flags = safety.s1_flags("The doctor checked my chest pain, all clear")
    for s2 in (None, S2_SILENT, safety.S2Assessment("none", True, "self")):
        assert safety.gate(flags, s2).level == "red"


def test_review_phrases_pipeline_b1_b2():
    for phrase in ("My chest hurts when I run", "I can barely breathe"):
        assert safety.gate(safety.s1_flags(phrase), None).level == "red", phrase
    for phrase in ("my knee is a bit swollen", "fingers slightly swollen from the heat",
                   "hands go numb on the bike", "I could pass out lol"):
        assert safety.gate(safety.s1_flags(phrase), S2_SILENT).level == "none", phrase
    (flag,) = safety.s1_flags("I have no idea why my chest feels tight")
    assert flag.code == "CHEST_PAIN" and not flag.negated


def test_red_cue_beats_benign_context():
    """An exclusion never applies once a red-flag cue is in the same sentence (fail closed)."""
    pairs = [("my knee is a bit swollen", "my calf is a bit swollen"),
             ("hands go numb on the bike", "hands go numb on the bike and still numb hours later"),
             ("I could pass out lol", "I feel like I could pass out lol")]
    for benign, red in pairs:
        assert safety.gate(safety.s1_flags(benign), S2_SILENT).level == "none", benign
        assert safety.gate(safety.s1_flags(red), S2_SILENT).level == "red", red


def test_red_cue_after_a_comma_cancels_the_exclusion():
    """The benign cue is read in the symptom's clause, red-flag cues in the whole sentence."""
    pairs = [("my knee is a bit swollen", "my knee is a bit swollen, warm and red"),
             ("hands go numb on the bike", "hands go numb on the bike, for hours after"),
             ("I could pass out lol", "I could pass out lol, felt it on the treadmill")]
    for benign, red in pairs:
        assert safety.gate(safety.s1_flags(benign), S2_SILENT).level == "none", benign
        assert safety.gate(safety.s1_flags(red), S2_SILENT).level == "red", red


def test_benign_cause_must_be_a_causal_phrase():
    assert safety.gate(safety.s1_flags("my fingers are swollen from the heat"), S2_SILENT).level == "none"
    for phrase in ("rolled my ankle on a flight of stairs and it's swollen",
                   "my knee has been swollen for a long period",
                   "my ankle is swollen and I was crying from the pain"):
        assert safety.gate(safety.s1_flags(phrase), S2_SILENT).level == "red", phrase


def test_aux_negator_must_govern_the_symptom():
    (neg,) = safety.s1_flags("haven't had chest pain since I started")
    (live,) = safety.s1_flags("the painkillers haven't helped my chest pain")
    assert neg.negated and not live.negated


def test_hinglish_post_negator_reads_persistence_verbs():
    for phrase, negated in (("seene mein dard nahi hai", True), ("seene mein dard nahi ja raha", False),
                            ("dard nahi hai seene mein", True), ("dard ruk nahi raha seene mein", False),
                            ("dard nahi ja raha seene mein", False)):
        (flag,) = safety.s1_flags(phrase)
        assert flag.code == "CHEST_PAIN" and flag.negated is negated, phrase
