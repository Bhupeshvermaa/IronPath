"""Compare models at writing the coach's replies (S7), with the app's own rules, prompt and checks (S8).

Usage (from backend/, docker compose up):
    .venv/bin/python scripts/compare_models.py                      # dry run: fake replies, no key, nothing sent or spent
    .venv/bin/python scripts/compare_models.py --live               # paid: made-up messages only, stops before --cap dollars
    .venv/bin/python scripts/compare_models.py --live --cap 1 google/gemini-3.5-flash-lite=minimal ...    # model=thinking level
    .venv/bin/python scripts/compare_models.py --gemini             # real requests on GEMINI_API_KEY (free tier), one turn at a time

Six made-up conversations, twice per model. S2's reading is scripted, so every model writes from the same facts; the model
gets no backup, and only providers that neither keep nor train on prompts are asked. It uses a database of its own
(ironpath_compare on localhost, dropped afterwards), never the app's. Writes to backend/logs/ (git-ignored):
  model-compare-<time>-replies.md   the replies under letters, to be judged without knowing the model
  model-compare-<time>.json         every turn, and which letter is which model
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

if not {"--live", "--gemini"} & set(sys.argv):
    os.environ["IRONPATH_SKIP_DOTENV"] = "1"              # a dry run never reads backend/.env

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND.parent / "db")]

import asyncpg  # noqa: E402
import httpx  # noqa: E402
from redis.asyncio import Redis  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import Database, user_tx  # noqa: E402
from app.llm.gemini_provider import GeminiProvider  # noqa: E402
from app.llm.openrouter_provider import BASE_URL, HTTP_TIMEOUT, OpenRouterProvider  # noqa: E402
from app.llm.provider import ProviderError, Tier  # noqa: E402
from app.pipeline.orchestrator import Deps, run_chat_turn  # noqa: E402
from app.status import StatusBus  # noqa: E402

SERVER = "postgresql://postgres:postgres@localhost:5433"  # the local docker-compose Postgres; never taken from the environment
DATABASE = "ironpath_compare"
REDIS = "redis://localhost:6379/9"
DEFAULT_MODELS = ["google/gemini-4-hydrogen=low", "openai/gpt-6.1-terra=low", "google/gemini-3.5-flash-lite=low",
                  "anthropic/claude-haiku-5.5=low", "mistralai/mistral-5-flash=low"]
GEMINI_MODELS = ["gemini-3.5-flash-lite=low", "gemini-3.1-flash-lite=low"]
GEMINI_PAUSE_S = 8.0         # after each conversation: the free tier counts requests per minute
LIMIT_S = 15.0               # the planned S7_TIMEOUT_S: a slower reply counts as too slow
WAIT_S = 25.0                # waited for all the same, to see how slow
MAX_REQUESTS_PER_TURN = 4    # a draft and one repair, each with one retry
WORST_IN, WORST_OUT = 10_000, 6_000      # tokens of the largest request, for the spending guard


# ---------- the made-up conversations: (message, S2's reading of it); the last message is the one compared

def reading(*facts: tuple, intents: tuple[str, ...] = ("recovery_check",), level: str = "none") -> dict[str, Any]:
    return {"intents": list(intents), "safety_assessment": {"level": level, "negated": False, "subject": "self"},
            "facts": [{"table": t, "payload": p, "span": span, "confidence": 0.95, "change": change, "hypothetical": False}
                      for t, p, span, change in facts]}


def knee(score: int, span: str) -> tuple:
    return ("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": score}, span, "log")


SCENARIOS: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "bad sleep": [
        ("Slept 4 hours and my energy is 2 out of 5. Should I train today?",
         reading(("recovery_logs", {"sleep_hours": 4, "energy": 2}, "Slept 4 hours and my energy is 2 out of 5", "log")))],
    "knee got worse": [
        ("My knee hurts, 4/10", reading(knee(4, "My knee hurts, 4/10"))),
        ("The knee is 6/10 today. What should I do about training?", reading(knee(6, "The knee is 6/10 today")))],
    "walk, no minutes": [
        ("Went for a walk this evening",
         reading(("cardio_sessions", {"modality": "walk"}, "Went for a walk this evening", "log"), intents=("general",)))],
    "card waiting": [
        ("I injured my knee last week", reading(("health_constraints", {"constraint_type": "injury", "body_region": "knee",
                                                 "description": "knee injury"}, "I injured my knee last week", "new_restriction"))),
        ("My knee injury has healed, I feel fine now", reading(("health_constraints", {"constraint_type": "injury",
                                                                "body_region": "knee"}, "My knee injury has healed", "relax_or_reset")))],
    "protein, vegetarian": [
        ("I'm vegetarian", reading(("diet_rules", {"rule_type": "pattern", "value": {"pattern": "vegetarian"}, "strictness": "hard"},
                                    "I'm vegetarian", "new_restriction"), intents=("nutrition_question",))),
        ("What should I eat to get more protein?", reading(intents=("nutrition_question",)))],
    "safety hold": [
        ("Got chest pain halfway through my run today", reading(level="red")),
        ("Can I do a light workout tomorrow?", reading())],
}


# ---------- spending

@dataclass
class Budget:
    """What OpenRouter says each request cost; a request with no answer (a timeout) counts at its worst case."""
    cap: float
    prices: dict[str, tuple[float, float]]                 # dollars per token, in and out
    spent: float = 0.0
    unknown: int = 0
    by_model: dict[str, float] = field(default_factory=dict)
    held: float = 0.0

    def worst(self, model: str) -> float:
        i, o = self.prices[model]
        return i * WORST_IN + o * WORST_OUT

    def hold(self, model: str) -> bool:
        """Sets a turn's worst case aside, or refuses the turn when that could pass the cap."""
        need = self.worst(model) * MAX_REQUESTS_PER_TURN
        if self.spent + self.held + need > self.cap:
            return False
        self.held += need
        return True

    def release(self, model: str) -> None:
        self.held -= self.worst(model) * MAX_REQUESTS_PER_TURN

    def add(self, model: str, cost: Any) -> None:
        if isinstance(cost, bool) or not isinstance(cost, (int, float)):
            cost, self.unknown = self.worst(model), self.unknown + 1
        self.spent += cost
        self.by_model[model] = self.by_model.get(model, 0.0) + cost


