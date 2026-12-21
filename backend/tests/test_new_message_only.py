"""Facts come from the new message: when S2 quotes an earlier one it is asked once more (decided 21 Dec)."""
from __future__ import annotations

import json
import time
from datetime import date

import pytest

from app.llm.prompts import EXTRACT_SYSTEM_PROMPT
from app.llm.provider import ProviderError, ScriptedProvider, Tier
from app.pipeline import stages
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer

OLD = "My knee pain is a dull ache, 5 out of 10"


def pain(n, span, region="knee", **more):
    return fact("symptom_reports", {"kind": "pain", "body_region": region, "intensity": n, **more}, span)


def sleep(span):
    return fact("recovery_logs", {"sleep_hours": 6}, span)


def ex(*facts, **kw):
    return extraction(["general"], list(facts), **kw)


STALE = ex(pain(5, OLD, quality="dull"))


@pytest.fixture
def turn(db, redis, settings):
    async def _turn(uid, key, text, *fast):
        p = ScriptedProvider(fast=list(fast), reasoning=grounded_composer)
        out = await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                  uid, text, key)
        return out, [json.loads(m[-1]["content"]) for t, m in p.calls if t is Tier.FAST]
    return _turn


@pytest.fixture
async def uid(db, turn):
    u = await make_user(db, "Asia/Kolkata")
    _, calls = await turn(u, "k-first", OLD, STALE)
    assert len(calls) == 1 and await reports(db, u) == [(5, "dull", OLD)]
    return u


async def reports(db, u):
    async with user_tx(db.engine, u) as c:
        return [(r["intensity"], r["quality"], r["source_span"]) for r in await c.fetch(
            "SELECT intensity, quality, source_span FROM symptom_reports WHERE user_id = $1 ORDER BY recorded_at", u)]


def shown(out):
    return json.dumps([out["message_markdown"], out["question"], out["receipts"]])


pytestmark = needs_db


async def test_the_new_score_is_saved_after_one_more_call(db, turn, uid):
    out, calls = await turn(uid, "k-2", "My knee pain is 7 out of 10 now", STALE,
                            ex(pain(7, "My knee pain is 7 out of 10 now", quality="dull")))
    assert (await reports(db, uid))[1:] == [(7, None, "My knee pain is 7 out of 10 now")]
    assert OLD not in shown(out) and stages.UNREAD_QUESTION not in shown(out)
    assert [c["message"] for c in calls] == ["My knee pain is 7 out of 10 now"] * 2
    assert len(calls[0]["recent_turns"]) == 2 and [t["role"] for t in calls[1]["recent_turns"]] == ["assistant"]


@pytest.mark.parametrize("text, facts", [
    ("my KNEE pain is 7  out of 10", [pain(7, "My knee pain is 7 out of 10")]),
    ("thanks", []),
    (OLD, [pain(5, OLD)]),                                          # the same words again: they are in this message
    ("knee is 7", [pain(7, "the knee is a seven")]),                 # its own wording, from no earlier message
    ("what if my knee gets better?", [fact("symptom_reports", {"kind": "pain"}, OLD, hypothetical=True)]),
])
async def test_an_ordinary_message_makes_one_call(turn, uid, text, facts):
    assert len((await turn(uid, "k-2", text, ex(*facts)))[1]) == 1


@pytest.mark.parametrize("second", [STALE, ProviderError("503"), {"bad": 1}])
async def test_after_two_mistakes_it_asks_without_the_old_words(db, turn, uid, second):
    out, calls = await turn(uid, "k-2", "My knee pain is 7 out of 10 now", STALE, second)
    assert len(calls) == 2 and len(await reports(db, uid)) == 1
    assert out["question"] == stages.UNREAD_QUESTION and OLD not in shown(out)


