"""No internal label (f_1, e_1, ...) in anything the user reads (S8 check 20, decided 21 Dec)."""
from __future__ import annotations

import json

import pytest

from app.domain.validate import label_violations, without_labels
from app.llm.prompts import COACH_SYSTEM_PROMPT
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact, grounded_composer


@pytest.mark.parametrize("text, want", [                      # the first seven are real stored replies, 18 Dec
    ("You have reported chest pain [f_1], training and", "You have reported chest pain, training and"),
    ("Today's readiness check is green [e_1].", "Today's readiness check is green."),
    ("due to the active safety hold (r_1, f_1). Please", "due to the active safety hold. Please"),
    ("on file regarding chest pain [f_1, r_1]. Please", "on file regarding chest pain. Please"),
    ("chest pain on 18 Dec 2026 (f_1), please", "chest pain on 18 Dec 2026, please"),
    ("cardio remain paused [r_1]. Please", "cardio remain paused. Please"), ("chest pain (f_6), I", "chest pain, I"),
    ("pain [f_1][r_1].", "pain."), ("pain [f_1 and r_12].", "pain."), ("pain (`f_1`).", "pain."), ("pain **[f_1]**.", "pain."),
    ("pain [F_1; e_2].", "pain."), ("[f_1] Your knee", "Your knee"), ("a\n[f_1] b", "a\nb"), ("a [f_1]\n\nb", "a\n\nb"),
    ("**Knee** [f_1]: rest", "**Knee**: rest"),
    # ordinary brackets stay
    ("pain (5 out of 10)", "pain (5 out of 10)"), ("rest [today]", "rest [today]"), ("sets (3 x 10)", "sets (3 x 10)"),
    ("green based on e_1, and", "green based on e_1, and"), ("pain (see f_1)", "pain (see f_1)"), ("", ""),
])
def test_a_bracketed_label_is_taken_out(text, want):
    assert without_labels({"message_markdown": text}, None)["message_markdown"] == want


def test_every_visible_text_is_cleaned_and_hidden_ids_stay():
    draft = {"message_markdown": "m [f_1]", "question": "q [f_1]?", "decisions": [],
             "claims": [{"text": "5 kg [f_1]", "ref": "f_1"}],
             "recommendations": [{"type": "x", "rationale": "r (p_1)", "based_on": ["f_1"],
                                  "payload": {"plan_ref": "p_1", "note": "n [p_1]", "list": ["l (f_1)", 3], "in": {"t": "t [f_1]"}}}],
             "next_action": {"label": "Go [r_1]", "type": "t", "ref": "r_1"}}
    out = without_labels(draft, None)
    assert out["message_markdown"] == "m" and out["question"] == "q?" and out["claims"] == [{"text": "5 kg", "ref": "f_1"}]
    rec = out["recommendations"][0]
    assert rec["rationale"] == "r" and rec["based_on"] == ["f_1"]
    assert rec["payload"] == {"plan_ref": "p_1", "note": "n", "list": ["l", 3], "in": {"t": "t"}}
    assert out["next_action"] == {"label": "Go", "type": "t", "ref": "r_1"}
    asked = 'Could you say that again: "knee [f_1]"?'                  # the user's own words are not touched
    assert without_labels({"message_markdown": "m", "question": asked}, asked)["question"] == asked


@pytest.mark.parametrize("text, bad", [
    ("Your readiness today is estimated as green based on e_1, and your energy is logged as 5 based on f_3.", ["e_1", "f_3"]),
    ("pain (see f_1)", ["f_1"]), ("`d_12` says so", ["d_12"]), ("Based on F_1", ["F_1"]), ("green, based on _e_1_", ["e_1"]),
    ("pain is 5 out of 10", []), ("vitamin B12, 3x10", []), ("a plan_1", []), ("", []),
])
def test_a_label_inside_a_sentence_is_rejected(text, bad):
    assert label_violations([text]) == [f"LABEL_IN_TEXT: '{x}'" for x in bad]


def test_the_prompt_forbids_them():
    assert "Never write an id in text the user reads" in " ".join(COACH_SYSTEM_PROMPT.split())


INLINE, BRACKET = " It is based on f_1.", " It is on file [f_1]."


def composer(where, *added):
    """grounded_composer with a label added to each draft in turn (None: the draft is clean)."""
    left = list(added)

    def compose(messages, schema):
        out = grounded_composer(messages, schema)
        extra = left.pop(0)
        if extra and where == "message_markdown":
            out["message_markdown"] += extra
        elif extra and where == "question":
            out["question"] = "How is it?" + extra
        elif extra:
            out["next_action"]["label"] += extra
        return out
    return compose


@needs_db
@pytest.mark.parametrize("where", ["message_markdown", "question", "label"])
@pytest.mark.parametrize("drafts, calls, template", [
    ((BRACKET,), 1, False), ((INLINE, None), 2, False), ((INLINE, INLINE), 2, True),
])
async def test_the_user_never_sees_a_label(db, redis, settings, where, drafts, calls, template):
    uid = await make_user(db, "Asia/Kolkata")
    p = ScriptedProvider(fast=[extraction(["recovery_check"], [fact("recovery_logs", {"sleep_hours": 8}, "slept 8 hours")])],
                         reasoning=composer(where, *drafts))
    out = await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                              uid, "slept 8 hours, train?", "k-1")
    seen = json.dumps([out["message_markdown"], out["question"], out["next_action"]["label"]])
    assert "f_1" not in seen and "[" not in seen[1:-1]
    assert len(p.calls) == 1 + calls and (out["message_markdown"] == "Got it. Your plan stays as it is for now.") is template
    if len(drafts) == 2:
        body = json.loads(p.calls[2][1][-1]["content"])
        assert body["previous_reply_failed_validation"] == ["LABEL_IN_TEXT: 'f_1'"] and "f_1" in str(body["how_to_fix"])