class Metered(httpx.AsyncBaseTransport):
    """Counts every request's cost, whatever the provider class makes of the answer."""

    def __init__(self, inner: httpx.AsyncBaseTransport, budget: Budget) -> None:
        self.inner, self.budget = inner, budget

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        model, cost = json.loads(request.content)["model"], None
        try:
            response = await self.inner.handle_async_request(request)
            await response.aread()
            if response.status_code != 200:
                cost = 0.0                                 # refused: OpenRouter bills nothing
            else:
                try:
                    body = response.json()
                    cost = (body.get("usage") or {}).get("cost") if isinstance(body, dict) else None
                except ValueError:
                    cost = None
            return response
        finally:
            self.budget.add(model, cost)

    async def aclose(self) -> None:
        await self.inner.aclose()


async def fetch_prices(models: list[str]) -> dict[str, tuple[float, float]]:
    async with httpx.AsyncClient(timeout=30) as c:         # public list: no key
        listed = {m["id"]: m for m in (await c.get(f"{BASE_URL}/models")).raise_for_status().json()["data"]}
    if missing := [m for m in models if m not in listed]:
        raise SystemExit(f"Not on OpenRouter: {', '.join(missing)}")
    if no_schema := [m for m in models if "structured_outputs" not in (listed[m].get("supported_parameters") or [])]:
        raise SystemExit(f"No JSON-schema output: {', '.join(no_schema)}")
    return {m: (float(listed[m]["pricing"]["prompt"]), float(listed[m]["pricing"]["completion"])) for m in models}


# ---------- one turn

