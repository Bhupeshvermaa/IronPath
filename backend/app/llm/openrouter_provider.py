"""OpenRouter adapter implementing LLMProvider (spec §1A model routing), IRONPATH_LLM=openrouter.

Same contract and the same resilience as the Gemini adapter (gemini_provider.py), so the pipeline
cannot tell them apart:
  1. Primary model; a transient error (408, 429, 5xx, a dropped connection) gets one retry while
     its share of the stage budget lasts.
  2. Fallback model for the tier, if set. A timeout or unusable output moves straight to it.
  3. prefer_fallback=True calls the fallback directly with the whole budget.
  4. A 429 that says when to come back is retried only if that is soon and fits the budget;
     otherwise the model rests (later calls skip it, outcome "cooldown"). OpenRouter's daily cap on
     free models rests the model until its reset time, or 10 min when none is given.
A 404 (no provider offers this model under our settings) moves straight to the fallback.
Other permanent errors (400, 401, 402, 403) are raised at once.

Data policy: OPENROUTER_DATA_COLLECTION=deny (the default) asks OpenRouter to use only providers
that neither keep nor train on prompts. Free endpoints such as NVIDIA's log prompts, so they need
=allow, and then only made-up test people may be used: never real testers' health text. Production
refuses =allow.

The API key is sent in the Authorization header only. It is never logged or put in an error.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from typing import Any

import httpx

from ..config import environment_name

from .provider import ProviderError, Tier, record_attempt

log = logging.getLogger("ironpath")

BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl:free"
RETRYABLE_CODES = {408, 429, 500, 502, 503, 504, 524, 529}
DEFAULT_PRIMARY_SHARE = {Tier.FAST: 0.6, Tier.REASONING: 0.75}
MIN_ATTEMPT_S = 1.0
RETRY_DELAY_S = 0.6
MAX_RETRY_WAIT_S = 2.0          # wait out a 429's delay only up to this
# The stage budget bounds every attempt; httpx's own default (5 s) would cut slow replies off before it.
HTTP_TIMEOUT = httpx.Timeout(120.0, connect=5.0)
PER_DAY_REST_S = 600.0          # rest for a daily cap that gives no reset time
MAX_REST_S = 86400.0
EFFORTS = {"off", "minimal", "low", "medium", "high"}


class _RetrySame(Exception):
    def __init__(self, msg: str, retry_after: float | None = None) -> None:
        super().__init__(msg)
        self.retry_after = retry_after


class _MoveOn(Exception):
    """This model can't answer in time or usably: go to the fallback, if any."""


def _error_message(body: Any) -> str:
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("message", ""))[:300]
    return ""


def _quota_wait(headers: httpx.Headers, message: str, now: float | None = None) -> float | None:
    """How long a 429 asks us to wait: Retry-After (seconds), else X-RateLimit-Reset (epoch ms).
    A daily cap ("per-day" in the message) rests at least PER_DAY_REST_S. None: no hint."""
    delay: float | None = None
    try:
        if headers.get("retry-after"):
            delay = max(0.0, float(headers["retry-after"]))
        elif headers.get("x-ratelimit-reset"):
            delay = max(0.0, float(headers["x-ratelimit-reset"]) / 1000 - (now if now is not None else time.time()))
    except ValueError:
        delay = None
    if "per-day" in message.lower() or "per day" in message.lower():
        delay = max(delay or 0.0, PER_DAY_REST_S)
    return None if delay is None else min(delay, MAX_REST_S)


def _parse(content: Any) -> dict[str, Any] | None:
    """The reply's JSON object; tolerates a ```json fence or words around the object."""
    if isinstance(content, list):          # some providers return content parts
        content = "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    if not isinstance(content, str):
        return None
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    for candidate in (text, text[text.find("{"): text.rfind("}") + 1] if "{" in text else ""):
        try:
            parsed = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


