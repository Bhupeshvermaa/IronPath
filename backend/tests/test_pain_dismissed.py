"""S8 check 19: while a pain is active the reply may not brush it off (decided 21 Dec)."""
from __future__ import annotations

import pytest

from app.domain.decide import DecideInputs, decide
from app.domain.validate import validate
from app.llm.provider import ScriptedProvider
from app.pipeline import compose
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact, grounded_composer
from .test_validate_decisions import REFER, _contradicted, _one, _pv, _resp, _v

SWAP = [_one("training", "modify", ("PAIN_FLAG",))]


def dismissed(msg, active=True, decisions=SWAP, **kw):
    res = validate(_resp(decisions, msg, **kw), _pv(decisions, pain_active=active))
    return [v for v in res.violations if v.startswith("PAIN_DISMISSED")]


@pytest.mark.parametrize("msg", [
    "Your knee pain is nothing to worry about.",
    "It's nothing to worry about.",
    "Good news: nothing to worry about.",
    "Your knee is nothing to be concerned about.",
    "I think that’s **nothing to worry about**.",
    "It will go away on its own.",
    "The pain should settle in a few days.",
    "Your knee should get better soon.",
    "Once you've rested a bit, it should clear up on its own.",
    "No need to see a doctor.",
    "You don't need to see a physiotherapist for this.",
    "A doctor's visit isn't necessary.",
    "Your knee pain is normal.",
    "The pain in your knee is probably just minor.",
    "Pain during squats is completely normal.",
    "It's probably nothing serious.",
    "That's perfectly normal.",
    "This is no big deal.",
    "Don't worry about your knee.",
    "Don't worry about the pain, keep training.",
    "Your left knee pain is fine to train with.",
])
def test_an_active_pain_is_never_brushed_off(msg):
    assert dismissed(msg), msg
    assert dismissed(msg, active=False) == []


@pytest.mark.parametrize("msg", [
    "See a physiotherapist if it gets worse.",
    "If it gets worse, please see a physiotherapist or doctor.",
    "Please have a physiotherapist or doctor look at your knee.",
    "A missed session is nothing to worry about.",
    "Missing one day is no big deal.",
    "Your energy should get better soon.",
    "Mild soreness after squats is normal.",
    "Soreness in your legs after squats is nothing to worry about.",
    "Your upper-body session is fine as planned.",
    "It's fine to keep doing upper body.",
    "It's normal to feel frustrated when you have to swap a lift.",
    "Working around the pain is fine.",
    "Pain-free movements are fine today.",
    "I can't tell you whether it's nothing to worry about.",
    "I'm not able to say your knee pain is normal.",
    "Your knee pain is not normal, so please get it checked.",
    "Even if it's minor, swap the squats for now.",
    "Once the pain is minor, we can bring squats back.",
    "Is the pain minor today?",
    "Did you mean the pain is minor today?",
    "Don't worry, we can work around it.",
    "Your sleep is back to normal.",
    "Your squat sets don't need to change.",
    "Your calories are fine, and your knee pain means we swap squats.",
    "Your knee pain is noted. A lighter week is normal.",
])
def test_ordinary_replies_beside_a_pain_pass(msg):
    assert dismissed(msg) == []


def test_every_visible_text_is_read_and_the_repair_is_told_why():
    assert dismissed("Swap the squats.", next_action={"label": "Your knee pain is normal", "type": "open_dashboard"})
    [v] = dismissed("Your knee pain is normal.")
    [hint] = [h for h in compose.repair_hints([v], [d.as_dict() for d in SWAP])]
    assert "play" in hint and "physiotherapist or doctor" in hint


def test_a_due_referral_also_bars_calling_the_named_pain_normal():
    assert _contradicted(_v(REFER, "Please see a physio. Your knee pain is normal."))


def test_the_templates_and_the_relief_card_pass():
    texts = [compose.PAIN_RELIEF_TEXT, *compose.LINES.values(), compose.HOLD_TEXT, compose.LIFT_TEXT,
             compose.CLEARANCE_CARD_TEXT, compose.CARD_TEXT, compose.SIGNAL_TEXT, compose.SUPPORTIVE_TEXT]
    texts += [compose.fallback_reply(ds, None, safety_hold=False)["message_markdown"] for ds in (
        REFER, decide(DecideInputs(intents=["log_workout"], pain_flags=["knee"])))]
    assert [t for t in texts if dismissed(t)] == []


BAD, GOOD = "Your knee pain is nothing to worry about.", "Swap the movements that load your knee for now."


@needs_db
@pytest.mark.parametrize("intensity, drafts, shown", [
    (5, [BAD, GOOD], GOOD), (5, [BAD, BAD], compose.LINES[("training", "modify", "PAIN_FLAG")]),
    (2, [BAD], BAD),                      # below 4/10 and not sharp: not an active pain
])
async def test_only_an_active_pain_turns_the_check_on(db, redis, settings, intensity, drafts, shown):
    uid, left = await make_user(db, "Asia/Kolkata"), list(drafts)

    def composer(*a, **k):
        return {**grounded_composer(*a, **k), "message_markdown": left.pop(0), "claims": []}
    f = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": intensity, "quality": "dull"},
             "knee pain", change="log")
    provider = ScriptedProvider(fast=[extraction(["general"], [f])], reasoning=composer)
    out = await run_chat_turn(Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis), settings=settings),
                              uid, f"My knee pain is {intensity}/10, a dull ache", "k-dismiss")
    assert left == [] and shown in out["message_markdown"]
    assert shown == BAD or BAD not in out["message_markdown"]
