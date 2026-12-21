"""OpenRouterProvider: request shape, retry, fallback, rests and key hygiene, on a mock transport (no network)."""
from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest

from app.llm import openrouter_provider as orp
from app.llm.openrouter_provider import OpenRouterProvider, _parse, _quota_wait
from app.llm.provider import ProviderError, Tier, start_attempt_log

KEY = "sk-or-v1-test-not-a-real-key"
OK = {"intents": ["general"]}
MSGS = [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]


def reply(obj=OK, finish="stop", content=None):
    return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {
        "role": "assistant", "content": json.dumps(obj) if content is None else content}}]})


def error(code, message="x", headers=None):
    return httpx.Response(code, json={"error": {"code": code, "message": message}}, headers=headers or {})


def provider(script, fallback=None, **kw):
    """Each script item is an httpx.Response, an exception to raise, or a float delay before OK."""
    calls, items = [], list(script)

    async def handle(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content) | {"_auth": request.headers.get("authorization")})
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, float):
            await asyncio.sleep(item)
            return reply()
        return item

    client = httpx.AsyncClient(base_url="https://openrouter.test/api/v1", transport=httpx.MockTransport(handle))
    p = OpenRouterProvider(api_key=KEY, fast_model="fast-primary", reasoning_model="reason-primary",
                           fast_fallback_model=fallback, reasoning_fallback_model=fallback, client=client, **kw)
    return p, calls


def models(calls):
    return [c["model"] for c in calls]


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    monkeypatch.setattr(orp, "RETRY_DELAY_S", 0.01)
    monkeypatch.setattr(orp, "MIN_ATTEMPT_S", 0.05)


# ---------- the request

async def test_the_request_asks_for_json_from_providers_that_keep_nothing():
    p, calls = provider([reply()])
    out = await p.complete(MSGS, {"type": "object"}, None, Tier.FAST, timeout_s=2.0)
    body = calls[0]
    assert out == OK | {"_model": "fast-primary"}
    assert body["messages"] == MSGS and body["model"] == "fast-primary"
    assert body["response_format"] == {"type": "json_schema", "json_schema": {"name": "reply", "strict": False, "schema": {"type": "object"}}}
    assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
    assert body["_auth"] == f"Bearer {KEY}"


async def test_reasoning_is_off_for_s2_low_for_s7_and_left_to_the_fallback():
    p, calls = provider([reply(), error(503), error(503), reply()], fallback="backup")
    await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0)
    await p.complete(MSGS, {}, None, Tier.REASONING, timeout_s=2.0)
    assert calls[0]["reasoning"] == {"enabled": False}
    assert calls[1]["reasoning"] == {"effort": "low", "exclude": True}
    assert calls[3]["model"] == "backup" and "reasoning" not in calls[3]


async def test_a_reply_with_no_user_message_still_has_one():
    p, calls = provider([reply()])
    await p.complete([{"role": "system", "content": "s"}], {}, None, Tier.FAST, timeout_s=2.0)
    assert calls[0]["messages"][-1] == {"role": "user", "content": "Proceed."}


# ---------- retry and fallback

async def test_one_retry_on_503_then_success():
    p, calls = provider([error(503), reply()])
    out = await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0)
    assert out["_model"] == "fast-primary" and models(calls) == ["fast-primary", "fast-primary"]


async def test_two_503s_go_to_the_fallback_and_are_logged():
    log = start_attempt_log()
    p, calls = provider([error(503), error(502), reply()], fallback="backup")
    out = await p.complete(MSGS, {}, None, Tier.REASONING, timeout_s=2.0)
    assert out["_model"] == "backup"
    assert [(e["stage"], e["model"], e["try"], e["outcome"]) for e in log] == [
        ("s7", "reason-primary", 1, "503"), ("s7", "reason-primary", 2, "502"), ("s7", "backup", 1, "ok")]


async def test_an_error_inside_a_200_is_treated_as_that_error():
    p, calls = provider([httpx.Response(200, json={"error": {"code": 503, "message": "provider down"}}), reply()])
    assert (await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0))["_model"] == "fast-primary"
    assert len(calls) == 2


