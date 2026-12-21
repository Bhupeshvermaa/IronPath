"""S8 check 18: while a Confirm card waits, the reply may not say its change was made (decided 21 Dec)."""
from __future__ import annotations

import copy
from uuid import UUID

import pytest

from app.domain.validate import validate
from app.llm.provider import ScriptedProvider
from app.pipeline.compose import fallback_reply, repair_hints
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer
from .test_validate_decisions import _one, _pv, _resp

KEEP = [_one("training", "maintain")]
RESOLVE, GOAL, DIET, GEAR = "resolve_constraint", "change_goal", "remove_diet_rule", "change_equipment"
LIFT, CLEAR, EXIT = "lift_hold", "confirm_clearance", "end_supportive_mode"
LIVE = ("I have updated your records to reflect that your knee pain is resolved. As your readiness check is green, "
        "you can continue with your training and cardio as planned.")               # sent on 21 Dec, before Confirm


def claims(msg, *kinds, **kw):
    res = validate(_resp(KEEP, msg, **kw), _pv(KEEP, pending_cards=set(kinds)))
    return [v for v in res.violations if v.startswith("CARD_NOT_CONFIRMED")]


@pytest.mark.parametrize("kind, msg", [
    (RESOLVE, LIVE),
    (RESOLVE, "I've marked your knee pain as resolved."),
    (RESOLVE, "Great, I’ve now marked it as **resolved**."),
    (RESOLVE, "Your knee pain is now resolved."),
    (RESOLVE, "Your knee pain has been marked as resolved."),
    (RESOLVE, "After you said the pain was gone, I marked it as resolved."),
    (RESOLVE, "I've resolved your knee pain."),
    (RESOLVE, "I've logged your weight and updated your profile."),
    (RESOLVE, "Your records have now been updated."),
    (RESOLVE, "Your knee pain is resolved, but nothing else changes until you confirm the card."),
    (GOAL, "Your goal is now strength."),
    (GOAL, "I've changed your goal to strength."),
    (GOAL, "Your main goal has been updated to fat loss."),
    (DIET, "I've removed your vegetarian rule on Tuesdays."),
    (DIET, "That diet rule has been removed."),
    (GEAR, "I've updated your equipment."),
    (GEAR, "Your plan has been rebuilt around dumbbells."),
    (GEAR, "I've changed your location to the gym."),
    (GEAR, "I've updated where you train to home."),
    (GEAR, "I've switched you to the gym."),
    (GEAR, "I've updated your training location to home."),
    (GEAR, "Your training location is now the gym."),
    (GEAR, "Your training location has been updated."),
    (LIFT, "The safety hold has been lifted."),
    (LIFT, "I've removed the pause on your training."),
    (CLEAR, "I've recorded your doctor's clearance."),
    (CLEAR, "Your clearance is confirmed."),
    (EXIT, "Your calorie targets are back on."),
    (EXIT, "I've switched your calorie targets back on."),
])
def test_a_waiting_card_is_never_reported_as_done(kind, msg):
    assert claims(msg, kind), msg
    assert claims(msg) == []                       # no card waiting: nothing for this check to say


