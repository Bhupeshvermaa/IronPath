"""Provider abstraction (spec §1A model routing): one interface, two tiers.

Adapters for a real model vendor implement LLMProvider.complete() and return the parsed
JSON object the schema describes. ScriptedProvider is for tests and local development.
"""
from __future__ import annotations

import asyncio
import contextvars
import time
from collections import deque
from enum import Enum
from typing import Any, Callable, Protocol


class Tier(str, Enum):
    FAST = "fast"            # S2 extraction, meal parsing
    REASONING = "reasoning"  # S7 composition, weekly review


class ProviderError(RuntimeError):
    pass


# ---------- per-turn attempt log (stored in coaching_events.validator_result.attempts) ----------
# The orchestrator starts a fresh list for each turn; every model call made while handling that turn
# appends one entry, successful or not, so retries and fallbacks can be counted in SQL.

MAX_ATTEMPTS_RECORDED = 20
_attempts: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
    "ironpath_llm_attempts", default=None)
_stage: contextvars.ContextVar[str | None] = contextvars.ContextVar("ironpath_llm_stage", default=None)
_STAGE_BY_TIER = {"fast": "s2", "reasoning": "s7"}


def start_attempt_log() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    _attempts.set(entries)
    return entries


def set_attempt_stage(stage: str) -> None:
    """Label the model calls that follow (e.g. "s2", "s7", "s7_repair")."""
    _stage.set(stage)


def record_attempt(tier: "Tier", model: str, try_no: int, outcome: str, seconds: float) -> None:
    """outcome: "ok", an HTTP status code ("503"), "timeout", "transport", "unusable", "error", "cancelled" or "cooldown" (skipped: its quota is resting)."""
    entries = _attempts.get()
    if entries is None or len(entries) >= MAX_ATTEMPTS_RECORDED:
        return
    entries.append({"stage": _stage.get() or _STAGE_BY_TIER.get(tier.value, tier.value), "model": model,
                    "try": try_no, "outcome": outcome, "s": round(seconds, 2)})


class LLMProvider(Protocol):
    model_ids: dict[Tier, str]

    async def complete(self, messages: list[dict[str, str]], schema: dict[str, Any],
                       tools: list[dict[str, Any]] | None, tier: Tier,
                       timeout_s: float | None = None, prefer_fallback: bool = False) -> dict[str, Any]:
        """Return the parsed JSON object. `timeout_s` is the stage budget: adapters may retry or
        fall back to another model inside it. `prefer_fallback` asks the adapter to skip the
        primary model (it already failed this turn) and use its fallback, if it has one.
        Adapters may add "_model" (the model that answered)."""
        ...


Responder = Callable[[list[dict[str, str]], dict[str, Any]], dict[str, Any]]


class ScriptedProvider:
    """Returns queued responses per tier, or computes them with a responder function.
    A queued Exception instance is raised; a queued float is a delay in seconds."""

    def __init__(self, fast: list[Any] | Responder | None = None,
                 reasoning: list[Any] | Responder | None = None) -> None:
        self._src = {Tier.FAST: fast, Tier.REASONING: reasoning}
        self._queues = {t: deque(v) for t, v in self._src.items() if isinstance(v, list)}
        self.model_ids = {Tier.FAST: "scripted-fast", Tier.REASONING: "scripted-reasoning"}
        self.calls: list[tuple[Tier, list[dict[str, str]]]] = []
        self.prefer_fallback: list[bool] = []     # one entry per call, in order

    async def complete(self, messages, schema, tools, tier, timeout_s=None, prefer_fallback=False):
        self.calls.append((tier, messages))
        self.prefer_fallback.append(prefer_fallback)
        t0, outcome = time.monotonic(), "error"
        try:
            result = await self._next(messages, schema, tier)
            outcome = "ok"
            return result
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            record_attempt(tier, self.model_ids[tier], 1, outcome, time.monotonic() - t0)

    async def _next(self, messages, schema, tier):
        src = self._src.get(tier)
        if callable(src):
            return src(messages, schema)
        q = self._queues.get(tier)
        if not q:
            raise ProviderError(f"no scripted response left for {tier.value}")
        item = q.popleft()
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            await asyncio.sleep(item)
            item = q.popleft()
        if isinstance(item, Exception):
            raise item
        return item