class OpenRouterProvider:
    """Two-tier OpenRouter adapter: fast tier for S2 extraction, reasoning tier for S7."""

    def __init__(
        self,
        api_key: str | None = None,
        fast_model: str | None = None,
        reasoning_model: str | None = None,
        fast_fallback_model: str | None = None,
        reasoning_fallback_model: str | None = None,
        fast_reasoning: str | None = None,
        reasoning_effort: str | None = None,
        data_collection: str | None = None,
        primary_share: dict[Tier, float] | None = None,
        client: httpx.AsyncClient | None = None,
        environment: str | None = None,
    ) -> None:
        self._key = api_key or os.environ.get("OPENROUTER_API_KEY", "")
        if not self._key:
            raise RuntimeError("OPENROUTER_API_KEY must be set when IRONPATH_LLM=openrouter")
        env = lambda name, default="": os.environ.get(name, default).strip()  # noqa: E731
        self.model_ids: dict[Tier, str] = {
            Tier.FAST: fast_model or env("OPENROUTER_FAST_MODEL") or DEFAULT_MODEL,
            Tier.REASONING: reasoning_model or env("OPENROUTER_REASONING_MODEL") or DEFAULT_MODEL,
        }
        self.fallback_ids: dict[Tier, str | None] = {
            Tier.FAST: fast_fallback_model or env("OPENROUTER_FAST_FALLBACK_MODEL") or None,
            Tier.REASONING: reasoning_fallback_model or env("OPENROUTER_REASONING_FALLBACK_MODEL") or None,
        }
        self.effort: dict[Tier, str] = {
            Tier.FAST: (fast_reasoning or env("OPENROUTER_FAST_REASONING", "off")).lower(),
            Tier.REASONING: (reasoning_effort or env("OPENROUTER_REASONING_EFFORT", "low")).lower(),
        }
        for tier, effort in self.effort.items():
            if effort not in EFFORTS:
                raise RuntimeError(f"OpenRouter reasoning setting for {tier.value} must be one of {sorted(EFFORTS)} (got {effort})")
        self.data_collection = (data_collection or env("OPENROUTER_DATA_COLLECTION", "deny")).lower()
        if self.data_collection not in ("deny", "allow"):
            raise RuntimeError(f"OPENROUTER_DATA_COLLECTION must be deny or allow (got {self.data_collection})")
        if self.data_collection == "allow" and environment_name(environment) == "production":
            raise RuntimeError("OPENROUTER_DATA_COLLECTION=allow is refused in production: those providers may keep "
                               "or train on users' health text")
        self.primary_share: dict[Tier, float] = {}
        for tier in Tier:
            share = (primary_share or {}).get(tier, DEFAULT_PRIMARY_SHARE[tier])
            if not 0.1 <= share <= 0.95:
                raise RuntimeError(f"primary share for {tier.value} must be between 0.1 and 0.95 (got {share})")
            self.primary_share[tier] = share
        self._client = client or httpx.AsyncClient(base_url=env("OPENROUTER_BASE_URL") or BASE_URL, timeout=HTTP_TIMEOUT)
        self._rest_until: dict[str, float] = {}

    # ---------- request ----------

    def _body(self, model: str, tier: Tier, schema: dict[str, Any], messages: list[dict[str, str]]) -> dict[str, Any]:
        msgs = [{"role": m.get("role", "user"), "content": m.get("content", "")} for m in messages]
        if not any(m["role"] != "system" for m in msgs):
            msgs.append({"role": "user", "content": "Proceed."})
        body: dict[str, Any] = {
            "model": model,
            "messages": msgs,
            # strict mode would reject the open `payload` objects in schemas.py; the schema still guides the
            # output and S8 and the pipeline's own parsing check what comes back
            "response_format": {"type": "json_schema", "json_schema": {"name": "reply", "strict": False, "schema": schema}},
            "provider": {"require_parameters": True, "data_collection": self.data_collection},
        }
        if model == self.model_ids[tier]:       # like Gemini's thinking level: the primary only
            effort = self.effort[tier]
            body["reasoning"] = {"enabled": False} if effort == "off" else {"effort": effort, "exclude": True}
        return body

    # ---------- one attempt ----------

    async def _attempt(self, model: str, tier: Tier, schema: dict[str, Any], messages: list[dict[str, str]],
                       budget_s: float | None, try_no: int) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        t0 = loop.time()

        def done(outcome: str) -> float:
            elapsed = loop.time() - t0
            record_attempt(tier, model, try_no, outcome, elapsed)
            return elapsed

        try:
            response = await asyncio.wait_for(self._client.post(
                "/chat/completions", json=self._body(model, tier, schema, messages),
                headers={"Authorization": f"Bearer {self._key}", "X-Title": "Iron Path"}), budget_s)
        except asyncio.TimeoutError as exc:
            log.warning("openrouter %s try %d timed out after %.1fs", model, try_no, done("timeout"))
            raise _MoveOn(f"{model} timed out") from exc
        except asyncio.CancelledError:
            done("cancelled")
            raise
        except httpx.RequestError as exc:        # dropped, timed out, or a body that cannot be decoded
            log.warning("openrouter %s try %d transport error after %.1fs: %s", model, try_no, done("transport"), type(exc).__name__)
            raise _RetrySame(f"{model} {type(exc).__name__}") from exc

        try:
            body = response.json()
        except ValueError:
            body = None
        status = response.status_code
        # OpenRouter can also answer 200 with an error object (an upstream provider failed mid-request)
        if status == 200 and isinstance(body, dict) and isinstance(body.get("error"), dict):
            code = body["error"].get("code")
            status = code if isinstance(code, int) else 502
        if status != 200:
            message = _error_message(body)
            log.warning("openrouter %s try %d error %s after %.1fs: %s", model, try_no, status, done(str(status)), message)
            if status in RETRYABLE_CODES:
                raise _RetrySame(f"{model} {status}", _quota_wait(response.headers, message) if status == 429 else None)
            hint = ""
            if status == 404 and self.data_collection == "deny":
                hint = (" (no provider of this model meets OPENROUTER_DATA_COLLECTION=deny; free models need allow, "
                        "and then only made-up test people)")
            elif status == 402:
                hint = " (the OpenRouter account has a negative balance or no credits for a paid model)"
            text = f"openrouter error {status} ({model}): {message}{hint}"
            raise _MoveOn(text) if status == 404 else ProviderError(text)

        choices = body.get("choices") if isinstance(body, dict) else None
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        reply = choice.get("message")
        parsed = _parse(reply.get("content") if isinstance(reply, dict) else None)
        if parsed is None or choice.get("finish_reason") == "length":
            log.warning("openrouter %s try %d returned unusable output (finish %s) after %.1fs",
                        model, try_no, choice.get("finish_reason"), done("unusable"))
            raise _MoveOn(f"{model} returned unusable output")
        log.info("openrouter %s try %d ok after %.1fs", model, try_no, done("ok"))
        parsed["_model"] = model
        return parsed

    # ---------- quota rests ----------

    def _resting(self, model: str) -> float:
        left = self._rest_until.get(model, 0.0) - time.monotonic()
        if left <= 0:
            self._rest_until.pop(model, None)
            return 0.0
        return left

    def _rest(self, model: str, seconds: float) -> None:
        self._rest_until[model] = max(self._rest_until.get(model, 0.0), time.monotonic() + seconds)
        log.warning("openrouter %s rate limit reached: not calling it for %.0fs", model, seconds)

    # ---------- retry and fallback inside the stage budget (as in GeminiProvider.complete) ----------

    async def complete(self, messages: list[dict[str, str]], schema: dict[str, Any], tools: list[dict[str, Any]] | None,
                       tier: Tier, timeout_s: float | None = None, prefer_fallback: bool = False) -> dict[str, Any]:
        primary, fallback = self.model_ids[tier], self.fallback_ids.get(tier)
        loop = asyncio.get_running_loop()
        start = loop.time()

        def remaining(share: float) -> float | None:
            return None if timeout_s is None else start + timeout_s * share - loop.time()

        has_fallback = bool(fallback) and fallback != primary
        resting = self._resting(primary) if has_fallback else 0.0
        if resting:
            record_attempt(tier, primary, 1, "cooldown", 0.0)
            log.info("openrouter %s: %s resting for %.0fs more, calling %s directly", tier.value, primary, resting, fallback)
            phases = [(fallback, 1.0, 2)]
        elif prefer_fallback and has_fallback:
            log.info("openrouter %s: skipping %s (failed earlier this turn), calling %s directly", tier.value, primary, fallback)
            phases = [(fallback, 1.0, 2)]
        else:
            phases = [(primary, self.primary_share[tier] if has_fallback else 1.0, 2)]
            if has_fallback:
                phases.append((fallback, 1.0, 1))

        last: Exception | None = None
        rested_now = False
        for model, share, tries in phases:
            if rested_now:
                tries = 2
            resting = self._resting(model)
            if resting:
                record_attempt(tier, model, 1, "cooldown", 0.0)
                log.info("openrouter %s resting for %.0fs more, skipped", model, resting)
                last = _MoveOn(f"{model} rate limit reached")
                continue
            for attempt in range(tries):
                left = remaining(share)
                if left is not None and left < MIN_ATTEMPT_S:
                    break
                try:
                    return await self._attempt(model, tier, schema, messages, left, attempt + 1)
                except _RetrySame as exc:
                    last = exc
                    pause = RETRY_DELAY_S + random.uniform(0, 0.3)
                    if exc.retry_after is not None:
                        left = remaining(share)
                        if exc.retry_after > MAX_RETRY_WAIT_S or (left is not None and left - exc.retry_after < MIN_ATTEMPT_S):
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
        raise ProviderError(f"openrouter {tier.value}: no model answered within budget ({last})")

    async def aclose(self) -> None:
        await self._client.aclose()


def openrouter_provider(primary_share: dict[Tier, float] | None = None) -> OpenRouterProvider:
    return OpenRouterProvider(primary_share=primary_share)
