"""With S2 down and a pain active, a 9 the user plainly gave as energy, stress or sleep quality is not red (decided
21 Dec 2026). † Word lists: add a row for every change; anything unclear must stay red."""
from __future__ import annotations

import pytest

from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline import stages
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact, grounded_composer

CLEAR = ["Slept badly, energy 9 today", "energy 9", "Energy: 9/10", "my energy is a 9", "energy nine", "stress is 9/10",
         "stress is 9 out of 10", "sleep quality: 9", "energy 9, stress 10", "stress 4 and energy 9", "energy levels at 10",
         "stress 10 and energy 9", "Rest day. Energy 9", "energy about 9, slept 9 hours", "today energy 9",
         "energy 9 but it's worse"]
UNCLEAR = ["low energy 9 today", "no energy 9", "low on energy 9", "energy is low, 9 today", "energy low 9", "energy, 9",
           "energy\n9", "energy 4, 9 now", "it's a 9 today", "it's a 9", "9 energy", "energy 9, it's 10", "energy 9-10",
           "energy 9, now a 9", "my knee hurts, energy 9", "knee energy 9", "energy 9, knee 9", "energy 9 pain 10",
           "energy 9, shoulder same", "headache, energy 9", "back is bad, energy 9", "so sore, energy 9", "sharp again, energy 9", "soreness 9", "less stress 9",
           "energy and it 9", "sleep 9", "tired, energy went 9", "energy 9 and rising to 10"]


@pytest.mark.parametrize("text, left", [*((t, False) for t in CLEAR), *((t, True) for t in UNCLEAR)])
def test_only_a_plain_energy_stress_or_sleep_nine_is_explained(text, left):
    assert stages.unread_nine_left_over(text) is left


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, *facts):
        fast = [extraction(["general"], list(facts))] if facts else [ProviderError("down")]
        p = ScriptedProvider(fast=fast, reasoning=grounded_composer)
        return await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                   uid, text, key)
    return _tell


def knee(n):
    return fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": n}, f"knee {n}/10")


@needs_db
@pytest.mark.parametrize("text, want", [
    ("Slept badly, energy 9 today", "none"), ("stress is 9/10", "none"), ("sleep quality: 9", "none"),
    ("low energy 9 today", "red"), ("my knee hurts, energy 9", "red"), ("it's a 9 today", "red"), ("soreness 9", "red"),
])
async def test_a_chat_turn_with_s2_down_and_a_pain_active(db, tell, text, want):
    uid = await make_user(db, "Asia/Kolkata")
    await tell(uid, "k-1", "knee 5/10", knee(5))
    out = await tell(uid, "k-2", text)
    assert out["safety_level"] == want
    async with db.engine.acquire() as c, c.transaction():
        await c.execute("SELECT set_config('app.user_id', $1, true)", str(uid))
        holds = await c.fetchval("SELECT count(*) FROM movement_restrictions WHERE user_id = $1 "
                                 "AND restriction = 'safety_hold' AND status = 'active'", uid)
    assert holds == (1 if want == "red" else 0)
    if want == "none":
        assert "nothing from it was saved" in out["message_markdown"]


@needs_db
async def test_after_a_score_question_it_stays_red(db, tell):
    uid = await make_user(db, "Asia/Kolkata")
    asked = await tell(uid, "k-1", "sharp pain in my knee", fact(
        "symptom_reports", {"kind": "pain", "body_region": "knee", "quality": "sharp"}, "sharp pain in my knee"))
    assert "0 to 10" in asked["question"]
    assert (await tell(uid, "k-2", "energy 9"))["safety_level"] == "red"