@pytest.mark.parametrize("kind, msg", [
    (RESOLVE, "Confirm the card below to mark your knee pain as resolved."),
    (RESOLVE, "Glad your knee feels better."),
    (RESOLVE, "I've logged your weight at the usual time."),
    (RESOLVE, "Your weight has been saved."),
    (RESOLVE, "Your knee pain will be marked as resolved once you confirm the card."),
    (RESOLVE, "Your knee pain is marked as resolved once you confirm the card."),
    (RESOLVE, "If your knee pain is resolved, confirm the card below."),
    (RESOLVE, "Please confirm that your knee pain is resolved."),
    (RESOLVE, "Good to hear that your knee pain is resolved. Confirm the card below to update your records."),
    (RESOLVE, "Since you mentioned your knee pain is resolved, please confirm the card below."),
    (RESOLVE, "Is your knee pain resolved?"),
    (RESOLVE, "Have I understood correctly that your knee pain is resolved?"),
    (RESOLVE, "Your knee pain is not marked as resolved yet."),
    (RESOLVE, "I haven't updated your records yet."),
    (RESOLVE, "I am an AI, not a doctor or physiotherapist. Since you mentioned the knee pain is gone, please confirm "
              "the resolution card below so we can update your plan moving forward."),      # a good live reply, 21 Dec
    (GOAL, "Once you confirm, your goal will change to strength."),
    (GOAL, "Your goal stays fat loss until you confirm the card."),
    (DIET, "Confirm the card to remove that diet rule."),
    (GEAR, "Confirm the card and I'll rebuild your plan around dumbbells."),
    (GEAR, "I've adjusted today's session."),
    (GEAR, "Confirm the card below to change where you train to the gym."),
    (GEAR, "Your training location stays home until you confirm the card."),
    (GEAR, "Great that you train at the gym now. Confirm the card to save it."),
    (LIFT, "Training and cardio stay paused until you confirm the card below."),
    (CLEAR, "Confirm it only if a doctor has cleared you to exercise."),
    (EXIT, "Your calorie targets are off for now. Confirm the card when you feel ready."),
])
def test_asking_for_the_confirm_is_fine(kind, msg):
    assert claims(msg, kind) == []


def test_a_claim_is_judged_by_the_card_that_waits():
    assert claims("Your goal is now strength.", RESOLVE) == []
    assert claims("Your goal is now strength.", RESOLVE, GOAL)


@pytest.mark.parametrize("where", [
    {"next_action": {"label": "Your knee pain is now resolved", "type": "confirm"}},
    {"question": "Your knee pain is now resolved. What's next?"},
])
def test_every_visible_text_is_read(where):
    assert claims("Confirm the card below.", RESOLVE, **where)


def test_the_repair_is_told_what_to_say():
    [hint] = repair_hints(claims(LIVE, RESOLVE)[:1], [d.as_dict() for d in KEEP])
    assert "confirm" in hint and "Nothing" in hint


@pytest.mark.parametrize("kw, kinds", [
    ({"other_cards": 1}, [RESOLVE]), ({"other_cards": 2}, [RESOLVE, GOAL]),
    ({"other_cards": 1, "clearance_offered": True}, [CLEAR, DIET]),
    ({"other_cards": 1, "safety_hold": True, "lift_offered": True}, [LIFT, RESOLVE]),
    ({"other_cards": 1, "supportive": True, "exit_status": "card_offered"}, [EXIT, GEAR]),
])
def test_the_template_points_at_the_card(kw, kinds):
    out = fallback_reply([], None, **{"safety_hold": False, **kw})
    assert "until you confirm" in out["message_markdown"] and "stays as it is" not in out["message_markdown"]
    assert out["next_action"] == {"label": "Review the card", "type": "confirm"}
    assert claims(out["message_markdown"], *kinds) == []


@needs_db
@pytest.mark.parametrize("drafts, fallback", [([LIVE, LIVE], True), ([LIVE, "Confirm the card below to mark it as resolved."], False)])
async def test_an_early_claim_never_reaches_the_user(db, redis, settings, drafts, fallback):
    uid = await make_user(db, "Asia/Kolkata")
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, status, "
                        "capture_method) VALUES ($1,'pain','knee','\\x00','active','form')", uid)
    left = list(drafts)

    def composer(*a, **k):
        return {**copy.deepcopy(grounded_composer(*a, **k)), "message_markdown": left.pop(0)}

    f = fact("health_constraints", {"constraint_type": "pain", "body_region": "knee", "status": "resolved"},
             "knee pain is gone", change="relax_or_reset")
    provider = ScriptedProvider(fast=[extraction(["constraint_change"], [f])], reasoning=composer)
    out = await run_chat_turn(Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis), settings=settings), uid,
                              "My knee pain is gone", "key-early-claim")
    assert left == [] and [c["kind"] for c in out["confirmations"]] == [RESOLVE]
    assert "I have updated" not in out["message_markdown"] and "onfirm the card below" in out["message_markdown"]
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchrow("SELECT fallback_used, validator_result FROM coaching_events WHERE id = $1", UUID(out["event_id"]))
    assert ev["fallback_used"] is fallback
    assert ev["validator_result"]["attempt_violations"][0][0].startswith("CARD_NOT_CONFIRMED")