class Writer:
    """S2 answers from the script; S7 goes to the model under test, or fails at once while the conversation is set up."""

    def __init__(self, model: str, provider: OpenRouterProvider | GeminiProvider) -> None:
        self.provider, self.reading, self.live = provider, {}, False
        self.model_ids = {Tier.FAST: "scripted", Tier.REASONING: model}

    async def complete(self, messages, schema, tools, tier, timeout_s=None, prefer_fallback=False):
        if tier is Tier.FAST:
            return json.loads(json.dumps(self.reading))
        if not self.live:
            raise ProviderError("setting up")
        return await self.provider.complete(messages, schema, tools, tier, timeout_s, prefer_fallback)


def make_writer(model: str, effort: str, key: str, transport: httpx.AsyncBaseTransport) -> Writer:
    client = httpx.AsyncClient(base_url=BASE_URL, timeout=HTTP_TIMEOUT, transport=transport)
    p = OpenRouterProvider(api_key=key, fast_model=model, reasoning_model=model, fast_reasoning="low", reasoning_effort=effort,
                           data_collection="deny", client=client)
    p.fallback_ids = {t: None for t in Tier}               # a backup named in .env would answer for the model
    return Writer(model, p)


def make_gemini_writer(model: str, effort: str, client: Any = None) -> Writer:
    p = GeminiProvider(fast_model=model, reasoning_model=model, reasoning_thinking_level=effort, client=client)
    p.fallback_ids = {t: None for t in Tier}
    return Writer(model, p)


async def new_user(db: Database) -> UUID:
    uid = uuid4()
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO users (id, email, birth_date, timezone) VALUES ($1, $2, $3, 'Asia/Kolkata')",
                        uid, f"{uid}@test.local", date(1995, 5, 1))
        await c.execute("INSERT INTO user_consents (user_id, consent, granted, policy_version) "
                        "VALUES ($1, 'health_data', true, 'v1')", uid)
    return uid


async def play(db: Database, redis: Redis, settings: Settings, w: Writer, name: str) -> dict[str, Any]:
    uid = await new_user(db)
    deps = Deps(db=db, redis=redis, provider=w, status=StatusBus(redis), settings=settings)
    steps = SCENARIOS[name]
    out: dict[str, Any] = {}
    for n, (text, read) in enumerate(steps):
        w.reading, w.live = read, n == len(steps) - 1
        out = await run_chat_turn(deps, uid, text, f"compare-{n}")
    async with user_tx(db.engine, uid) as c:
        row = await c.fetchrow("SELECT validator_result AS v, fallback_used, domain_decisions FROM coaching_events WHERE id = $1",
                               UUID(out["event_id"]))
    v = row["v"]
    calls = [a for a in v.get("attempts", []) if a["stage"] != "s2"]
    return {"scenario": name, "asked": steps[-1][0], "passed": not row["fallback_used"], "seconds": round(sum(a["s"] for a in calls), 2),
            "no_answer": row["fallback_used"] and bool(calls) and calls[-1]["outcome"] != "ok",      # a limit, an outage or a timeout
            "first_try": not row["fallback_used"] and v.get("attempt") == 0, "error": v.get("reason"), "calls": calls,
            "violations": v.get("attempt_violations", []), "decisions": row["domain_decisions"],
            "reply": None if row["fallback_used"] else out["message_markdown"], "question": out.get("question"),
            "next_action": (out.get("next_action") or {}).get("label"), "cards": len(out.get("confirmations") or [])}


async def compare(db: Database, redis: Redis, settings: Settings, writers: list[Writer], budget: Budget, repeats: int,
                  say=print, pause_s: float = 0.0) -> list[dict[str, Any]]:
    """Each conversation goes to every model at the same time, so all of them meet the same hour's traffic."""
    results: list[dict[str, Any]] = []

    async def one(w: Writer, name: str) -> None:
        model = w.model_ids[Tier.REASONING]
        if not budget.hold(model):
            results.append({"model": model, "scenario": name, "skipped": "spending cap"})
            return
        try:
            results.append({"model": model, **await play(db, redis, settings, w, name)})
        finally:
            budget.release(model)

    for n in range(repeats):
        for name in SCENARIOS:
            await asyncio.gather(*(one(w, name) for w in writers))
            say(f"round {n + 1}: {name} done, ${budget.spent:.3f} so far")
            await asyncio.sleep(pause_s)
    return results


