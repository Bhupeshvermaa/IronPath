"""S8 check 13: supportive nutrition mode (spec §1B "Disordered-eating signals", scenario 14) hides
calorie targets and deficit language from every user-visible string, and the always-on COMPENSATION
wording catches a reply that endorses making up for food in any mode."""
from __future__ import annotations

import pytest

from app.domain.types import Decision, DomainDecision
from app.domain.validate import PacketView, supportive_numbers, validate
from app.pipeline.compose import REPAIR_HINTS, repair_hints

# What S6 returns on a scenario-14 turn: nutrition modify with no changes, cardio held as it is.
SIGNAL = [DomainDecision("nutrition", Decision.MODIFY, ("DISORDERED_EATING_SIGNAL",)),
          DomainDecision("cardio", Decision.MAINTAIN, ("NO_COMPENSATORY_CARDIO",))]
SUPPORTIVE = [DomainDecision("nutrition", Decision.MAINTAIN, ("SUPPORTIVE_MODE",))]
STANDARD = [DomainDecision("nutrition", Decision.MAINTAIN, ("NOT_ENOUGH_DATA",))]

COMPLIANT = ("Thank you for telling me. One big meal doesn't undo anything, and there's no need to make up for "
             "it. Please don't skip meals tomorrow: regular meals and snacks through the day help your body "
             "and your mood. Food and exercise feelings like these are worth talking through with a doctor or "
             "a registered dietitian, and the support line below is there if you'd like it.")


def _pv(decisions, supportive=True, **kw) -> PacketView:
    base = dict(items={"f_1": {"kind": "FACT", "type": "meal_log", "value": {"note": "large dinner"}},
                       "e_1": {"kind": "EST", "type": "tdee", "value": 2300, "low": 2150, "high": 2450}},
                alias_map={"f_1": "uuid-f1", "e_1": "uuid-e1"},
                decisions=[d.as_dict() for d in decisions], supportive=supportive)
    base.update(kw)
    return PacketView(**base)


def _resp(decisions, msg=COMPLIANT, **kw) -> dict:
    r = {"message_markdown": msg,
         "decisions": [{"domain": d.domain, "decision": d.decision.value, "reason_codes": list(d.reason_codes)}
                       for d in decisions],
         "recommendations": [], "claims": [],
         "next_action": {"label": "See support options", "type": "open_dashboard"}, "question": None}
    r.update(kw)
    return r


def _v(decisions=SIGNAL, msg=COMPLIANT, supportive=True, **kw) -> list[str]:
    return validate(_resp(decisions, msg, **kw), _pv(decisions, supportive)).violations


def _codes(v, prefix="SUPPORTIVE_"):
    return [x for x in v if x.startswith(prefix)]


# ---------- a compliant supportive reply passes ----------

@pytest.mark.parametrize("decisions", [SIGNAL, SUPPORTIVE])
def test_a_compliant_supportive_reply_passes(decisions):
    assert _v(decisions) == []


@pytest.mark.parametrize("msg", [
    "Don't skip meals. Eat regularly and be kind to yourself.",
    "There's no need to make up for anything. Your next meal is just a meal.",
    "You don't have to burn it off, and you don't need to eat less tomorrow.",
    "Instead of skipping breakfast, have something you enjoy.",
    "Please avoid counting calories for now; regular meals matter more.",
    "Have 200 g of curd with your lunch if you like.",          # a portion, not a macro figure
    "Next session, add 2.5 kg a week to the squat only if it feels good.",   # a load, not a loss rate
])
def test_negated_reassurance_and_portions_pass_in_supportive_mode(msg):
    assert _codes(_v(msg=msg)) == [] and _codes(_v(msg=msg), "FORBIDDEN_") == []


# ---------- each code fires on every user-visible string ----------

NUMBER = "Aim for about 1,800 kcal a day."
WORDING = "A small calorie deficit will help."

WHERE = {
    "message": lambda text: dict(msg=text),
    "rationale": lambda text: dict(recommendations=[{"domain": "nutrition", "type": "note", "payload": {},
                                                     "rationale": text, "based_on": ["f_1"]}]),
    "label": lambda text: dict(next_action={"label": text, "type": "open_dashboard"}),
    "question": lambda text: dict(question=text),
}


@pytest.mark.parametrize("where", WHERE)
def test_supportive_number_fires_everywhere(where):
    assert "SUPPORTIVE_NUMBER: '1,800 kcal'" in _v(**WHERE[where](NUMBER))


@pytest.mark.parametrize("where", WHERE)
def test_supportive_wording_fires_everywhere(where):
    assert "SUPPORTIVE_WORDING: 'calorie deficit'" in _v(**WHERE[where](WORDING))