async def test_a_dropped_connection_is_retried():
    p, calls = provider([httpx.ConnectError("reset"), reply()])
    assert (await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0))["_model"] == "fast-primary"


async def test_a_slow_primary_leaves_time_for_the_fallback():
    log = start_attempt_log()
    p, calls = provider([5.0, reply()], fallback="backup")
    out = await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=1.0)
    assert out["_model"] == "backup" and [e["outcome"] for e in log] == ["timeout", "ok"]


@pytest.mark.parametrize("bad", [reply(content="Sure! Here is your plan."), reply(finish="length"), reply(content="")])
async def test_unusable_output_moves_to_the_fallback(bad):
    p, calls = provider([bad, reply()], fallback="backup")
    assert (await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0))["_model"] == "backup"


async def test_a_real_reply_slower_than_five_seconds_arrives(monkeypatch):
    """On a real local connection: httpx's own 5 s limit cut off slow replies whatever the stage budget was."""
    ok = reply().content

    async def slow(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        await asyncio.sleep(5.4)
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n" % len(ok) + ok)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(slow, "127.0.0.1", 0)
    monkeypatch.setenv("OPENROUTER_BASE_URL", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/api/v1")
    p, log = OpenRouterProvider(api_key=KEY, reasoning_model="m"), start_attempt_log()
    try:
        assert (await p.complete(MSGS, {}, None, Tier.REASONING, timeout_s=9.0))["_model"] == "m"
        assert [e["outcome"] for e in log] == ["ok"]
    finally:
        await p.aclose()
        server.close()


@pytest.mark.parametrize("body", [{"choices": [None]}, {"choices": [{"message": "hi"}]}, {"choices": {"a": 1}}, {"choices": "x"},
                                  {"choices": []}, {}, [1], None, {"choices": [{"message": {"content": 5}}]},
                                  {"choices": [{"message": {"content": [{"text": None}]}}]}])
async def test_a_reply_of_an_unexpected_shape_moves_to_the_fallback(body):
    log = start_attempt_log()
    p, calls = provider([httpx.Response(200, json=body), reply()], fallback="backup")
    assert (await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0))["_model"] == "backup"
    assert [e["outcome"] for e in log] == ["unusable", "ok"]


async def test_a_body_that_cannot_be_read_is_retried():
    p, calls = provider([httpx.DecodingError("bad gzip"), reply()])
    assert (await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0))["_model"] == "fast-primary"


async def test_an_unavailable_primary_goes_to_the_fallback_at_once():
    log = start_attempt_log()
    p, calls = provider([error(404, "No endpoints found"), reply()], fallback="backup")
    assert (await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0))["_model"] == "backup"
    assert [e["outcome"] for e in log] == ["404", "ok"]


@pytest.mark.parametrize("code", [400, 401, 402, 403])
async def test_permanent_errors_are_not_retried(code):
    p, calls = provider([error(code, "nope")], fallback="backup")
    with pytest.raises(ProviderError, match=str(code)):
        await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0)
    assert len(calls) == 1


async def test_no_provider_for_the_data_policy_says_why():
    p, _ = provider([error(404, "No endpoints found matching your data policy")])
    with pytest.raises(ProviderError, match="OPENROUTER_DATA_COLLECTION=deny"):
        await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0)


async def test_prefer_fallback_skips_the_primary():
    p, calls = provider([reply()], fallback="backup")
    assert (await p.complete(MSGS, {}, None, Tier.REASONING, timeout_s=2.0, prefer_fallback=True))["_model"] == "backup"
    assert models(calls) == ["backup"]


# ---------- rate limits

def test_quota_wait_reads_retry_after_then_the_reset_time_then_the_daily_cap():
    assert _quota_wait(httpx.Headers({"retry-after": "1.5"}), "") == 1.5
    assert _quota_wait(httpx.Headers({"x-ratelimit-reset": "1000000"}), "", now=990.0) == 10.0
    assert _quota_wait(httpx.Headers({}), "Rate limit exceeded: free-models-per-day") == orp.PER_DAY_REST_S
    assert _quota_wait(httpx.Headers({}), "slow down") is None


