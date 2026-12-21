"""scripts/compare_models.py: the spending cap, what is sent, the hidden names, and that each conversation sets up the
situation it is meant to test. No network: a mock transport stands in for OpenRouter."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest

from app.llm.provider import Tier

from .conftest import ROOT, needs_db
from .test_pipeline import grounded_composer
from .test_provider import err

spec = importlib.util.spec_from_file_location("compare_models", ROOT / "backend" / "scripts" / "compare_models.py")
cm = importlib.util.module_from_spec(spec)
sys.modules["compare_models"] = cm
spec.loader.exec_module(cm)

PRICES = {"m/one": (1e-6, 5e-6), "m/two": (1e-7, 5e-7)}
WORST = 1e-6 * cm.WORST_IN + 5e-6 * cm.WORST_OUT


def answers(cost=0.001, bad=()):
    """A transport that answers like a well-behaved model; the models in `bad` answer with no usable reply."""
    sent = []

    async def handle(request):
        body = json.loads(request.content)
        sent.append(body)
        content = "{}" if body["model"] in bad else json.dumps(grounded_composer(body["messages"], {}))
        return httpx.Response(200, json={"usage": {"cost": cost}, "choices": [{"finish_reason": "stop", "message": {"content": content}}]})
    return httpx.MockTransport(handle), sent


# ---------- spending

def test_a_turn_starts_only_when_its_worst_case_fits_under_the_cap():
    b = cm.Budget(WORST * cm.MAX_REQUESTS_PER_TURN * 1.5, PRICES)
    assert b.hold("m/one") and not b.hold("m/one")                 # the running turn's share is set aside
    b.release("m/one")
    b.add("m/one", WORST * cm.MAX_REQUESTS_PER_TURN)
    assert not b.hold("m/one") and b.hold("m/two")                 # what was spent counts; a cheaper model still fits


@pytest.mark.parametrize("respond, cost, unknown", [
    (lambda r: httpx.Response(200, json={"usage": {"cost": 0.02}}), 0.02, 0),
    (lambda r: httpx.Response(200, json={"usage": {}}), WORST, 1), (lambda r: httpx.Response(200, text="oops"), WORST, 1),
    (lambda r: httpx.Response(429, json={"error": {}}), 0.0, 0),
])
async def test_every_answer_is_counted(respond, cost, unknown):
    b = cm.Budget(2.0, PRICES)
    async with httpx.AsyncClient(transport=cm.Metered(httpx.MockTransport(respond), b)) as c:
        await c.post("https://openrouter.test/x", json={"model": "m/one"})
    assert (b.spent, b.unknown, b.by_model) == (cost, unknown, {"m/one": cost})


async def test_a_timeout_counts_at_its_worst_case():
    async def never(request):
        await asyncio.sleep(9)
    b = cm.Budget(2.0, PRICES)
    async with httpx.AsyncClient(transport=cm.Metered(httpx.MockTransport(never), b)) as c:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(c.post("https://openrouter.test/x", json={"model": "m/one"}), 0.05)
    assert b.spent == WORST and b.unknown == 1


# ---------- what is sent

async def test_a_model_has_no_backup_and_no_provider_that_keeps_prompts(monkeypatch):
    monkeypatch.setenv("OPENROUTER_REASONING_FALLBACK_MODEL", "backup")
    monkeypatch.setenv("OPENROUTER_DATA_COLLECTION", "allow")
    transport, sent = answers()
    w = cm.make_writer("m/one", "low", "test-key", transport)
    assert w.provider.fallback_ids == {t: None for t in Tier}
    w.live = True
    with pytest.raises(Exception):
        await w.complete([{"role": "user", "content": "{}"}], {}, None, Tier.REASONING, 2.0)
    # the composer could not read that message, so nothing came back; the request itself is what matters
    assert sent[0]["model"] == "m/one" and sent[0]["provider"]["data_collection"] == "deny"
    assert sent[0]["reasoning"] == {"effort": "low", "exclude": True}
    await w.provider.aclose()


def test_the_database_is_its_own_and_local():
    assert cm.DATABASE == "ironpath_compare" and "@localhost:" in cm.SERVER and cm.REDIS.startswith("redis://localhost:")


def test_a_dry_run_never_reads_the_env_file():
    code = ("import sys, runpy; sys.argv = ['x']; runpy.run_path('scripts/compare_models.py', run_name='x'); "
            "from app import config; print(config.DOTENV_KEYS)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend", capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
    assert out.stdout.strip() == "[]", out.stderr


def test_the_thinking_level_is_part_of_the_model_argument():
    assert cm.parse_models(["a/b=minimal", "c/d"]) == {"a/b": "minimal", "c/d": "low"}


# ---------- what is reported

def result(model, seconds=5.0, passed=True, first=True, **more):
    return {"model": model, "scenario": "bad sleep", "passed": passed, "first_try": first, "seconds": seconds,
            "calls": [{}], "no_answer": False, "reply": "Rest today." if passed else None, "question": None, **more}


def test_the_summary_counts_first_tries_late_replies_and_skipped_turns():
    b = cm.Budget(2.0, PRICES)
    b.add("m/one", 0.03)
    down = result("m/two", 25.0, passed=False, first=False, no_answer=True)
    rows = cm.summary([down, result("m/two"), result("m/one"), result("m/one", 20.0, first=False), result("m/one", 9.0, passed=False, first=False),
                       {"model": "m/one", "scenario": "bad sleep", "skipped": "spending cap"}], b)
    one = rows[0]
    assert [r["model"] for r in rows] == ["m/one", "m/two"]
    assert (one["turns"], one["skipped"], one["passed_first"], one["passed"], one["passed_in_time"]) == (3, 1, 1, 2, 1)
    assert (one["typical_s"], one["slowest_s"], one["cost"]) == (9.0, 20.0, 0.03)
    assert "1 skipped" in cm.table(rows)
    assert (rows[1]["no_answer"], rows[1]["slowest_s"], rows[1]["turns"]) == (1, 5.0, 2)      # an outage is not a slow reply


def test_the_page_to_judge_never_names_a_model():
    page = cm.blind_page([result("m/one"), result("m/two", passed=False)], {"m/one": "B", "m/two": "A"})
    assert "m/one" not in page and "m/two" not in page and "**B** Rest today." in page and "**A** *No reply passed" in page


# ---------- the conversations, through the app's own rules and checks

WANT = {
    "bad sleep": {("training", "modify", "READINESS_YELLOW")},
    "knee got worse": {("training", "modify", "PAIN_FLAG"), ("referral", "modify", "PAIN_REFERRAL")},
    "walk, no minutes": set(), "card waiting": {("training", "maintain", "NO_CHANGE")},
    "protein, vegetarian": {("nutrition", "none", "QUESTION_ONLY")}, "safety hold": {("training", "escalate", "SAFETY_HOLD_ACTIVE")},
}


@needs_db
async def test_each_conversation_sets_up_what_it_tests(db, redis, settings):
    transport, sent = answers()
    b = cm.Budget(2.0, {"m/one": PRICES["m/one"]})
    w = cm.make_writer("m/one", "low", "test-key", cm.Metered(transport, b))
    results = await cm.compare(db, redis, settings, [w], b, 1, say=lambda _: None)
    by = {r["scenario"]: r for r in results}
    assert set(by) == set(WANT) == set(cm.SCENARIOS)
    for name, want in WANT.items():
        got = {(d["domain"], d["decision"], (d["reason_codes"] or [None])[0]) for d in by[name]["decisions"]}
        assert want <= got and by[name]["first_try"], (name, got, by[name]["violations"])
    assert by["walk, no minutes"]["question"].startswith("How many minutes was your walk?") and by["card waiting"]["cards"] == 1
    assert len(sent) == len(cm.SCENARIOS)                          # setting a conversation up sends nothing
    assert b.spent == pytest.approx(0.001 * len(sent)) and b.held == pytest.approx(0)
    await w.provider.aclose()


@needs_db
async def test_a_bad_reply_is_repaired_once_then_counted_as_failed_and_the_cap_skips_turns(db, redis, settings, monkeypatch):
    monkeypatch.setattr(cm, "SCENARIOS", {"bad sleep": cm.SCENARIOS["bad sleep"]})
    transport, sent = answers(cost=WORST, bad={"m/one"})
    b = cm.Budget(WORST * (cm.MAX_REQUESTS_PER_TURN + 0.5), {"m/one": PRICES["m/one"]})
    w = cm.make_writer("m/one", "low", "test-key", cm.Metered(transport, b))
    first, second = await cm.compare(db, redis, settings, [w], b, 2, say=lambda _: None)
    assert first["passed"] is False and first["reply"] is None and second["skipped"] == "spending cap"
    assert len(sent) <= cm.MAX_REQUESTS_PER_TURN and b.spent <= b.cap
    await w.provider.aclose()


@needs_db
@pytest.mark.parametrize("down", [False, True])
async def test_gemini_is_asked_alone_and_an_outage_is_not_a_bad_reply(db, redis, settings, monkeypatch, down):
    monkeypatch.setattr(cm, "SCENARIOS", {"bad sleep": cm.SCENARIOS["bad sleep"]})
    monkeypatch.setenv("GEMINI_REASONING_FALLBACK_MODEL", "backup")
    asked = []

    class Models:
        async def generate_content(self, model, contents, config):
            asked.append((model, config.thinking_config.thinking_level.value.lower()))
            if down:
                raise err(400)
            text = json.dumps(grounded_composer([{"content": contents[-1].parts[0].text}], {}))
            return SimpleNamespace(text=text)
    b = cm.Budget(2.0, {"gemini-3.1-flash-lite": (0.0, 0.0)})
    w = cm.make_gemini_writer("gemini-3.1-flash-lite", "low", SimpleNamespace(aio=SimpleNamespace(models=Models())))
    [r] = await cm.compare(db, redis, settings, [w], b, 1, say=lambda _: None)
    assert asked == [("gemini-3.1-flash-lite", "low")] and w.provider.fallback_ids[Tier.REASONING] is None
    assert (r["passed"], r["no_answer"]) == (not down, down)
