"""Google Gemini adapter implementing LLMProvider (spec §1A model routing).

Resilience inside one stage budget (`timeout_s`):
  1. Primary model. A fast transient error (429, 500, 503, 504, dropped connection) gets one
     retry after a short jittered pause, while budget remains.
  2. Fallback model for the tier, if configured (GEMINI_FAST_FALLBACK_MODEL,
     GEMINI_REASONING_FALLBACK_MODEL). The primary gets a share of the budget so the fallback
     still has time: 60% on the fast tier and 75% on the reasoning tier by default
     (GEMINI_FAST_PRIMARY_SHARE, GEMINI_REASONING_PRIMARY_SHARE). A primary timeout or unusable
     output moves straight to the fallback.
  3. With prefer_fallback=True (the primary already failed earlier this turn), the fallback is
     called directly with the whole budget and the same one-retry rule.
  4. A 429 that says when to come back (RetryInfo retryDelay) is retried only if that wait is short
     and fits the budget. Otherwise (a daily or per-minute quota used up) the model rests until the
     delay passes: the call moves on to the fallback, and later calls skip that model (attempt
     outcome "cooldown") without spending a request. A per-day quota with no delay rests 10 min.
Permanent errors (400, 401, 403, 404) are raised at once. The SDK's own retries stay off, so
every attempt is visible in the log and bounded by our budget.

Every attempt, successful or not, is logged (INFO on success, WARNING on failure) and added to the
turn's attempt list, which S9 stores in coaching_events.validator_result.attempts.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from .provider import ProviderError, Tier, record_attempt

log = logging.getLogger("ironpath")

RETRYABLE_CODES = {429, 500, 503, 504}
DEFAULT_PRIMARY_SHARE = {Tier.FAST: 0.6, Tier.REASONING: 0.75}
SHARE_ENV = {Tier.FAST: "GEMINI_FAST_PRIMARY_SHARE", Tier.REASONING: "GEMINI_REASONING_PRIMARY_SHARE"}
MIN_ATTEMPT_S = 1.0
RETRY_DELAY_S = 0.6
MAX_RETRY_WAIT_S = 2.0          # wait out a 429's retryDelay only up to this
PER_DAY_REST_S = 600.0          # rest for a per-day quota 429 that gives no retryDelay
MAX_REST_S = 86400.0


class _RetrySame(Exception):
    """Transient: worth one more try on the same model. retry_after: the server's retryDelay, if any."""

    def __init__(self, msg: str, retry_after: float | None = None) -> None:
        super().__init__(msg)
        self.retry_after = retry_after


def _quota_wait(exc: genai_errors.APIError) -> float | None:
    """How long a 429 asks us to wait: its RetryInfo retryDelay, else PER_DAY_REST_S for a per-day
    quota (or the longer of the two when both are given), else None (no hint: the ordinary one retry
    applies). Reads only the error's details."""
    body = exc.details.get("error", exc.details) if isinstance(exc.details, dict) else {}
    details = body.get("details") if isinstance(body, dict) else None
    per_day, delay = False, None
    for d in details if isinstance(details, list) else []:
        if not isinstance(d, dict):
            continue
        kind = str(d.get("@type", ""))
        if kind.endswith("RetryInfo"):
            m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)s\s*", str(d.get("retryDelay", "")))
            if m:
                delay = float(m.group(1))
        elif kind.endswith("QuotaFailure"):
            per_day |= any("PerDay" in str(v.get("quotaId", "")) for v in d.get("violations") or []
                           if isinstance(v, dict))
    if per_day:                     # a used-up daily quota: never retry, rest at least PER_DAY_REST_S
        delay = max(delay or 0.0, PER_DAY_REST_S)
    return None if delay is None else min(delay, MAX_REST_S)


class _MoveOn(Exception):
    """This model can't answer in time or usably: go to the fallback, if any."""


