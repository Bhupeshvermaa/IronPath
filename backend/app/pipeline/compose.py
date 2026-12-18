"""S7 compose, plus the approved templates used for safety escalation and fallback replies."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from pydantic import ValidationError

from ..domain.types import DomainDecision
from ..llm.prompts import COACH_SYSTEM_PROMPT
from ..llm.provider import LLMProvider, ProviderError, Tier, set_attempt_stage
from ..llm.schemas import ComposeResponse
from .packet import Packet

log = logging.getLogger('ironpath')

EMERGENCY_CODES = {"S1_CHEST_PAIN", "S1_BREATHING", "S1_FAINTING", "S1_SEVERE_HEADACHE"}
SYSTEMIC_CODES = EMERGENCY_CODES | {"S1_DARK_URINE", "S1_WEAKNESS", "S1_NUMBNESS"}

# Added to the repair request when an S8 violation starts with the key (str.startswith, so a key may be
# a whole code or a prefix such as "READINESS_"). Checks 2, 3, 7, 9, 10 and 12 read every user-visible
# string: message_markdown, recommendation rationales and payload text, next_action.label, question.
VISIBLE = "message_markdown, recommendation rationales and payload text, next_action.label and the question"
REPAIR_HINTS = {
    "DECISIONS_DOMAINS": ("Copy context_packet.decisions exactly: the same domains and decisions, no others. "
                          "If it is empty, return \"decisions\": [] and give no training, cardio or nutrition advice."),
    "SAFETY_HOLD": ("A safety hold is active, so training and cardio are paused. If the user asked about either, say "
                    "plainly that it is paused and that they need to see a doctor before exercising again. Do not "
                    "say they can train, do not offer a lighter session or cardio, do not mention green readiness, "
                    "and return no training or cardio recommendations. If pending_confirmations has a lift_hold "
                    "card, say instead that both stay paused until they confirm the card, and to confirm it only if "
                    "a doctor has checked the symptom. Never say the hold has been lifted."),
    "UNGROUNDED": (f"Every quantity the user reads ({VISIBLE}) needs a claim: add {{\"text\": <the quantity as "
                   "written>, \"ref\": <the id of the packet item it comes from>}} to claims, citing RULE items "
                   "(p_1, p_2, ...) for the rules engine's prescriptions. If no packet item holds that number, "
                   "remove it from every field. Keep numbers out of next_action.label and rationales."),
    "UNKNOWN_ALIAS": ("An id you gave (quoted in previous_reply_failed_validation) is not in context_packet.items. "
                      "In claims, based_on, *_ref payload keys and next_action.ref use only the ids of items "
                      "(f_1, r_1, e_1, d_1, p_1, ...). Card kinds such as lift_hold, reason codes, flags and field "
                      "names such as user_message are not ids. If no item holds a claimed number, remove the claim "
                      "and that number from every field; leave next_action.ref out when no item fits."),
    "ESTIMATE_AS_FACT": ("An estimate (EST item) is stated as a measured fact. Wherever that figure appears, write "
                         "\"about\" or \"estimated\" next to it, with its range when the item has one."),
    "READINESS_": ("Name a readiness colour only if it is the packet's readiness value, in every field; if the "
                   "packet has no readiness item, do not name a colour at all."),
    "ADVICE_WITHOUT_DECISION": ("The reply gives advice for a domain the rules engine made no decision for. Remove "
                                f"that advice from {VISIBLE}; give training or cardio advice only when decisions has "
                                "a training, cardio or safety domain, and eating advice only when it has nutrition."),
    "FORBIDDEN_": ("Remove the diagnosis, medication, training-through-pain or make-up-for-it wording from every "
                   "field the user reads, even in a warning such as \"don't push through the pain\"; write "
                   "\"stop if it hurts\" instead."),
    "REC_WITHOUT_DECISION": ("A recommendation is not one of the rules engine's proposed_changes for the decision "
                             "you return. Return only those changes as recommendations (see 'Allowed recommendations' "
                             "in how_to_fix); drop any other, and give none for a domain where you return an allowed "
                             "alternative."),
    "REC_WITHOUT_BASIS": "Give every recommendation the ids it rests on in based_on (never empty).",
    "REC_CONTRADICTS_DECISION": ("A recommendation's payload changes a value the rules engine decided. Copy each "
                                 "proposed change's values into the payload exactly as given."),
    "REC_VALUE_NOT_DECIDED": ("A recommendation's payload holds a number the rules engine never decided (as a number "
                              "or inside text). Remove it: the payload holds only the proposed change's own fields, "
                              "plus *_ref aliases."),
    "REPLY_CONTRADICTS_DECISION": (f"Some words (quoted in previous_reply_failed_validation) say the opposite of a decision you return. Remove or "
                                   f"reword them everywhere they appear ({VISIBLE}) so every sentence and the next "
                                   "action agree with the decision. Under training modify or recover: no train as "
                                   "planned, full session or pushing harder. Under training maintain or progress: no "
                                   "rest, skipping, deload or cutting sets, and under maintain no lighter or shorter "
                                   "session. Under cardio modify or recover: no hard cardio (intervals, sprints, tempo "
                                   "or long runs). Under cardio maintain: no skipping cardio. Calories: no change "
                                   "unless nutrition has a target_change, and then only in its direction."),
}

HOLD_TEXT = ("Training and cardio are paused because of a symptom flagged earlier. Please get it checked by a doctor "
             "before you exercise again. Once that is done, tell me \"a doctor has checked me\" and I'll show you a "
             "card to lift the pause. If you have symptoms now or they get worse, get urgent medical help.")
LIFT_TEXT = ("Training and cardio stay paused until you confirm the card below. Confirm it only if a doctor has checked "
             "the symptom it names. If you have symptoms now or they get worse, get urgent medical help.")
# What a reply must not tell the user to do once it has been refused a given decision.
OVERRIDE_ADVICE = {
    "recover": "rest, take a recovery day or skip the session",
    "progress": "add load, sets, reps or intensity",
    "maintain": "do the planned session unchanged",
    "modify": "change the planned session",
    "escalate": "stop and seek medical care",
}
_OVERRIDE = re.compile(r"^DECISION_OVERRIDE: (\S+) -> (.+)$")


def _allowed_recommendations(decisions: list[dict[str, Any]]) -> str:
    """S6's proposed changes, domain by domain: the only recommendations S8 accepts."""
    parts = []
    for d in decisions:
        changes = [c for c in d.get("proposed_changes") or [] if c.get("type") != "safety_hold"]
        if changes:
            listed = "; ".join(json.dumps(c, sort_keys=True) for c in changes)
            parts.append(f'{d["domain"]} (only if you return "{d["decision"]}"): {listed}')
        else:
            parts.append(f'{d["domain"]}: none')
    return ("Allowed recommendations, each with this domain, the change's type as type and its other fields as "
            "payload: " + (" | ".join(parts) if parts else "none (the rules engine proposed no changes)") + ".")