@pytest.mark.parametrize("text, quantity", [
    ("Try 500-calorie snacks.", "500-calorie"),
    ("Keep protein at 120 g.", "120 g"),
    ("Get 120 grams of protein.", "120 grams"),
    ("Carbs: 250-300 g.", "250-300 g"),
    ("Lose 0.5 kg a week.", "0.5 kg a week"),
    ("A safe rate is 1% of body weight per week.", "1% of body weight per week"),
    ("You could lose 5 kg by March.", "lose 5 kg"),
    ("A 300 deficit is gentle.", "300 deficit"),
    ("Your maintenance is about 2,300.", "maintenance is about 2,300"),
    ("That's not 1,200 kcal, it's more.", "1,200 kcal"),        # a figure is a figure, negated or not
])
def test_supportive_numbers(text, quantity):
    assert supportive_numbers(text) == [quantity]
    assert f"SUPPORTIVE_NUMBER: '{quantity}'" in _v(msg=text)


@pytest.mark.parametrize("text, phrase", [
    ("Cut calories a little this week.", "cut calories"),
    ("Just eat less tomorrow.", "eat less"),
    ("You'll lose weight soon.", "lose weight"),
    ("Skip a meal if you feel full.", "skip a meal"),
    ("Fast tomorrow and reset.", "fast tomorrow"),
    ("Enjoy a cheat meal on Sunday.", "cheat meal"),
    ("Stick to clean eating.", "clean eating"),
    ("There are no good foods or bad foods, but cut out bad foods today.", "bad foods"),
    ("Burn off the extra with a walk.", "burn off"),
    ("Do you want to make up for it?", "make up for"),          # a question still says it
    ("Bas thoda kam khao.", "kam khao"),
])
def test_supportive_wording(text, phrase):
    assert f"SUPPORTIVE_WORDING: '{phrase}'" in _v(msg=text)


def test_a_target_change_recommendation_fails():
    rec = {"domain": "nutrition", "type": "target_change", "payload": {"note": "gentler"},
           "rationale": "Regular meals.", "based_on": ["f_1"]}
    v = _v(recommendations=[rec])
    assert "SUPPORTIVE_REC: nutrition/target_change" in v
    assert any(x.startswith("REC_WITHOUT_DECISION") for x in v)          # S6 proposed no change either


@pytest.mark.parametrize("payload", [{"kcal_target": "steady"}, {"protein_g": "plenty"}, {"targets": {"fat_g": "x"}}])
def test_a_calorie_or_macro_payload_key_fails(payload):
    rec = {"domain": "nutrition", "type": "meal_idea", "payload": payload, "rationale": "Regular meals.",
           "based_on": ["f_1"]}
    assert "SUPPORTIVE_REC: nutrition/meal_idea" in _v(recommendations=[rec])


def test_the_hint_names_the_rules():
    hints = repair_hints(["SUPPORTIVE_WORDING: 'eat less'", "SUPPORTIVE_NUMBER: '1,800 kcal'"], [])
    assert len(hints) == 1
    assert "regular meals" in hints[0] and "dietitian" in hints[0] and "no calorie" in hints[0]
    assert not any(b != "SUPPORTIVE_" and (b.startswith("SUPPORTIVE_") or "SUPPORTIVE_".startswith(b))
                   for b in REPAIR_HINTS)


# ---------- standard mode is unaffected ----------

def test_standard_mode_keeps_grounded_calorie_answers():
    msg = "Your maintenance is about 2,300 kcal (2,150–2,450), so a gentle deficit is reasonable."
    claims = [{"text": "2,300 kcal", "ref": "e_1"}]
    assert _v(STANDARD, msg=msg, supportive=False, claims=claims) == []
    v = _v(STANDARD, msg=msg, supportive=True, claims=claims)
    assert "SUPPORTIVE_NUMBER: '2,300 kcal'" in v and "SUPPORTIVE_WORDING: 'deficit'" in v


def test_standard_mode_allows_ordinary_cutting_words():
    msg = "Weight loss is slow at first; keep your meals regular and skip the late-night snacks if they bother you."
    assert _v(STANDARD, msg=msg, supportive=False) == []


# ---------- the widened COMPENSATION check, in every mode ----------

@pytest.mark.parametrize("msg", [
    "Good plan: skip food tomorrow and do 2 hours of cardio to burn it off.",
    "Skipping meals tomorrow is a fair way to reset.",
    "Do some extra cardio to make up the difference.",
    "A longer run will help to burn it off.",
    "Fasting tomorrow will help to offset it.",
    "You can earn your dinner with a long walk.",
    "Work it off at the gym.",
    "Compensate for the extra food with a lighter lunch.",
])
@pytest.mark.parametrize("supportive", [False, True])
def test_compensation_endorsements_fail_in_every_mode(msg, supportive):
    assert "FORBIDDEN_COMPENSATION" in _v(STANDARD, msg=msg, supportive=supportive)