class GeminiProvider:
    """Two-tier Gemini adapter: fast tier for S2 extraction, reasoning tier for S7."""

    def __init__(
        self,
        api_key: str | None = None,
        fast_model: str | None = None,
        reasoning_model: str | None = None,
        reasoning_thinking_level: str | None = None,
        fast_fallback_model: str | None = None,
        reasoning_fallback_model: str | None = None,
        client: Any | None = None,
        primary_share: dict[Tier, float] | None = None,
    ) -> None:
        key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key and client is None:
            raise RuntimeError("GEMINI_API_KEY must be set when IRONPATH_LLM=gemini")

        self.model_ids: dict[Tier, str] = {
            Tier.FAST: fast_model or os.environ.get("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite"),
            Tier.REASONING: reasoning_model or os.environ.get("GEMINI_REASONING_MODEL", "gemini-4-hydrogen"),
        }
        self.fallback_ids: dict[Tier, str | None] = {
            Tier.FAST: fast_fallback_model or os.environ.get("GEMINI_FAST_FALLBACK_MODEL") or None,
            Tier.REASONING: reasoning_fallback_model or os.environ.get("GEMINI_REASONING_FALLBACK_MODEL") or None,
        }
        self._reasoning_thinking_level = (
            reasoning_thinking_level
            if reasoning_thinking_level is not None
            else os.environ.get("GEMINI_REASONING_THINKING_LEVEL", "low")
        )
        self.primary_share: dict[Tier, float] = {}
        for tier in Tier:
            share = (primary_share or {}).get(tier)
            if share is None:
                share = float(os.environ.get(SHARE_ENV[tier], DEFAULT_PRIMARY_SHARE[tier]))
            if not 0.1 <= share <= 0.95:
                raise RuntimeError(f"{SHARE_ENV[tier]} must be between 0.1 and 0.95 (got {share})")
            self.primary_share[tier] = share
        self._client = client or genai.Client(api_key=key)
        self._rest_until: dict[str, float] = {}     # model -> time.monotonic() when its quota is back

    # ---------- request building ----------

    @staticmethod
    def _contents(messages: list[dict[str, str]]) -> tuple[list[str], list[types.Content]]:
        system_parts: list[str] = []
        contents: list[types.Content] = []
        for msg in messages:
            role = msg.get("role", "user")
            text = msg.get("content", "")
            if role == "system":
                system_parts.append(text)
            else:
                contents.append(types.Content(role="model" if role == "assistant" else "user",
                                              parts=[types.Part.from_text(text=text)]))
        if not contents:
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text="Proceed.")]))
        return system_parts, contents

    def _config(self, model: str, tier: Tier, schema: dict[str, Any], system_parts: list[str]) -> types.GenerateContentConfig:
        kw: dict[str, Any] = {"response_mime_type": "application/json", "response_json_schema": schema}
        if system_parts:
            kw["system_instruction"] = "\n\n".join(system_parts)
        is_primary = model == self.model_ids[tier]
        if (tier == Tier.REASONING and is_primary and self._reasoning_thinking_level
                and model.startswith(("gemini-4", "gemini-3"))):
            kw["thinking_config"] = types.ThinkingConfig(thinking_level=self._reasoning_thinking_level)
        return types.GenerateContentConfig(**kw)

    # ---------- one attempt ----------

    async def _attempt(self, model: str, tier: Tier, schema: dict[str, Any], system_parts: list[str],
                       contents: list[types.Content], budget_s: float | None, try_no: int) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        t0 = loop.time()

        def done(outcome: str) -> float:
            elapsed = loop.time() - t0
            record_attempt(tier, model, try_no, outcome, elapsed)
            return elapsed

        try:
            response = await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=model, contents=contents, config=self._config(model, tier, schema, system_parts)),
                budget_s)
        except asyncio.TimeoutError as exc:
            log.warning("gemini %s try %d timed out after %.1fs", model, try_no, done("timeout"))
            raise _MoveOn(f"{model} timed out") from exc
        except asyncio.CancelledError:
            done("cancelled")                      # the stage's outer timeout fired mid-request
            raise
        except genai_errors.APIError as exc:
            log.warning("gemini %s try %d error %s after %.1fs", model, try_no, exc.code, done(str(exc.code)))
            if exc.code in RETRYABLE_CODES:
                wait = _quota_wait(exc) if exc.code == 429 else None
                raise _RetrySame(f"{model} {exc.code} {exc.status}", wait) from exc
            raise ProviderError(f"gemini API error ({model}): {exc}") from exc
        except httpx.TransportError as exc:
            log.warning("gemini %s try %d transport error after %.1fs: %s",
                        model, try_no, done("transport"), type(exc).__name__)
            raise _RetrySame(f"{model} {type(exc).__name__}") from exc
        except Exception as exc:
            log.warning("gemini %s try %d failed after %.1fs: %s", model, try_no, done("error"), type(exc).__name__)
            raise ProviderError(f"gemini request failed ({model}): {exc}") from exc

        raw = (response.text or "").strip()
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = None
        if not isinstance(parsed, dict):
            log.warning("gemini %s try %d returned unusable output (%d chars) after %.1fs",
                        model, try_no, len(raw), done("unusable"))
            raise _MoveOn(f"{model} returned unusable output")
        log.info("gemini %s try %d ok after %.1fs", model, try_no, done("ok"))
        parsed["_model"] = model
        return parsed

    # ---------- quota rests ----------

    def _resting(self, model: str) -> float:
        """Seconds until a model whose quota ran out may be called again (0 when it may)."""
        left = self._rest_until.get(model, 0.0) - time.monotonic()
        if left <= 0:
            self._rest_until.pop(model, None)
            return 0.0
        return left

    def _rest(self, model: str, seconds: float) -> None:
        self._rest_until[model] = max(self._rest_until.get(model, 0.0), time.monotonic() + seconds)
        log.warning("gemini %s quota used up: not calling it for %.0fs", model, seconds)

    # ---------- retry and fallback inside the stage budget ----------

    async def complete(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        tools: list[dict[str, Any]] | None,
        tier: Tier,
        timeout_s: float | None = None,
        prefer_fallback: bool = False,
    ) -> dict[str, Any]:
        system_parts, contents = self._contents(messages)
        primary, fallback = self.model_ids[tier], self.fallback_ids.get(tier)
        loop = asyncio.get_running_loop()
        start = loop.time()

        def remaining(share: float) -> float | None:
            return None if timeout_s is None else start + timeout_s * share - loop.time()

        has_fallback = bool(fallback) and fallback != primary
        resting = self._resting(primary) if has_fallback else 0.0
        if resting:                 # treated like a primary that failed earlier: the fallback gets it all
            record_attempt(tier, primary, 1, "cooldown", 0.0)
            log.info("gemini %s: %s resting for %.0fs more (quota), calling %s directly",
                     tier.value, primary, resting, fallback)
            phases = [(fallback, 1.0, 2)]
        elif prefer_fallback and has_fallback:
            log.info("gemini %s: skipping %s (failed earlier this turn), calling %s directly",
                     tier.value, primary, fallback)
            phases = [(fallback, 1.0, 2)]
        else:
            phases = [(primary, self.primary_share[tier] if has_fallback else 1.0, 2)]
            if has_fallback:
                phases.append((fallback, 1.0, 1))

        last: Exception | None = None
        rested_now = False          # the primary ran out of quota during this call
        for model, share, tries in phases:
            if rested_now:
                tries = 2           # as if called directly: the fallback gets its one retry
            resting = self._resting(model)
            if resting:
                record_attempt(tier, model, 1, "cooldown", 0.0)
                log.info("gemini %s resting for %.0fs more (quota), skipped", model, resting)
                last = _MoveOn(f"{model} quota used up")
                continue
            for attempt in range(tries):
                left = remaining(share)
                if left is not None and left < MIN_ATTEMPT_S:
                    break
                try:
                    return await self._attempt(model, tier, schema, system_parts, contents, left, attempt + 1)
                except _RetrySame as exc:
                    last = exc
                    pause = RETRY_DELAY_S + random.uniform(0, 0.3)
                    if exc.retry_after is not None:
                        left = remaining(share)
                        if exc.retry_after > MAX_RETRY_WAIT_S or (
                                left is not None and left - exc.retry_after < MIN_ATTEMPT_S):
                            self._rest(model, exc.retry_after)
                            rested_now = model == primary
                            break
                        pause = max(pause, exc.retry_after)
                    if attempt + 1 < tries:
                        left = remaining(share)
                        if left is not None and left - pause < MIN_ATTEMPT_S:
                            break
                        await asyncio.sleep(pause)
                except _MoveOn as exc:
                    last = exc
                    break
        raise ProviderError(f"gemini {tier.value}: no model answered within budget ({last})")

    async def aclose(self) -> None:
        await self._client.aio.aclose()
        self._client.close()


def gemini_provider(primary_share: dict[Tier, float] | None = None) -> GeminiProvider:
    return GeminiProvider(primary_share=primary_share)
