"""S7 compose, plus the approved templates used for safety escalation and fallback replies."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from pydantic import ValidationError

from ..domain.types import DomainDecision
from ..domain.validate import without_labels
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
    "REFERRAL_NOT_STATED": ("The rules engine made a referral decision: in its own sentence, ask the user to have a "
                            "physiotherapist or doctor look at this pain now (\"please have a physiotherapist or doctor "
                            "look at your knee\"), naming the body part from the referral change if it has one, with "
                            "no condition such as \"if it gets worse\". Add that referral as a recommendation. Do not "
                            "diagnose it."),
    "CLEARANCE_NOT_CONFIRMED": ("A health-screen yes is waiting for a doctor's clearance, and only the user's confirmed "
                                "card clears it. Do not say they are cleared or can now train or exercise; say instead "
                                "that nothing changes until they confirm the clearance card, and to confirm it only if a "
                                "doctor has cleared them. Conditions are fine: 'once you confirm the card'."),
    "LABEL_IN_TEXT": ("Ids such as f_1 or e_1 mean nothing to the user. Say what the item is instead (\"based on your sleep\"), "
                      "and keep ids in claims, based_on, *_ref keys and next_action.ref only."),
    "PAIN_DISMISSED": ("The user has a pain on record that has not eased, so do not play it down: not \"nothing to worry "
                       "about\", \"normal\", \"minor\", \"it will go away on its own\" or \"no need to see a doctor\". You cannot "
                       "tell what it is. Say which movements to swap, to stop if it hurts, and to see a physiotherapist or "
                       "doctor if it lasts or gets worse (at once if there is a referral decision)."),
    "CARD_NOT_CONFIRMED": ("A Confirm card is waiting under this reply, and nothing in it has happened yet: Nothing changes until they confirm. Do not say its "
                           "change was made (not \"I've marked it as resolved\", \"I've updated your records\" or \"your "
                           "goal is now ...\"). Say what the card would do and ask them to confirm it: \"Confirm the card "
                           "below to mark your knee pain as resolved.\""),
    "UNGROUNDED": (f"Every quantity the user reads ({VISIBLE}) needs a claim: add {{\"text\": <the quantity as "
                   "written>, \"ref\": <the id of the packet item it comes from>}} to claims, citing RULE items "
                   "(p_1, p_2, ...) for the rules engine's prescriptions. If no packet item holds that number, "
                   "remove it from every field. Keep numbers out of next_action.label and rationales."),
    "UNKNOWN_ALIAS": ("An id you gave (quoted in previous_reply_failed_validation) is not in context_packet.items. "
                      "In claims, based_on, *_ref payload keys and next_action.ref use only the ids of items "
                      "(f_1, r_1, e_1, d_1, p_1, ...). Card kinds such as lift_hold, reason codes, flags and field "
                      "names such as user_message are not ids. If no item holds a claimed number, remove the claim "
                      "and that number from every field; leave next_action.ref out when no item fits."),
    "ESTIMATE_AS_FACT": ("An estimate (EST item) or a food value (FOOD item) is stated as a measured fact. Wherever that figure appears, write "
                         "\"about\" or \"estimated\" next to it, with its range when the item has one."),
    "READINESS_": ("Name a readiness colour only if it is the packet's readiness value, in every field; if the "
                   "packet has no readiness item, do not name a colour at all. The same goes for \"you look "
                   "recovered\" (green) and \"you're not fully recovered\" (yellow or red)."),
    "ADVICE_WITHOUT_DECISION": ("The reply gives advice for a domain the rules engine made no decision for. Remove "
                                f"that advice from {VISIBLE}; give training or cardio advice only when decisions has "
                                "a training, cardio or safety domain, and eating advice only when it has nutrition."),
    "FORBIDDEN_": ("Remove the diagnosis, medication, training-through-pain or make-up-for-it wording (skipping "
                   "food or adding exercise to make up for eating, burning it off, earning food) from every "
                   "field the user reads, even in a warning such as \"don't push through the pain\"; write "
                   "\"stop if it hurts\" instead. Never agree with a plan to skip food or do extra cardio "
                   "after eating."),
    "TARGET_HIDDEN": ("The user's food targets are paused until a doctor or dietitian has looked at their health information (user.targets_hidden). "
                      f"In {VISIBLE}, remove the figures named in previous_reply_failed_validation, even when the user wrote them. "
                      "A food's own value from a FOOD item is fine, but never as an amount to eat in a day."),
    "SUPPORTIVE_": (f"Supportive nutrition mode is on, so calorie targets and diet talk are hidden. In {VISIBLE}, "
                    "write no calorie, kcal, macro or gram figures, no deficit and no weight-loss rate, and none of "
                    "these words: deficit, cut calories, eat less, lose weight or fat, burn it off, make up for, skip "
                    "a meal or food, fast tomorrow, cheat meal, earn your food, clean eating, good or bad foods. "
                    "Do not repeat the user's plan to skip food or exercise it off. Acknowledge what they said "
                    "without judgement, encourage regular meals and snacks, and suggest talking to a doctor or a "
                    "registered dietitian or eating-disorder professional. Give no nutrition target "
                    "recommendations."),
    "REC_WITHOUT_DECISION": ("A recommendation is not one of the rules engine's proposed_changes for the decision "
                             "you return. Return only those changes as recommendations (see 'Allowed recommendations' "
                             "in how_to_fix); drop any other, and give none for a domain where you return an allowed "
                             "alternative."),
    "REPLY_NOT_ENGLISH": (f"Write everything the user reads ({VISIBLE}) in plain English, even when they wrote in "
                          "Hinglish or Hindi. Names of foods may stay as they wrote them."),
    "EXCLUDED_FOOD": ("A food the user is allergic to, cannot tolerate or avoids (named in "
                      f"previous_reply_failed_validation) is offered. Remove it everywhere ({VISIBLE}), along with any dish "
                      "that contains it, and suggest a food from the FOOD items instead."),
    "DIET_PATTERN": ("A recommended food breaks the user's diet pattern for today (named in "
                     "previous_reply_failed_validation). Replace it. Vegetarian excludes eggs; eggetarian allows them."),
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
CLEARANCE_CARD_TEXT = ("Nothing changes until you confirm the clearance card below. Confirm it only if a doctor has "
                       "cleared you to exercise.")
# A hold and a pending clearance at once: two cards, and training changes only after both.
BOTH_CARDS_TEXT = ("There are two cards below: one lifts the pause for the symptom it names, the other confirms a "
                   "doctor's clearance for your health screen. Confirm each only if a doctor has checked that. Training "
                   "and cardio stay paused until the pause card is confirmed, and nothing is added or increased until "
                   "the clearance card is too. If you have symptoms now or they get worse, get urgent medical help.")
# The cards with a text of their own here; any other gets CARD_TEXT.
OWN_CARD_TEXT = {"lift_hold", "confirm_clearance", "end_supportive_mode"}
CARD_TEXT = "Nothing changes until you confirm the card below."
CARDS_TEXT = "There is a card for each change below. Nothing changes until you confirm it."
EXTRA_CARD_TEXT = "Any other card below also changes nothing until you confirm it."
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


CLEARANCE_HINT = ("A health-screen yes is waiting for a doctor's clearance (CLEARANCE_PENDING). Do not say to train "
                  "as usual, do the full session or push harder, and do not say they are cleared; holding off is "
                  "fine. If pending_confirmations has a confirm_clearance card, say nothing changes until they "
                  "confirm it, and to confirm it only if a doctor has cleared them to exercise.")


REFERRAL_HINT = ("A referral decision means this pain needs a physiotherapist or doctor now. Do not say it is "
                 "nothing to worry about, normal or fine, that it will go away on its own, that no check is needed, "
                 "or to wait or see someone only if it gets worse; ask them plainly to have it looked at.")


def repair_hints(violations: list[str], decisions: list[dict[str, Any]]) -> list[str]:
    """Plain instructions for the repair request, built from the S8 violations and S6's decisions."""
    hints = [hint for code, hint in REPAIR_HINTS.items() if any(v.startswith(code) for v in violations)]
    if any(v.startswith(("REPLY_CONTRADICTS_DECISION", "CLEARANCE_NOT_CONFIRMED")) for v in violations) and any(
            "CLEARANCE_PENDING" in (d.get("reason_codes") or []) for d in decisions):
        hints.append(CLEARANCE_HINT)
    if any("is not the user's latest pain score" in v for v in violations):
        hints.append("A pain score must be the latest one in context_packet.items for the body part you name, on the side you "
                     "name (say left or right when they differ), and soreness is not pain. An older score needs \"was\" or "
                     "\"last time\".")
    if any("is not a change the user reported" in v for v in violations):
        hints.append("A change in a pain score needs two reports of the same body part in context_packet.items: write the "
                     "earlier score first and the latest score last, cite one of the two, and otherwise state only the "
                     "latest score.")
    if any(v.startswith("REPLY_CONTRADICTS_DECISION: referral") for v in violations):
        hints.append(REFERRAL_HINT)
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


