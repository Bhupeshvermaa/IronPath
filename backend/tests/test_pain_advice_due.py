"""Active pain advice (the swap and any referral) comes once a day and with every training or recovery message, whatever
label S2 gave the message (decided 21 Dec: "Slept badly, energy 9 today" read as `general` got "your plan stays as it is")."""
from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.domain.decide import DecideInputs, decide
from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline import stages
from app.pipeline.compose import fallback_reply
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact

SWAP, SEE, KEEPS = "swap them for ones that don't", "physiotherapist or doctor", "Your plan stays as it is"
REF = [{"region": "knee", "reasons": ["worse"]}]


def codes(x):
    return [d.reason_codes[0] for d in decide(x)]


def test_the_rules_decide_training_when_the_advice_is_due():
    x = dict(intents=["general"], pain_flags=["knee"], pain_referrals=REF)
    assert codes(DecideInputs(**x)) == []
    assert codes(DecideInputs(**x, pain_advice_due=True)) == ["PAIN_FLAG", "PAIN_REFERRAL"]
    assert codes(DecideInputs(**x, pain_advice_due=True, safety_level="red")) == ["SAFETY_RED"]
    assert "PAIN_FLAG" not in codes(DecideInputs(**x, pain_advice_due=True, eating_signal=True))
    assert codes(DecideInputs(**x, pain_advice_due=True, safety_hold=True)) == ["SAFETY_HOLD_ACTIVE", "PAIN_REFERRAL"]


def test_the_fixed_reply_to_small_talk():
    say = lambda **kw: fallback_reply([], None, safety_hold=False, **kw)["message_markdown"]     # noqa: E731
    assert say(pain_active=True) == "Got it."
    assert say() == "Got it. Your plan stays as it is for now."
    assert say(pain_active=True, unread=True) == "I haven't changed your plan."


def knee(n, region="knee", **more):
    return fact("symptom_reports", {"kind": "pain", "body_region": region, "intensity": n, **more}, f"{region} {n}/10")


@pytest.fixture
def tell(db, redis, settings):
    count = iter(range(1000))

    async def _tell(uid, text, *facts, intents=("general",), **ex):
        p = ScriptedProvider(fast=[{**extraction(list(intents), list(facts)), **ex}], reasoning=[ProviderError("down")])
        out = await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                  uid, text, f"k-{next(count)}")
        _tell.last = out
        return out["message_markdown"]
    return _tell


@pytest.fixture
async def uid(db, tell):
    u = await make_user(db, "Asia/Kolkata")
    assert SWAP in await tell(u, "knee 5/10", knee(5))
    return u


async def edit(owner, sql, *args):
    """Rewrites stored rows, which are immutable outside a test."""
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute(sql, *args)


async def move(owner, uid, at):
    await edit(owner, "UPDATE coaching_events SET occurred_at = $2 WHERE user_id = $1", uid, at)


def midnight():
    return datetime.now(ZoneInfo("Asia/Kolkata")).replace(hour=0, minute=0, second=0, microsecond=0)


@needs_db
async def test_small_talk_after_the_advice_gets_none(tell, uid):
    assert await tell(uid, "thanks") == "Got it."


@needs_db
@pytest.mark.parametrize("text, facts, intents", [
    ("Slept badly, energy 4 today", [fact("recovery_logs", {"energy": 4}, "energy 4")], ["general"]),
    ("slept badly", [fact("recovery_logs", {"sleep_quality": "badly"}, "slept badly")], ["general"]),       # only asked about
    ("walked 30 minutes", [fact("cardio_sessions", {"modality": "walk", "duration_min": 30, "started_at": "2026-12-21T07:00:00+05:30"},
                                "walked 30 minutes")], ["general"]),
    ("can I train today?", [], ["recovery_check"]),
])
async def test_training_and_recovery_messages_always_get_it(tell, uid, text, facts, intents):
    for _ in range(2):
        out = await tell(uid, text, *facts, intents=intents)
        assert SWAP in out and KEEPS not in out