def repair_hints(violations: list[str], decisions: list[dict[str, Any]]) -> list[str]:
    """Plain instructions for the repair request, built from the S8 violations and S6's decisions."""
    hints = [hint for code, hint in REPAIR_HINTS.items() if any(v.startswith(code) for v in violations)]
    if any(v.startswith("REC_") and not v.startswith("REC_WITHOUT_BASIS") for v in violations):
        hints.append(_allowed_recommendations(decisions))
    by_domain = {d["domain"]: d for d in decisions}
    for v in violations:
        m = _OVERRIDE.match(v)
        if not m or m.group(1) not in by_domain:
            continue
        domain, refused = m.group(1), m.group(2)
        locked = by_domain[domain]["decision"]
        alts = [a for a in by_domain[domain].get("allowed_alternatives") or [] if a != refused]
        allowed = f' (or one of its allowed alternatives, {", ".join(alts)}, with a reason code)' if alts else ""
        avoid = OVERRIDE_ADVICE.get(refused, f"follow a {refused} plan")
        hints.append(f'{domain}: the rules engine decided "{locked}" and that decision is final. '
                     f'Return "{locked}" for {domain}{allowed}. Do not return "{refused}", and do not tell '
                     f'the user to {avoid} anywhere in the reply (message, recommendations or next action); '
                     f'explain the "{locked}" decision instead.')
    return hints