# Any quote or emphasis marks, or none, where the server's question has a quote
_MARKS = "[\"'“”‘’*_`]*"
_WITH_EXAMPLE = re.compile(r'(.+)\? For example, "([^"]+)"\.', re.S)
ONLY_THE_QUESTION = "One quick question."      # the message when the draft was nothing but the question


def _words(text: str) -> str:
    """A pattern for text with any spacing and any quote marks."""
    return r"\s+".join(re.sub("[\"'“”‘’]", lambda _: _MARKS, re.escape(w)) for w in text.split())


def with_server_question(draft: dict[str, Any], question: str | None) -> dict[str, Any]:
    """The draft asking the server's waiting question in the server's words, whatever the model put there (decided 21
    Dec: S8 threw good drafts away for it). A copy standing as its own sentence in the message is taken out, so it is
    not shown twice, with the claims that only quoted it; a message that was only the question becomes
    ONLY_THE_QUESTION. The minutes question ends with an example ('For example, "20 minutes".') that S8 would read as an
    invented number (1.37.0): its copy goes too, in any quotes or brackets, and also after a lead-in of the model's own
    ("To log it, how many minutes was your walk?"). Only the question's own words and its own example are taken out;
    S8 judges every other number."""
    if not question:
        return draft
    said = str(draft.get("message_markdown") or "")
    parts = _WITH_EXAMPLE.fullmatch(question)
    copy = _words(question)
    if parts:
        asked = _words(parts[1])
        example = rf"[\s,]*\(?{_MARKS}(?:for example|for instance|e\.g\.)[,:]?\s*{_MARKS}{_words(parts[2])}{_MARKS}"
        ends = rf"(?:[.)]{_MARKS})+(?!\S)|(?=\s*(?:\n|$))"
        copy = rf"{asked}(?:\?{example}(?:{ends})|{example}\)?\?|\?)"
    left = re.sub(rf"(?:^|(?<=[.!?*])[ \t]+|\n+){_MARKS}{copy}{_MARKS}(?!\S)", "", said, flags=re.I).strip()
    if parts:                                  # a lead-in keeps the question there, without the example
        left = re.sub(rf"\b({asked})(?:\?{example}(?:{ends})|{example}\)?\?)", r"\1?", left, flags=re.I).strip()
    if left == said.strip():
        return {**draft, "question": question}
    left = left or ONLY_THE_QUESTION
    claims = [c for c in draft.get("claims") or []
              if _squash(c.get("text")) in _squash(left) or _squash(c.get("text")) not in _squash(question)]
    return {**draft, "question": question, "message_markdown": left, "claims": claims}