@needs_db
async def test_a_food_message_later_that_day_gets_none(tell, uid):
    out = await tell(uid, "ate two rotis", fact("food_logs", {"description": "two rotis"}, "ate two rotis"), intents=["log_meal"])
    assert SWAP not in out


@needs_db
async def test_the_first_message_of_the_day_gets_it_in_the_users_own_day(tell, uid, owner):
    await move(owner, uid, midnight() - timedelta(seconds=1))
    assert SWAP in await tell(uid, "thanks")
    assert await tell(uid, "thanks") == "Got it."
    await move(owner, uid, midnight() + timedelta(seconds=1))
    assert await tell(uid, "thanks") == "Got it."


@needs_db
async def test_a_confirmed_card_is_not_a_reply(tell, uid, owner):
    await edit(owner, "UPDATE coaching_events SET trigger_type = 'confirm' WHERE user_id = $1", uid)
    assert SWAP in await tell(uid, "thanks")


@needs_db
async def test_with_no_active_pain_nothing_changes(tell, uid):
    await tell(uid, "knee 1/10", knee(1))
    assert KEEPS in await tell(uid, "thanks")
    assert SWAP not in await tell(uid, "energy 4", fact("recovery_logs", {"energy": 4}, "energy 4"))
    assert tell.last["decisions"] == []


@needs_db
async def test_a_new_reason_or_a_second_pain_is_due_the_same_day(db, tell, uid, owner):
    await edit(owner, "UPDATE symptom_reports SET reported_at = reported_at - interval '9 days', "
                      "recorded_at = recorded_at - interval '9 days' WHERE user_id = $1", uid)
    out = await tell(uid, "thanks")                                            # lasting now, not said yet today
    assert SEE in out and SWAP in out and await tell(uid, "thanks") == "Got it."
    await owner.execute("INSERT INTO symptom_reports (id, lineage_id, user_id, kind, body_region, intensity, reported_at, "
                        "capture_method) VALUES ($2, $2, $1, 'pain', 'shoulder', 6, now(), 'form')", uid, uuid4())
    assert SWAP in await tell(uid, "thanks") and await tell(uid, "thanks") == "Got it."


@needs_db
async def test_a_hold_keeps_the_swap_until_it_is_lifted(tell, uid, owner):
    await move(owner, uid, midnight() - timedelta(hours=1))
    await owner.execute("INSERT INTO movement_restrictions (user_id, restriction, reason_code, event_id, status) "
                        "SELECT $1, 'safety_hold', 'S1_CHEST_PAIN', id, 'active' FROM coaching_events WHERE user_id = $1 LIMIT 1", uid)
    out = await tell(uid, "thanks")
    assert SWAP not in out and KEEPS not in out and "paused" in out
    assert tell.last["decisions"] == []                                        # nothing it can say yet
    await owner.execute("UPDATE movement_restrictions SET status = 'expired' WHERE user_id = $1", uid)
    assert SWAP in await tell(uid, "thanks")


@needs_db
async def test_an_eating_signal_goes_first_and_the_advice_waits(tell, uid, owner):
    await move(owner, uid, midnight() - timedelta(hours=1))
    assert SWAP not in await tell(uid, "I made myself throw up after dinner")
    assert SWAP in await tell(uid, "thanks")


def test_what_was_said_today_is_read_from_the_decisions():
    swap = {"proposed_changes": [{"type": "substitution", "pattern": "knee"}]}
    ref = {"proposed_changes": [{"type": "referral", "region": "knee", "reasons": ["lasting"]}]}
    assert stages.advice_said([swap, ref]) == {("swap", "knee"), ("see", "knee", "lasting")}
    assert stages.advice_said([{"proposed_changes": []}, {"proposed_changes": [{"type": "safety_hold"}]}]) == set()
