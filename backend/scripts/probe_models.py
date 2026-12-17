"""Probe candidate Gemini models with Iron Path's real structured-output schemas.

Usage (from backend/, venv active; backend/.env is loaded automatically):
    python scripts/probe_models.py                       # default candidates
    python scripts/probe_models.py gemini-2.5-flash ...  # your own list

For each model it sends one S2-style extraction and one S7-style compose request with the
app's JSON schemas, then prints latency and whether the reply parses into the app's pydantic
models. No thinking config is sent (that is how fallbacks are called). Prints no secrets.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config  # noqa: E402,F401  (loads backend/.env)
from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from app.llm.prompts import COACH_SYSTEM_PROMPT, EXTRACT_SYSTEM_PROMPT  # noqa: E402
from app.llm.schemas import ComposeResponse, Extraction  # noqa: E402

DEFAULT = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-3.1-flash-lite",
           "gemini-3.5-flash", "gemini-2.5-flash", "gemini-4-hydrogen"]

EXTRACT_MSG = json.dumps({"message": "Weighed 81.5 kg this morning before food and slept 4.5 hours.",
                          "recent_turns": [], "local_date": "2026-12-17", "timezone": "Asia/Kolkata", "s1_flags": []})
PACKET = {"context_packet": {
    "packet_version": "1.1", "user": {"age": 25, "experience": "beginner", "local_date": "2026-12-17"},
    "intents": ["recovery_check"], "safety": {"level": "none", "flags": [], "holds": []},
    "items": [{"id": "f_1", "kind": "FACT", "type": "recovery_log", "value": {"sleep_hours": 4.5}},
              {"id": "e_1", "kind": "EST", "type": "readiness", "value": "yellow"},
              {"id": "p_1", "kind": "RULE", "type": "session_modification", "domain": "training",
               "value": {"sets_change_pct": -40, "min_rir": 3}}],
    "decisions": [{"domain": "training", "decision": "modify", "allowed_alternatives": ["recover"],
                   "reason_codes": ["READINESS_YELLOW"], "proposed_changes": []}],
    "pending_clarifications": [], "pending_confirmations": [], "unknowns": [], "recent_turns": []},
    "user_message": "Slept 4.5 hours. Should I train today?"}


async def call(client, model, system, user, schema, model_cls):
    t0 = time.monotonic()
    try:
        r = await asyncio.wait_for(client.aio.models.generate_content(
            model=model, contents=user,
            config=types.GenerateContentConfig(system_instruction=system, response_mime_type="application/json",
                                               response_json_schema=schema)), 30)
        model_cls.model_validate(json.loads(r.text))
        return f"ok   {time.monotonic() - t0:5.1f}s"
    except Exception as e:  # report and keep going
        return f"FAIL {time.monotonic() - t0:5.1f}s {type(e).__name__}: {str(e)[:70]}"


async def main(models):
    client = genai.Client()
    print(f"{'model':28} {'S2 extract':40} S7 compose")
    for m in models:
        s2 = await call(client, m, EXTRACT_SYSTEM_PROMPT, EXTRACT_MSG, Extraction.model_json_schema(), Extraction)
        s7 = await call(client, m, COACH_SYSTEM_PROMPT, json.dumps(PACKET), ComposeResponse.model_json_schema(),
                        ComposeResponse)
        print(f"{m:28} {s2:40} {s7}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or DEFAULT))