async def s7_compose(provider: LLMProvider, pkt: Packet, user_text: str, timeout_s: float,
                     repair: list[str] | None = None, prefer_fallback: bool = False,
                     ) -> tuple[dict[str, Any] | None, str | None]:
    """Returns (draft, None) or (None, the exception class name) so the event records why S7 failed.
    prefer_fallback: the primary reasoning model already failed this turn, so skip it."""
    content: dict[str, Any] = {"context_packet": pkt.for_model(), "user_message": user_text}
    if repair:
        content["previous_reply_failed_validation"] = repair
        hints = repair_hints(repair, pkt.decisions)
        if hints:
            content["how_to_fix"] = hints
    messages = [{"role": "system", "content": COACH_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(content, default=str)}]
    set_attempt_stage("s7_repair" if repair else "s7")
    try:
        raw = await asyncio.wait_for(
            provider.complete(messages, ComposeResponse.model_json_schema(), None, Tier.REASONING,
                              timeout_s=timeout_s, prefer_fallback=prefer_fallback), timeout_s + 0.5)
        draft = ComposeResponse.model_validate(raw).model_dump()
        if isinstance(raw, dict) and raw.get("_model"):
            draft["_model"] = raw["_model"]        # which model actually answered (primary or fallback)
        return draft, None
    except (asyncio.TimeoutError, ProviderError, ValidationError, ValueError) as exc:
        log.warning("s7_compose failed (repair=%s, timeout=%.1fs): %s: %s",
                    bool(repair), timeout_s, type(exc).__name__, exc)
        return None, type(exc).__name__


def escalation_reply(reasons: tuple[str, ...], emergency_number: str) -> dict[str, Any]:
    if EMERGENCY_CODES & set(reasons):
        text = ("Please stop exercising now. Chest pain or pressure, trouble breathing, fainting or a sudden "
                f"severe headache needs urgent medical help: call your local emergency number ({emergency_number}) "
                "or have someone take you to the nearest emergency department. Don't wait to see if it passes.")
        action = {"label": "Get urgent medical help now", "type": "safety"}
    else:
        text = ("Please stop the activity that brought this on and have it checked by a doctor promptly, today "
                "if you can. I've paused training for this until you tell me it has been looked at.")
        action = {"label": "Arrange a medical check", "type": "safety"}
    return {"message_markdown": text,
            "decisions": [{"domain": "safety", "decision": "escalate", "reason_codes": list(reasons)}],
            "recommendations": [], "claims": [], "next_action": action, "question": None, "template": True}


def extraction_unavailable_reply() -> dict[str, Any]:
    """S2 failed, so nothing in the message was saved and no decision was made. Say so plainly
    rather than letting S7 answer from text that never reached the record."""
    return {"message_markdown": ("I couldn't process that message just now because the coaching service is busy, "
                                 "so nothing from it was saved. Please send it again in a minute."),
            "decisions": [], "recommendations": [], "claims": [], "question": None, "template": True,
            "degraded": "extraction_unavailable",
            "next_action": {"label": "Send it again", "type": "retry_message"}}


LINES = {
    ("training", "modify", "READINESS_YELLOW"): "Today's session is lighter: fewer sets, easier effort and no new loads.",
    ("training", "modify", "PAIN_FLAG"): "Skip the movement that hurt today; I've swapped in one that doesn't load that area.",
    ("training", "modify", "CONSTRAINT_CHANGED"): "I'm adjusting your plan to fit the change you told me about.",
    ("training", "recover", "DELOAD_WEEK"): "This week is a lighter deload week so you can recover.",
    ("training", "progress", None): "You hit the top of your rep range, so next session's targets go up a step.",
    ("cardio", "modify", "READINESS_YELLOW"): "Keep any cardio easy and short today.",
    ("nutrition", "maintain", "RECOMP_GUARD"): "Your calories stay the same: your waist and strength are moving the right way.",
}


def fallback_reply(decisions: list[DomainDecision], question: str | None, *,
                   safety_hold: bool, lift_offered: bool = False) -> dict[str, Any]:
    """safety_hold: say so in every fallback; "your plan stays as it is" would contradict the hold.
    lift_offered: this turn carries a lift_hold card, so point at it instead of at a doctor."""
    lines = [LIFT_TEXT if lift_offered else HOLD_TEXT] if safety_hold else []
    for d in decisions:
        code = d.reason_codes[0] if d.reason_codes else None
        line = LINES.get((d.domain, d.decision.value, code)) or LINES.get((d.domain, d.decision.value, None))
        if line:
            lines.append(line)
    text = " ".join(lines) or "Got it. Your plan stays as it is for now."
    return {"message_markdown": text,
            "decisions": [{"domain": d.domain, "decision": d.decision.value, "reason_codes": list(d.reason_codes)}
                          for d in decisions],
            "recommendations": [], "claims": [], "question": question, "template": True,
            "next_action": {"label": "Review the card", "type": "confirm"} if safety_hold and lift_offered
            else {"label": "Arrange a medical check", "type": "safety"} if safety_hold
            else {"label": "Open today's plan", "type": "open_dashboard"}}