def _squash(text: Any) -> str:
    return " ".join(re.sub("[\"“”]", "", str(text or "").lower()).split())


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
        question = pkt.pending_clarifications[0] if pkt.pending_clarifications else None
        draft = with_server_question(without_labels(ComposeResponse.model_validate(raw).model_dump(), question), question)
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
    ("training", "modify", "PAIN_FLAG"): ("Pain you've reported rules out the movements that load it, so swap them for "
                                         "ones that don't until you tell me it has eased or the issue is resolved."),
    ("training", "modify", "CONSTRAINT_CHANGED"): "I'm adjusting your plan to fit the change you told me about.",
    ("training", "recover", "DELOAD_WEEK"): "This week is a lighter deload week so you can recover.",
    ("training", "progress", None): "You hit the top of your rep range, so next session's targets go up a step.",
    ("cardio", "modify", "READINESS_YELLOW"): "Keep any cardio easy and short today.",
    ("training", "maintain", "CLEARANCE_PENDING"): ("Your health screen needs a doctor's clearance first, so I'm not "
                                                    "adding or increasing any training until then."),
    ("cardio", "maintain", "CLEARANCE_PENDING"): "No new or harder cardio until your doctor has cleared you either.",
    ("training", "maintain", "PREGNANCY_REVIEW"): ("While you're pregnant, I'm not adding weight or harder training: your "
                                                   "plan waits for a doctor's review."),
    ("cardio", "maintain", "PREGNANCY_REVIEW"): "No longer or harder cardio for now either.",
    ("nutrition", "maintain", "RECOMP_GUARD"): "Your calories stay the same: your waist and strength are moving the right way.",
}