async def test_the_daily_free_cap_rests_the_model_and_the_next_turn_skips_it():
    log = start_attempt_log()
    p, calls = provider([error(429, "Rate limit exceeded: free-models-per-day"), reply(), reply()], fallback="backup")
    assert (await p.complete(MSGS, {}, None, Tier.REASONING, timeout_s=2.0))["_model"] == "backup"
    assert (await p.complete(MSGS, {}, None, Tier.REASONING, timeout_s=2.0))["_model"] == "backup"
    assert models(calls) == ["reason-primary", "backup", "backup"]
    assert [e["outcome"] for e in log] == ["429", "ok", "cooldown", "ok"]


async def test_a_short_retry_after_is_waited_out_on_the_same_model():
    p, calls = provider([error(429, "slow down", {"retry-after": "0.1"}), reply()], fallback="backup")
    assert (await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0))["_model"] == "fast-primary"


async def test_a_plain_429_still_gets_its_one_retry():
    p, calls = provider([error(429), reply()])
    assert (await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0))["_model"] == "fast-primary"


# ---------- settings and secrets

def test_the_key_is_required(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY must be set"):
        OpenRouterProvider()


def test_models_and_settings_come_from_the_environment(monkeypatch):
    for k, v in {"OPENROUTER_API_KEY": KEY, "OPENROUTER_FAST_MODEL": "a", "OPENROUTER_REASONING_MODEL": "b",
                 "OPENROUTER_REASONING_FALLBACK_MODEL": "c", "OPENROUTER_REASONING_EFFORT": "high"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("OPENROUTER_FAST_FALLBACK_MODEL", raising=False)
    p = OpenRouterProvider()
    assert (p.model_ids, p.fallback_ids) == ({Tier.FAST: "a", Tier.REASONING: "b"}, {Tier.FAST: None, Tier.REASONING: "c"})
    assert p.effort == {Tier.FAST: "off", Tier.REASONING: "high"} and p.data_collection == "deny"


@pytest.mark.parametrize("kw,match", [({"data_collection": "maybe"}, "deny or allow"), ({"reasoning_effort": "max"}, "one of"),
                                      ({"primary_share": {Tier.FAST: 0.99}}, "between")])
def test_bad_settings_are_refused(kw, match):
    with pytest.raises(RuntimeError, match=match):
        OpenRouterProvider(api_key=KEY, **kw)


def test_production_refuses_providers_that_keep_prompts():
    with pytest.raises(RuntimeError, match="refused in production"):
        OpenRouterProvider(api_key=KEY, data_collection="allow", environment="production")
    assert OpenRouterProvider(api_key=KEY, data_collection="allow", environment="development").data_collection == "allow"


async def test_the_key_never_reaches_logs_or_errors(caplog):
    caplog.set_level(logging.DEBUG)
    p, _ = provider([error(503), error(401, "bad key")])
    with pytest.raises(ProviderError) as exc:
        await p.complete(MSGS, {}, None, Tier.FAST, timeout_s=2.0)
    assert KEY not in str(exc.value) and KEY not in caplog.text


def test_make_provider_picks_openrouter(monkeypatch):
    from app import main
    monkeypatch.setenv("IRONPATH_LLM", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    p = main.make_provider()
    assert isinstance(p, OpenRouterProvider)
    assert p.primary_share == {Tier.FAST: main.settings.fast_primary_share, Tier.REASONING: main.settings.reasoning_primary_share}


def test_parse_takes_a_fenced_or_wrapped_object():
    assert _parse('```json\n{"a": 1}\n```') == {"a": 1}
    assert _parse('Here you go: {"a": 1} done') == {"a": 1}
    assert _parse([{"type": "text", "text": '{"a": 1}'}]) == {"a": 1}
    assert _parse("[1, 2]") is None and _parse(None) is None
