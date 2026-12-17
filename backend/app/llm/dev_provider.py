"""A no-network provider for local development: it extracts nothing and composes a reply
that only restates the rules engine's decisions. Swap in a real adapter for the pilot."""
from __future__ import annotations

import json
from typing import Any

from .provider import ScriptedProvider


def _extract(messages, schema) -> dict[str, Any]:
    return {"intents": ["general"], "facts": [], "safety_assessment": {"level": "none", "negated": False, "subject": "self"}}


def _compose(messages, schema) -> dict[str, Any]:
    pkt = json.loads(messages[-1]["content"])["context_packet"]
    decisions = [{"domain": d["domain"], "decision": d["decision"], "reason_codes": d["reason_codes"]}
                 for d in pkt["decisions"]]
    q = pkt["pending_clarifications"][0] if pkt["pending_clarifications"] else None
    return {"message_markdown": "(dev provider) Decisions: " + ", ".join(
                f"{d['domain']} {d['decision']}" for d in decisions) if decisions else "(dev provider) Noted.",
            "decisions": decisions, "recommendations": [], "claims": [], "question": q,
            "next_action": {"label": "Open today's plan", "type": "open_dashboard"}}


def dev_provider() -> ScriptedProvider:
    return ScriptedProvider(fast=_extract, reasoning=_compose)