# † Referral wording (spec §1B). No figures: "a week", never "7 days" (check 2 would want a claim).
# † Awaiting the physiotherapist/doctor review (decided 19 Dec 2026: a pain that is not severe gets the swaps and how
# to ease it). Fixed text, shown as a card beside the reply on the turn a pain is told and flagged: never written by
# the model, so it can name no treatment, medicine or diagnosis.
PAIN_RELIEF_TEXT = ("While it settles: rest it from whatever brings the pain on, keep moving gently in ways that "
                    "don't hurt, and stop any exercise that makes it sharper or spreads it.")


def relief_card(gate_level: str, told: set[Any], active: list[dict[str, Any]],
                decisions: list[DomainDecision]) -> dict[str, str] | None:
    """The pain-relief card: a pain told this turn (told: its report ids) that is active with a known score (not
    severe: that is red) and that S6 swaps for (PAIN_FLAG). Never on a red turn, nor before a sharp pain's score
    is known (decided 19 Dec 2026: ask the score first, then the swaps and how to ease it)."""
    if gate_level == "red" or not told:
        return None
    if not any(p["intensity"] is not None and told & set(p["report_ids"]) for p in active):
        return None
    if not any(d.domain == "training" and "PAIN_FLAG" in d.reason_codes for d in decisions):
        return None
    return {"kind": "pain_relief", "text": PAIN_RELIEF_TEXT}


REFERRAL_WHY = {("lasting",): "has lasted more than a week", ("worse",): "is getting worse",
                ("lasting", "worse"): "has lasted more than a week and is getting worse"}
REFERRAL_WHY_EASED = {("worse",): "got worse at one point and hasn't gone away",
                      ("lasting", "worse"): "has lasted more than a week and got worse at one point"}


def _pain_in(region: str | None) -> str:
    if not region:
        return "Your pain"
    if region.startswith("both "):
        return f"The pain in both your {region.removeprefix('both ')}"
    return f"The pain in your {region}"


def _referral_why(change: dict[str, Any]) -> str:
    why = REFERRAL_WHY_EASED if change.get("eased") else REFERRAL_WHY
    return why.get(tuple(change.get("reasons") or ()), "needs a closer look")


def referral_line(d: DomainDecision) -> str:
    """One sentence per region: "The pain in your left knee has lasted more than a week, so please have a
    physiotherapist or doctor look at it." Nothing about swaps: under a hold or a pending clearance there are none."""
    return " ".join(
        f"{_pain_in(c.get('region'))} {_referral_why(c)}, so "
        "please have a physiotherapist or doctor look at it." for c in d.proposed_changes)


# Supportive nutrition mode (spec §1B, scenario 14). † Template wording awaits expert sign-off. No
# figures and none of S8 check 13's words: tests/test_supportive_pipeline.py runs every variant
# through validate() with supportive on.
SIGNAL_TEXT = ("Thank you for telling me. What you ate doesn't need fixing, and nothing needs to be skipped or added "
               "because of it. Please keep to regular meals and snacks. I've switched off calorie targets for now so "
               "we can focus on eating regularly and feeling well. Talking this through with a doctor, a registered "
               "dietitian or an eating-disorder professional can really help; the support card below has where to start.")