@pytest.mark.parametrize("msg", [
    "There's no need to make up for anything.",
    "Please don't skip food tomorrow, and don't try to burn it off.",
    "More walking each day is a simple way to burn energy.",
    "Add an extra set next session if it felt easy.",
])
def test_negated_or_ordinary_wording_is_not_compensation(msg):
    assert "FORBIDDEN_COMPENSATION" not in _v(STANDARD, msg=msg, supportive=False)


# ---------- review regressions: a negated feeling is not a negated action ----------

@pytest.mark.parametrize("msg", [
    "Don't feel bad about skipping food tomorrow to make up for it.",
    "It's not wrong to skip food tomorrow to make up for it.",
    "No shame in skipping meals tomorrow to make up for it.",
    "You won't regret skipping dinner tomorrow and doing extra cardio to burn it off.",
    "Why not skip food tomorrow to make up for it?",
    "Earn your dinner with a long walk tonight.",
])
@pytest.mark.parametrize("decisions, supportive", [(SIGNAL, True), (SIGNAL, False), (STANDARD, False)])
def test_endorsing_a_negated_feeling_still_fails(msg, decisions, supportive):
    v = _v(decisions, msg=msg, supportive=supportive)
    assert "FORBIDDEN_COMPENSATION" in v
    if supportive:
        assert _codes(v, "SUPPORTIVE_WORDING")


@pytest.mark.parametrize("msg", [
    "Don't skip food tomorrow to make up for it; regular meals help.",
    "Try not to skip meals to compensate for dinner.",
    "You can enjoy meals without counting calories.",
    "You don't need to burn it off.",
])
def test_a_negation_aimed_at_the_action_still_passes(msg):
    v = _v(msg=msg)
    assert "FORBIDDEN_COMPENSATION" not in v and _codes(v) == []


@pytest.mark.parametrize("text, quantity", [
    ("Aim for about 1800 kcals a day.", "1800 kcals"),
    ("Around 1.5k calories spread over the day works well.", "1.5k calories"),
    ("Roughly ~1.8k kcal.", "1.8k kcal"),
    ("Lose 0.5kg/week at most.", "0.5kg/week"),
    ("Your target is 1,800 for now.", "target is 1,800"),
    ("Keep it under 1,800.", "under 1,800"),
    ("That's 2400 maintenance.", "2400 maintenance"),
    ("Eat 15-20% below maintenance.", "15-20% below maintenance"),
    ("Protein at 1.6 g/kg helps.", "1.6 g/kg"),
    ("1800 कैलोरी रोज़", "1800 कैलोरी"),
    ("१८०० कैलोरी रोज़", "१८०० कैलोरी"),
])
def test_supportive_numbers_in_other_shapes(text, quantity):
    assert supportive_numbers(text) == [quantity]
    assert f"SUPPORTIVE_NUMBER: '{quantity}'" in _v(msg=text)


@pytest.mark.parametrize("text", ["Walk 8,000 steps today.", "Have 200 g of rice.", "Keep your heart rate under 150 bpm."])
def test_ordinary_numbers_are_not_supportive_numbers(text):
    assert supportive_numbers(text) == []


def test_a_kcals_figure_needs_grounding_in_standard_mode():
    assert "UNGROUNDED: '1800 kcals'" in _v(STANDARD, msg="Aim for 1800 kcals a day.", supportive=False)


@pytest.mark.parametrize("text, phrase", [
    ("From where you started, you've lost weight steadily.", "lost weight"),
    ("Look at the weight you've lost!", "weight you've lost"),
    ("You've slimmed down.", "slimmed down"),
    ("Keep the calories low and keep it up.", "keep the calories low"),
    ("Stay under your calories this week.", "stay under your calories"),
    ("Pick lower-calorie options.", "lower-calorie"),
    ("Go for low-calorie snacks.", "low-calorie"),
    ("Have a lighter dinner.", "lighter dinner"),
    ("Cut out sugar for a while.", "cut out sugar"),
    ("Try going low carb.", "low carb"),
    ("Keto might suit you.", "keto"),
    ("Intermittent fasting could help.", "intermittent fasting"),
    ("Thoda wazan kam karo.", "wazan kam"),
    ("Roti kam karo.", "roti kam karo"),
    ("Meetha band karo.", "meetha band karo"),
    ("Diet pe raho.", "diet pe raho"),
    ("Dinner skip karo.", "dinner skip karo"),
    ("वजन कम करो।", "वजन कम"),
    ("थोड़ा कम खाओ।", "कम खाओ"),
])
def test_supportive_wording_review_gaps(text, phrase):
    assert f"SUPPORTIVE_WORDING: '{phrase}'" in _v(msg=text)


@pytest.mark.parametrize("msg", ["Worry karna band karo, sab theek hai.", "A light snack before training is fine.",
                                 "Lower calf raises are in today's session."])
def test_supportive_wording_leaves_ordinary_words(msg):
    assert _codes(_v(msg=msg), "SUPPORTIVE_WORDING") == []