async def test_a_slow_retry_is_cut_off(db, turn, uid, monkeypatch):
    monkeypatch.setattr(stages, "STALE_RETRY_S", 0.05)
    monkeypatch.setattr(stages, "OUTER_MARGIN_S", 0.05)
    t0 = time.monotonic()
    out, _ = await turn(uid, "k-2", "My knee pain is 7 out of 10 now", STALE, 5.0, STALE)
    assert out["question"] == stages.UNREAD_QUESTION and time.monotonic() - t0 < 1.0


@pytest.mark.parametrize("second", [ex(sleep("slept 6 hours"), pain(5, OLD)), ProviderError("503")])
async def test_facts_from_the_new_message_are_kept(db, turn, uid, second):
    out, _ = await turn(uid, "k-2", "slept 6 hours, knee is 7 now", ex(sleep("slept 6 hours"), pain(5, OLD)), second)
    assert [r["table"] for r in out["receipts"]] == ["recovery_logs"] and len(await reports(db, uid)) == 1
    assert out["question"] == stages.UNREAD_QUESTION


async def test_what_the_first_reading_got_right_survives_the_retry(db, turn, uid):
    out, _ = await turn(uid, "k-2", "slept 6 hours, knee is 7 now", ex(sleep("slept 6 hours"), pain(5, OLD)),
                        ex(pain(7, "knee is 7 now")))
    assert sorted(r["table"] for r in out["receipts"]) == ["recovery_logs", "symptom_reports"]
    assert (await reports(db, uid))[-1][0] == 7 and out["question"] != stages.UNREAD_QUESTION


async def test_an_old_fact_beside_the_new_one_is_dropped_quietly(db, turn, uid):
    both = ex(pain(5, OLD), pain(7, "knee is 7 now"))
    out, _ = await turn(uid, "k-2", "knee is 7 now", both, ProviderError("503"))
    assert [r[0] for r in await reports(db, uid)] == [5, 7] and out["question"] != stages.UNREAD_QUESTION


async def test_an_old_fact_re_read_from_a_thank_you_says_nothing(db, turn, uid):
    out, _ = await turn(uid, "k-2", "thanks", STALE, ex())
    assert out["question"] != stages.UNREAD_QUESTION and len(await reports(db, uid)) == 1


@pytest.mark.parametrize("text", ["It's a 9 now", "my knee is a nine now"])
@pytest.mark.parametrize("second", ["read", STALE, ProviderError("503")])
async def test_a_nine_is_red_in_every_case(turn, uid, text, second):
    second = ex(pain(9, text)) if second == "read" else second
    assert (await turn(uid, "k-2", text, STALE, second))[0]["safety_level"] == "red"


@pytest.mark.parametrize("text, first", [
    ("It's 5 out of 10 still", STALE),                                       # the "out of 10" is no 10
    ("did 9 reps, slept badly", ex(sleep(OLD))),                              # what was lost is not a pain
])
async def test_other_numbers_are_not_red(turn, uid, text, first):
    assert (await turn(uid, "k-2", text, first, first))[0]["safety_level"] != "red"


async def test_a_red_from_the_first_reading_is_never_lost(turn, uid):
    out, _ = await turn(uid, "k-2", "I feel odd", ex(pain(5, OLD), level="red"), ex())
    assert out["safety_level"] == "red"


async def test_an_eating_concern_from_the_first_reading_is_never_lost(uid, settings):
    concern = {"kind": "distress", "subject": "self", "span": "I feel guilty", "confidence": 0.9}
    p = ScriptedProvider(fast=[{**STALE, "eating_concern": concern}, ex()], reasoning=[])
    recent = [{"role": "user", "content": OLD}]
    got = await stages.s2_extract(p, "I feel guilty", recent, date.today(), "Asia/Kolkata", [], 5)
    assert got.eating_concern.kind == "distress" and got.facts == []


def test_the_prompt_says_what_recent_turns_are_for():
    said = " ".join(EXTRACT_SYSTEM_PROMPT.split())
    assert "recent_turns is background only" in said and "never from recent_turns" in said