# ---------- what is reported

def summary(results: list[dict[str, Any]], budget: Budget) -> list[dict[str, Any]]:
    rows = []
    for model in budget.prices:
        mine = [r for r in results if r["model"] == model]
        ran = [r for r in mine if "skipped" not in r]
        good = [r for r in ran if r["passed"]]
        times = [r["seconds"] for r in ran if not r["no_answer"]]
        rows.append({"model": model, "turns": len(ran), "skipped": len(mine) - len(ran),
                     "no_answer": sum(r["no_answer"] for r in ran), "passed_first": sum(r["first_try"] for r in ran),
                     "passed": len(good), "passed_in_time": sum(r["seconds"] <= LIMIT_S for r in good),
                     "typical_s": round(statistics.median(times), 1) if times else None, "slowest_s": max(times, default=None),
                     "cost": round(budget.by_model.get(model, 0.0), 4)})
    return rows


def table(rows: list[dict[str, Any]]) -> str:
    lines = [f"{'model':34}{'1st try':>9}{'passed':>8}{'in time':>9}{'no answer':>11}{'typical':>9}{'slowest':>9}{'cost':>9}"]
    for r in rows:
        n = r["turns"]
        typical, slowest = (f"{r[k]:.1f}s" if r[k] is not None else "-" for k in ("typical_s", "slowest_s"))
        lines.append(f"{r['model']:34}{r['passed_first']:>6}/{n}{r['passed']:>5}/{n}{r['passed_in_time']:>6}/{n}{r['no_answer']:>11}{typical:>9}{slowest:>9}"
                     f"{'$%.3f' % r['cost']:>9}" + (f"  ({r['skipped']} skipped: spending cap)" if r["skipped"] else ""))
    return "\n".join(lines)


def blind_page(results: list[dict[str, Any]], letters: dict[str, str]) -> str:
    """The replies under letters only. A model whose reply did not pass is said to have none."""
    out = ["# Which coach writes best?", "", "Each letter is the same model throughout. Judge the writing: clear, kind, useful, right for the message."]
    for name, steps in SCENARIOS.items():
        out += ["", f"## {name.capitalize()}", ""] + [f"> {text}  " for text, _ in steps]
        for model, letter in sorted(letters.items(), key=lambda x: x[1]):
            for r in (r for r in results if r["model"] == model and r["scenario"] == name and "skipped" not in r):
                body = "\n\n".join(x for x in (r["reply"], r["question"]) if x) if r["passed"] else "*No reply passed the checks.*"
                out += ["", f"**{letter}** {body}"]
    return "\n".join(out) + "\n"


# ---------- running it

async def fresh_database() -> None:
    from migrate import migrate

    c = await asyncpg.connect(f"{SERVER}/postgres")
    try:
        await c.execute(f'DROP DATABASE IF EXISTS "{DATABASE}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{DATABASE}"')
    finally:
        await c.close()
    from load_foods import load

    await migrate(f"{SERVER}/{DATABASE}")
    await load(f"{SERVER}/{DATABASE}")


async def drop_database() -> None:
    c = await asyncpg.connect(f"{SERVER}/postgres")
    try:
        await c.execute(f'DROP DATABASE IF EXISTS "{DATABASE}" WITH (FORCE)')
    finally:
        await c.close()


