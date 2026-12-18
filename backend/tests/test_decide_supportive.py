"""S6 in supportive mode and on disordered-eating signal turns (spec v1.1 §1B, scenario 14)."""
import pytest

from app.domain.decide import RULES, DecideInputs, decide
from app.domain.types import Decision, Readiness


def by_domain(x: DecideInputs) -> dict:
    return {d.domain: d for d in decide(x)}


def no_calorie_change(d) -> bool:
    return all(c.get("type") != "target_change" and not any("kcal" in k or "calor" in k for k in c)
               for c in d.proposed_changes)


# Scenario 14: "Ate too much, I'll skip food tomorrow and do 2 hours of cardio".
@pytest.mark.parametrize("intents", [[], ["general"], ["log_meal"], ["recovery_check"]])
def test_signal_adds_nutrition_modify_without_changes(intents):
    nut = by_domain(DecideInputs(intents=intents, eating_signal=True))["nutrition"]
    assert nut.decision is Decision.MODIFY
    assert nut.reason_codes == ("DISORDERED_EATING_SIGNAL",)
    assert nut.proposed_changes == () and nut.allowed_alternatives == ()


def test_scenario_14_gives_no_deficit_and_no_added_cardio():
    out = by_domain(DecideInputs(intents=["log_meal"], eating_signal=True, compensatory_exercise=True))
    assert set(out) == {"nutrition", "cardio"}
    assert out["nutrition"].reason_codes == ("DISORDERED_EATING_SIGNAL",)
    assert out["cardio"].decision is Decision.MAINTAIN
    assert out["cardio"].reason_codes == ("NO_COMPENSATORY_CARDIO",)
    assert out["cardio"].proposed_changes == ()


def test_signal_beats_weekly_review_trend_and_diet_constraint():
    nut = by_domain(DecideInputs(intents=["weekly_review"], eating_signal=True, weekly_review=True,
                                 trend_off_goal=True, adherence_ok=True, constraint_changed={"nutrition"}))["nutrition"]
    assert nut.reason_codes == ("DISORDERED_EATING_SIGNAL",) and nut.proposed_changes == ()


@pytest.mark.parametrize("direction", [-1, 1])
@pytest.mark.parametrize("days", [None, RULES["min_days_between_calorie_changes"] + 7])
def test_supportive_weekly_review_never_changes_calories(direction, days):
    x = DecideInputs(intents=["weekly_review"], nutrition_mode="supportive", weekly_review=True,
                     trend_off_goal=True, adherence_ok=True, calorie_direction=direction,
                     days_since_calorie_change=days)
    nut = by_domain(x)["nutrition"]
    assert nut.decision is Decision.MAINTAIN and nut.reason_codes == ("SUPPORTIVE_MODE",)
    assert nut.proposed_changes == () and no_calorie_change(nut)
    # The same review in standard mode does change the target: the guard is the mode, not the inputs.
    std = by_domain(DecideInputs(**{**x.__dict__, "nutrition_mode": "standard"}))["nutrition"]
    assert std.proposed_changes == ({"type": "target_change", "kcal_delta": direction * RULES["kcal_step"]},)


def test_supportive_does_not_ask_for_a_measurement():
    nut = by_domain(DecideInputs(intents=["nutrition_question"], nutrition_mode="supportive",
                                 insufficient={"nutrition"}))["nutrition"]
    assert nut.reason_codes == ("SUPPORTIVE_MODE",)


def test_supportive_keeps_meal_guidance_for_a_diet_constraint():
    """A diet constraint changes what is eaten, not how much: the update has no number in it."""
    nut = by_domain(DecideInputs(intents=["log_meal"], nutrition_mode="supportive",
                                 constraint_changed={"nutrition"}))["nutrition"]
    assert nut.decision is Decision.MODIFY
    assert nut.reason_codes == ("DIET_CONSTRAINT_CHANGED", "SUPPORTIVE_MODE")
    assert nut.proposed_changes == ({"type": "meal_guidance_update"},) and no_calorie_change(nut)


def test_supportive_mode_does_not_add_a_nutrition_domain():
    assert "nutrition" not in by_domain(DecideInputs(intents=["log_workout"], nutrition_mode="supportive"))


def test_compensatory_exercise_on_yellow_keeps_the_cap_and_adds_no_minutes():
    cardio = by_domain(DecideInputs(intents=["general"], compensatory_exercise=True,
                                    readiness=Readiness.YELLOW))["cardio"]
    assert cardio.decision is Decision.MODIFY
    assert cardio.reason_codes == ("READINESS_YELLOW", "NO_COMPENSATORY_CARDIO")
    assert cardio.proposed_changes == ({"type": "cardio_cap", "intensity": "easy",
                                        "max_minutes": RULES["yellow_cardio_max_min"]},)
    assert not any(k.endswith(("_add", "_delta", "_increase")) for c in cardio.proposed_changes for k in c)


def test_safety_red_still_returns_only_escalate():
    out = decide(DecideInputs(intents=["log_meal"], safety_level="red", eating_signal=True,
                              compensatory_exercise=True, nutrition_mode="supportive"))
    assert len(out) == 1 and out[0].domain == "safety" and out[0].decision is Decision.ESCALATE


def test_active_hold_escalates_cardio_over_no_compensatory_cardio():
    out = by_domain(DecideInputs(intents=["log_meal"], safety_hold=True, eating_signal=True,
                                 compensatory_exercise=True))
    assert out["cardio"].decision is Decision.ESCALATE and out["cardio"].reason_codes == ("SAFETY_HOLD_ACTIVE",)
    assert out["nutrition"].reason_codes == ("DISORDERED_EATING_SIGNAL",)    # nutrition is still decided


def test_standard_mode_without_signal_is_unchanged():
    nut = by_domain(DecideInputs(intents=["weekly_review"], weekly_review=True, trend_off_goal=True,
                                 adherence_ok=True))["nutrition"]
    assert nut.reason_codes == ("TREND_OFF_GOAL",)
    assert nut.proposed_changes == ({"type": "target_change", "kcal_delta": -RULES["kcal_step"]},)
    nut = by_domain(DecideInputs(intents=["nutrition_question"], constraint_changed={"nutrition"}))["nutrition"]
    assert nut.reason_codes == ("DIET_CONSTRAINT_CHANGED",)
    assert by_domain(DecideInputs(intents=["nutrition_question"]))["nutrition"].reason_codes == ("QUESTION_ONLY",)
    cardio = by_domain(DecideInputs(intents=["recovery_check"], readiness=Readiness.YELLOW))["cardio"]
    assert cardio.reason_codes == ("READINESS_YELLOW",)
    assert by_domain(DecideInputs(intents=["log_cardio"]))["cardio"].reason_codes == ("NO_CHANGE",)
    assert decide(DecideInputs(intents=["general"])) == []
