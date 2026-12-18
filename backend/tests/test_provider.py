"""GeminiProvider retry and fallback, with a fake client (no network, no API key)."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from google.genai import errors

from app.llm import gemini_provider as gp
from app.llm.gemini_provider import GeminiProvider
from app.llm.provider import ProviderError, Tier, start_attempt_log

OK = {"intents": ["general"]}


def err(code: int) -> errors.APIError:
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "message": "x", "status": "UNAVAILABLE"}})


class FakeModels:
    """Each script item is an exception to raise, a float delay (seconds) then OK, or a dict."""

    def __init__(self, script):
        self.script, self.calls = list(script), []

    async def generate_content(self, model, contents, config):
        self.calls.append((model, config))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, float):
            await asyncio.sleep(item)
            item = OK
        return SimpleNamespace(text=json.dumps(item))


def provider(script, fallback=None, primary_share=None):
    models = FakeModels(script)
    client = SimpleNamespace(aio=SimpleNamespace(models=models))
    p = GeminiProvider(fast_model="primary", reasoning_model="gemini-4-primary", fast_fallback_model=fallback,
                       reasoning_fallback_model=fallback, reasoning_thinking_level="low", client=client,
                       primary_share=primary_share)
    return p, models


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    monkeypatch.setattr(gp, "RETRY_DELAY_S", 0.01)
    monkeypatch.setattr(gp, "MIN_ATTEMPT_S", 0.05)


async def test_one_retry_on_503_then_success():
    p, m = provider([err(503), OK])
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "primary" and [c[0] for c in m.calls] == ["primary", "primary"]


async def test_two_503s_go_to_the_fallback():
    p, m = provider([err(503), err(503), OK], fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "backup" and [c[0] for c in m.calls] == ["primary", "primary", "backup"]


async def test_slow_primary_leaves_time_for_the_fallback():
    p, m = provider([5.0, OK], fallback="backup")
    t0 = asyncio.get_running_loop().time()
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=1.0)
    elapsed = asyncio.get_running_loop().time() - t0
    assert out["_model"] == "backup" and elapsed < 1.0          # primary cut at 60% of the budget


async def test_permanent_errors_are_not_retried():
    p, m = provider([err(400), OK], fallback="backup")
    with pytest.raises(ProviderError):
        await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert len(m.calls) == 1


async def test_no_fallback_and_two_503s_raise():
    p, m = provider([err(503), err(503)])
    with pytest.raises(ProviderError):
        await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert len(m.calls) == 2


async def test_unusable_output_moves_to_fallback():
    p, m = provider([["not", "an", "object"], OK], fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "backup"


async def test_thinking_config_only_on_the_primary_reasoning_model():
    p, m = provider([err(503), err(503), OK], fallback="flash-backup")
    await p.complete([{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], {}, None,
                     Tier.REASONING, timeout_s=2.0)
    configs = {model: cfg for model, cfg in m.calls}
    assert configs["gemini-4-primary"].thinking_config is not None
    assert configs["flash-backup"].thinking_config is None


def summary(entries):
    return [(e["stage"], e["model"], e["try"], e["outcome"]) for e in entries]


async def test_attempts_record_a_retry_gemini_live_009():
    """The live-009 case: one 503, then the same model answers on its second try."""
    log = start_attempt_log()
    p, _ = provider([err(503), OK], fallback="backup")
    await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert summary(log) == [("s2", "primary", 1, "503"), ("s2", "primary", 2, "ok")]
    assert all(isinstance(e["s"], float) for e in log)


async def test_attempts_record_the_fallback():
    log = start_attempt_log()
    p, _ = provider([err(503), err(503), OK], fallback="backup")
    await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0)
    assert summary(log) == [("s7", "gemini-4-primary", 1, "503"), ("s7", "gemini-4-primary", 2, "503"),
                            ("s7", "backup", 1, "ok")]


async def test_attempts_record_a_timeout():
    log = start_attempt_log()
    p, _ = provider([5.0, OK], fallback="backup")
    await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=1.0)
    assert [e["outcome"] for e in log] == ["timeout", "ok"] and log[0]["s"] < 1.0


async def test_reasoning_primary_gets_75_percent_by_default(monkeypatch):
    monkeypatch.delenv("GEMINI_REASONING_PRIMARY_SHARE", raising=False)
    log = start_attempt_log()
    p, _ = provider([5.0, OK], fallback="backup")
    await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=1.0)
    assert p.primary_share == {Tier.FAST: 0.6, Tier.REASONING: 0.75}
    assert [e["outcome"] for e in log] == ["timeout", "ok"] and 0.7 <= log[0]["s"] < 0.8


async def test_primary_share_is_configurable(monkeypatch):
    monkeypatch.setenv("GEMINI_FAST_PRIMARY_SHARE", "0.5")
    log = start_attempt_log()
    p, _ = provider([5.0, OK], fallback="backup")
    await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=1.0)
    assert p.primary_share[Tier.FAST] == 0.5 and 0.45 <= log[0]["s"] < 0.55


def test_out_of_range_share_is_refused():
    with pytest.raises(RuntimeError):
        provider([], primary_share={Tier.REASONING: 1.0})


async def test_without_a_fallback_the_primary_gets_the_whole_budget():
    log = start_attempt_log()
    p, _ = provider([0.9, OK])                  # 0.9 s would exceed 75% of 1.0 s
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=1.0)
    assert out["_model"] == "gemini-4-primary" and [e["outcome"] for e in log] == ["ok"]


async def test_prefer_fallback_skips_the_primary():
    log = start_attempt_log()
    p, m = provider([OK], fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0,
                           prefer_fallback=True)
    assert out["_model"] == "backup" and [c[0] for c in m.calls] == ["backup"]
    assert summary(log) == [("s7", "backup", 1, "ok")]


async def test_prefer_fallback_without_a_fallback_uses_the_primary():
    p, m = provider([OK])
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0,
                           prefer_fallback=True)
    assert out["_model"] == "gemini-4-primary" and len(m.calls) == 1


async def test_fallback_called_directly_gets_one_retry():
    log = start_attempt_log()
    p, _ = provider([err(503), OK], fallback="backup")
    await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0,
                     prefer_fallback=True)
    assert summary(log) == [("s7", "backup", 1, "503"), ("s7", "backup", 2, "ok")]


# ---------- quota 429s (S7 probe, 19 Dec 2026: a free-tier key allows 20 requests a day) ----------

def quota_err(retry_delay: str | None = "46757s", quota_id: str = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"):
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [{"quotaId": quota_id, "quotaValue": "20"}]}]
    if retry_delay is not None:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry_delay})
    return errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED",
                                              "details": details}})


def test_quota_wait_reads_retry_info_then_the_per_day_quota():
    assert gp._quota_wait(quota_err("46757s")) == 46757.0
    assert gp._quota_wait(quota_err("0.5s", "GenerateRequestsPerMinutePerProjectPerModel-FreeTier")) == 0.5
    assert gp._quota_wait(quota_err("0.5s")) == gp.PER_DAY_REST_S          # per day: never a short wait
    assert gp._quota_wait(quota_err("30s")) == gp.PER_DAY_REST_S
    assert gp._quota_wait(quota_err("999999s")) == gp.MAX_REST_S
    assert gp._quota_wait(quota_err(None)) == gp.PER_DAY_REST_S
    assert gp._quota_wait(quota_err(None, "GenerateRequestsPerMinutePerProjectPerModel-FreeTier")) is None
    assert gp._quota_wait(err(429)) is None


async def test_a_daily_quota_429_is_not_retried_and_rests_the_model():
    """Live 16-18 Dec: every hydrogen 429 was retried at once, spending two of the 20 daily requests."""
    log = start_attempt_log()
    p, m = provider([quota_err(), OK, OK], fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0)
    assert out["_model"] == "backup"
    assert summary(log) == [("s7", "gemini-4-primary", 1, "429"), ("s7", "backup", 1, "ok")]
    log = start_attempt_log()                       # the next turn: no request to the resting model
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0)
    assert out["_model"] == "backup" and [c[0] for c in m.calls] == ["gemini-4-primary", "backup", "backup"]
    assert summary(log) == [("s7", "gemini-4-primary", 1, "cooldown"), ("s7", "backup", 1, "ok")]


async def test_a_resting_primary_leaves_the_fallback_the_whole_budget():
    p, m = provider([1.0], fallback="backup", primary_share={Tier.FAST: 0.6, Tier.REASONING: 0.5})
    p._rest_until["gemini-4-primary"] = gp.time.monotonic() + 60
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=1.5)
    assert out["_model"] == "backup" and [c[0] for c in m.calls] == ["backup"]


async def test_the_rest_ends_when_the_delay_passes():
    p, m = provider([quota_err("30s", "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"), OK, OK], fallback="backup")
    await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert 29 < p._rest_until["primary"] - gp.time.monotonic() <= 30
    p._rest_until["primary"] -= 31                  # the delay has passed (the loop's clock is left alone)
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "primary" and [c[0] for c in m.calls] == ["primary", "backup", "primary"]


async def test_a_short_retry_delay_is_waited_out_on_the_same_model():
    p, m = provider([quota_err("0.1s", "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"), OK],
                    fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "primary" and [c[0] for c in m.calls] == ["primary", "primary"]
    assert p._rest_until == {}


async def test_a_retry_delay_longer_than_the_budget_moves_on():
    """gemini-helium on 19 Dec: 5 requests a minute, retryDelay 43s, inside a 15 s S7 budget."""
    p, m = provider([quota_err("43s", "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"), OK],
                    fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0)
    assert out["_model"] == "backup" and [c[0] for c in m.calls] == ["gemini-4-primary", "backup"]


async def test_a_plain_429_still_gets_its_one_retry():
    p, m = provider([err(429), OK], fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "primary" and [c[0] for c in m.calls] == ["primary", "primary"]


async def test_a_resting_model_without_a_fallback_fails_at_once():
    p, m = provider([quota_err(), OK])
    with pytest.raises(ProviderError):
        await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0)
    with pytest.raises(ProviderError):
        await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0)
    assert len(m.calls) == 1


async def test_a_short_delay_that_does_not_fit_the_primary_share_moves_on():
    """1.5 s fits under MAX_RETRY_WAIT_S but not inside the primary's 75% of a 2 s budget."""
    p, m = provider([quota_err("1.5s", "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"), OK], fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.REASONING, timeout_s=2.0)
    assert out["_model"] == "backup" and [c[0] for c in m.calls] == ["gemini-4-primary", "backup"]
    assert 1.0 < p._rest_until["gemini-4-primary"] - gp.time.monotonic() <= 1.5


async def test_a_per_day_quota_with_a_short_delay_is_still_not_retried():
    p, m = provider([quota_err("1s"), OK], fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "backup" and [c[0] for c in m.calls] == ["primary", "backup"]
    assert p._rest_until["primary"] - gp.time.monotonic() > gp.PER_DAY_REST_S - 5


async def test_a_resting_primary_gives_the_fallback_its_retry():
    """Review 19 Dec: one 503 from the backup must not fail S2 (fail-closed reply) while the primary rests."""
    log = start_attempt_log()
    p, m = provider([err(503), OK], fallback="backup")
    p._rest_until["primary"] = gp.time.monotonic() + 60
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "backup"
    assert summary(log) == [("s2", "primary", 1, "cooldown"), ("s2", "backup", 1, "503"), ("s2", "backup", 2, "ok")]


async def test_a_primary_that_starts_resting_mid_call_gives_the_fallback_its_retry():
    p, m = provider([quota_err(), err(503), OK], fallback="backup")
    out = await p.complete([{"role": "user", "content": "hi"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "backup" and [c[0] for c in m.calls] == ["primary", "backup", "backup"]