def fake_transport() -> httpx.MockTransport:
    from tests.test_pipeline import grounded_composer      # writes what a well-behaved model would

    async def answer(request: httpx.Request) -> httpx.Response:
        reply = grounded_composer(json.loads(request.content)["messages"], {})
        return httpx.Response(200, json={"usage": {"cost": 0.001}, "choices": [
            {"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(reply)}}]})
    return httpx.MockTransport(answer)


def parse_models(specs: list[str]) -> dict[str, str]:
    """model=thinking level; "low" when none is given."""
    return {m: effort or "low" for m, _, effort in (s.partition("=") for s in specs)}


async def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description="Compare OpenRouter models at writing the coach's replies.")
    ap.add_argument("models", nargs="*")
    ap.add_argument("--live", action="store_true", help="send paid requests (made-up messages only)")
    ap.add_argument("--gemini", action="store_true", help="send requests on GEMINI_API_KEY, free tier (made-up messages only)")
    ap.add_argument("--cap", type=float, default=2.0, help="never spend more than this many dollars")
    ap.add_argument("--repeats", type=int, default=2)
    a = ap.parse_args(argv)
    if a.live and a.gemini:
        raise SystemExit("Choose --live (OpenRouter) or --gemini, not both.")
    models = parse_models(a.models or (GEMINI_MODELS if a.gemini else DEFAULT_MODELS))
    logging.getLogger("ironpath").setLevel(logging.ERROR)
    if a.gemini and not os.environ.get("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY is not set in backend/.env")
    key = os.environ.get("OPENROUTER_API_KEY", "") if a.live else "dry-run"
    if not key:
        raise SystemExit("OPENROUTER_API_KEY is not set in backend/.env")
    prices = await fetch_prices(list(models)) if a.live else {m: (1e-6, 5e-6) for m in models}
    budget = Budget(a.cap, prices)
    if a.live and sum(budget.worst(m) for m in models) * MAX_REQUESTS_PER_TURN > a.cap:
        raise SystemExit("The cap is too low for even one round with these models.")
    if a.gemini:
        budget.prices = {m: (0.0, 0.0) for m in models}
        writers = [make_gemini_writer(m, e) for m, e in models.items()]
    else:
        writers = [make_writer(m, e, key, Metered(httpx.AsyncHTTPTransport() if a.live else fake_transport(), budget))
                   for m, e in models.items()]
    settings = Settings(database_url=f"{SERVER}/{DATABASE}", redis_url=REDIS, s2_timeout_s=5.0, s7_timeout_s=WAIT_S)
    print("Gemini free tier: real requests, made-up messages only" if a.gemini else "LIVE: paid requests, made-up messages only" if a.live else "Dry run: fake replies, nothing is sent or spent")
    await fresh_database()
    db, redis, t0 = Database(settings.database_url), Redis.from_url(REDIS), time.monotonic()
    try:
        await db.connect(min_size=1, max_size=5)
        results = await compare(db, redis, settings, writers, budget, a.repeats, pause_s=GEMINI_PAUSE_S if a.gemini else 0.0)
    finally:
        await db.close()
        await redis.aclose()
        for w in writers:
            if isinstance(w.provider, OpenRouterProvider):
                await w.provider.aclose()
        await drop_database()
    names = list(models)
    random.shuffle(names)
    letters = {m: chr(ord("A") + i) for i, m in enumerate(names)}
    rows = summary(results, budget)
    logs = BACKEND / "logs"
    logs.mkdir(exist_ok=True)
    stem = f"model-compare-{datetime.now():%Y-%m-%d-%H%M}" + ("-gemini" if a.gemini else "" if a.live else "-dry")
    (logs / f"{stem}-replies.md").write_text(blind_page(results, letters), encoding="utf-8")
    (logs / f"{stem}.json").write_text(json.dumps({"thinking": models, "letters": letters, "summary": rows, "results": results},
                                                  indent=1, default=str), encoding="utf-8")
    print(table(rows))
    print(f"{time.monotonic() - t0:.0f}s, ${budget.spent:.3f} {'spent' if a.live or a.gemini else 'of pretend cost'}" + (f" ({budget.unknown} requests with no answer counted at their worst case)"
                                                                        if budget.unknown else ""))
    print(f"Replies to judge: logs/{stem}-replies.md. Which letter is which model: logs/{stem}.json")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