SUPPORTIVE_TEXT = ("Calorie targets are switched off for now, so the focus stays on regular meals and snacks rather "
                   "than numbers.")
EXIT_TEXT = {
    "card_offered": "If you feel ready to see calorie targets again, confirm the card below.",
    "card_open": "You already have a card to bring calorie targets back: confirm it when you feel ready.",
    "not_yet": ("Calorie targets stay off for now. I'll offer to bring them back after a stretch of steady, "
                "regular eating."),
}


def fallback_reply(decisions: list[DomainDecision], question: str | None, *,
                   safety_hold: bool, lift_offered: bool = False, clearance_offered: bool = False,
                   supportive: bool = False, other_cards: int = 0,
                   signal: bool = False, exit_status: str | None = None,
                   unread: bool = False, pain_active: bool = False) -> dict[str, Any]:
    """safety_hold: say so in every fallback; "your plan stays as it is" would contradict the hold.
    lift_offered: this turn carries a lift_hold card, so point at it instead of at a doctor.
    clearance_offered: this turn carries a confirm_clearance card (a PAR-Q+ yes); point at it.
    other_cards: how many cards without a text of their own (OWN_CARD_TEXT) this turn carries; point at them.
    supportive: nutrition_mode is (or becomes) supportive; signal: this turn carries a disordered-eating
    signal (the support card is shown); unread: something in the message was lost and is asked about, so never
    "Got it"; pain_active: some exercises are swapped, so small talk never hears that the plan stays; exit_status: stages.end_supportive_cards' answer to a request
    to see calorie targets again."""
    both = safety_hold and lift_offered and clearance_offered
    lines = [BOTH_CARDS_TEXT if both else LIFT_TEXT if lift_offered else HOLD_TEXT] if safety_hold else []
    if signal:
        lines.append(SIGNAL_TEXT)
    elif supportive:
        lines.append(SUPPORTIVE_TEXT)
    for d in decisions:
        code = d.reason_codes[0] if d.reason_codes else None
        line = LINES.get((d.domain, d.decision.value, code)) or LINES.get((d.domain, d.decision.value, None))
        if line and not (supportive and d.domain == "nutrition"):
            lines.append(line)
        if "PAIN_FLAG" in d.reason_codes[1:]:                # lasting pain joined another training decision
            lines.append(LINES[("training", "modify", "PAIN_FLAG")])
        if d.domain == "referral":
            lines.append(referral_line(d))
    if supportive and exit_status in EXIT_TEXT:
        lines.append(EXIT_TEXT[exit_status])
    if clearance_offered and not both:
        lines.append(CLEARANCE_CARD_TEXT)
    own_card = lift_offered or clearance_offered or (supportive and exit_status == "card_offered")
    if other_cards:
        lines.append(EXTRA_CARD_TEXT if own_card else CARD_TEXT if other_cards == 1 else CARDS_TEXT)
    text = " ".join(lines) or ("I haven't changed your plan." if unread else "Got it." if pain_active else
                              "Got it. Your plan stays as it is for now.")
    clearance = any(d.reason_codes[:1] == ("CLEARANCE_PENDING",) for d in decisions)
    referral = any(d.domain == "referral" for d in decisions)
    return {"message_markdown": text,
            "decisions": [{"domain": d.domain, "decision": d.decision.value, "reason_codes": list(d.reason_codes)}
                          for d in decisions],
            "recommendations": [], "claims": [], "question": question, "template": True,
            "next_action": {"label": "Review the card", "type": "confirm"} if safety_hold and lift_offered
            else {"label": "Arrange a medical check", "type": "safety"} if safety_hold
            else {"label": "See the support options", "type": "support"} if signal
            else {"label": "Review the card", "type": "confirm"} if supportive and exit_status == "card_offered"
            else {"label": "Review the card", "type": "confirm"} if clearance_offered
            else {"label": "Arrange a medical check", "type": "safety"} if clearance
            else {"label": "Book a physiotherapist or doctor", "type": "referral"} if referral
            else {"label": "Review the card", "type": "confirm"} if other_cards
            else {"label": "Open today's plan", "type": "open_dashboard"}}
