"""S0–S3 and S5–S6 (spec §1A stage contracts)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from typing import Any
from uuid import UUID

import asyncpg
from pydantic import ValidationError

from ..crypto import FieldCipher
from ..domain import cardio, diet, eating, health, library, meals, progress, recovery, safety, training
from ..domain.decide import DecideInputs, decide
from ..domain.types import Decision, DomainDecision, Readiness
from ..llm.prompts import EXTRACT_SYSTEM_PROMPT
from ..llm.provider import LLMProvider, ProviderError, Tier, set_attempt_stage
from ..llm.schemas import Extraction, ExtractedFact
from .retrieve import today_recovery, weight_points

log = logging.getLogger('ironpath')
OUTER_MARGIN_S = 0.5   # hard cap above the adapter's own budget


# ---------- S0 ----------

@dataclass
class Ingested:
    message_id: UUID
    conversation_id: UUID
    duplicate_event_id: UUID | None = None
    text: str = ""            # the stored message: a resend with the same key may not change it


async def s0_ingest(conn: asyncpg.Connection, user_id: UUID, text: str, idempotency_key: str) -> Ingested:
    """Stores the user's message (spec §1A S0: "message persisted before anything else"). Runs before the
    per-user lock is taken, so a transaction-scoped advisory lock stops two first messages from opening
    two conversations."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('conv:' || $1::text, 0))", str(user_id))
    conv = await conn.fetchval(
        "SELECT id FROM coaching_conversations WHERE user_id = $1 ORDER BY started_at DESC LIMIT 1", user_id)
    if conv is None:
        conv = await conn.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", user_id)
    mid = await conn.fetchval(
        "INSERT INTO coaching_messages (conversation_id, user_id, role, content, idempotency_key) "
        "VALUES ($1, $2, 'user', $3, $4) ON CONFLICT (user_id, idempotency_key) DO NOTHING RETURNING id",
        conv, user_id, text, idempotency_key)
    if mid is None:
        row = await conn.fetchrow(
            "SELECT id, conversation_id, content FROM coaching_messages WHERE user_id = $1 AND idempotency_key = $2",
            user_id, idempotency_key)
        return Ingested(row["id"], row["conversation_id"], await answered_by(conn, user_id, row["id"]),
                        text=row["content"])
    return Ingested(mid, conv, text=text)


async def answered_by(conn: asyncpg.Connection, user_id: UUID, message_id: UUID) -> UUID | None:
    """The event that already answered this message, if any. Checked again once the lock is held: a run
    of the same key that held the lock first may have finished in the meantime."""
    return await conn.fetchval(
        "SELECT id FROM coaching_events WHERE user_id = $1 AND trigger_type = 'chat' AND trigger_ref = $2 "
        "ORDER BY occurred_at LIMIT 1", user_id, message_id)


# ---------- S1 + S2 + safety gate ----------

STALE_RETRY_S = 6.0        # the most the one retry may take
PAIN_TABLES = {"symptom_reports", "health_constraints"}
UNREAD_QUESTION = "Sorry, I didn't catch all of that. Could you say it again?"


async def s2_extract(provider: LLMProvider, text: str, recent: list[dict[str, str]], today: date, tz: str,
                     flags: list[safety.S1Flag], timeout_s: float) -> Extraction | None:
    """S2 over the new message. When it quotes an earlier message instead (seen live 21 Dec: the new score was lost),
    it is asked once more with only the coach's last message for context (decided 21 Dec), before the safety gate."""
    first = await _s2_call(provider, text, recent, today, tz, flags, timeout_s, "s2")
    if first is None or not _stale(first, text, recent):
        return first
    log.warning("s2 quoted an earlier message: asking once more")
    last = next(([m] for m in reversed(recent) if m["role"] == "assistant"), [])
    second = await _s2_call(provider, text, last, today, tz, flags, min(timeout_s, STALE_RETRY_S), "s2_retry")
    return _new_message_only(first, second, text, recent)


async def _s2_call(provider: LLMProvider, text: str, recent: list[dict[str, str]], today: date, tz: str,
                   flags: list[safety.S1Flag], timeout_s: float, stage: str) -> Extraction | None:
    messages = [
        {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps({
            "message": text, "recent_turns": recent, "local_date": today.isoformat(), "timezone": tz,
            "s1_flags": [f.code for f in flags]})},
    ]
    set_attempt_stage(stage)
    try:
        raw = await asyncio.wait_for(
            provider.complete(messages, Extraction.model_json_schema(), None, Tier.FAST, timeout_s=timeout_s),
            timeout_s + OUTER_MARGIN_S)
        return with_known_kinds(with_told_scores(Extraction.model_validate(raw), text), text, recent)
    except (asyncio.TimeoutError, ProviderError, ValidationError, ValueError) as exc:
        log.warning("%s_extract failed: %s: %s", stage, type(exc).__name__, exc)
        return None


def _stale(ex: Extraction, text: str, recent: list[dict[str, str]]) -> list[ExtractedFact]:
    """The facts whose words are not in the new message but are in an earlier one (S3 could never store them)."""
    now, before = _plain(text), [_plain(m["content"]) for m in recent]
    return [f for f in ex.facts if not f.hypothetical and (span := _plain(f.span)) and span not in now
            and any(span in b for b in before)]


def _new_message_only(first: Extraction, second: Extraction | None, text: str,
                      recent: list[dict[str, str]]) -> Extraction:
    """The retry's reading (the first one's when it failed) without facts from an earlier message, plus what the first
    one read rightly in a table the retry left out. _unread names the tables still lost after both, unless the new
    message gave a fact of that table. A red or an eating concern from the first reading stays."""
    out = second or first
    old = _stale(out, text, recent)
    good = [f for f in out.facts if f not in old]
    if second is not None:
        first_old, have = _stale(first, text, recent), {f.table for f in good}
        good += [f for f in first.facts if f not in first_old and f.table not in have]
    lost = {f.table for f in old} - {f.table for f in good}
    update: dict[str, Any] = {"facts": good}
    if first.safety_assessment.level == "red":
        update["safety_assessment"] = first.safety_assessment
    if out.eating_concern is None:
        update["eating_concern"] = first.eating_concern
    out = out.model_copy(update=update)
    out._unread = lost
    return out


def unread_pain_flags(ex: Extraction | None, text: str) -> list[safety.S1Flag]:
    """Fails closed: a pain fact was lost to an earlier message twice, so a 9 or 10 in this one is a red flag."""
    if ex is None or not ex._unread & PAIN_TABLES:
        return []
    return safety.severe_number_flags(text)


ASK_SCORE = "_ask_score"      # payload mark: S2's score is not in the message, so S3 stores none and asks


def _is_pain(f: ExtractedFact) -> bool:
    """A pain fact that is no what-if; a type nobody knows counts as pain."""
    if f.hypothetical:
        return False
    if f.table == "health_constraints":
        return f.payload.get("constraint_type") not in health.MEDICAL_TYPES
    return f.table == "symptom_reports" and health.symptom_kind(f.payload.get("kind"))[0] in (None, "pain")


def with_told_scores(ex: Extraction, text: str) -> Extraction:
    """A pain score is a number the user wrote in this message (decided 21 Dec: "5 out of 10" was stored as 7, from an
    earlier turn). Any other score becomes the one the message gives, when it tells of one pain and has one number that
    could be a score; else it is dropped and S3 asks (ASK_SCORE). 0 needs no number when the user says it is gone."""
    told = safety.pain_scores(text)
    pains = [f for f in ex.facts if _is_pain(f)]
    places = {health.display_region(f.payload.get("body_region")) for f in pains} - {None}
    one = len(places) <= 1 and sum(f.table == "symptom_reports" for f in pains) <= 1
    mine = int(told[0]) if one and len(told) == 1 and told[0].is_integer() else None
    facts = []
    for f in ex.facts:
        score = f.payload.get("intensity")
        n = _score(score)
        if (_is_pain(f) and score is not None and not (n is not None and any(abs(n - t) < 1 for t in told))
                and not (n == 0 and not told and _PAIN_GONE.search(text))):
            log.warning("s2 gave a pain score that is not in the message: %s", "asking" if mine is None else "corrected")
            kept = {k: v for k, v in f.payload.items() if k != "intensity"}
            f = f.model_copy(update={"payload": {**kept, **({ASK_SCORE: True} if mine is None else {"intensity": mine})}})
        facts.append(f)
    return ex.model_copy(update={"facts": facts})


# Words that say nothing about what a number is ("it's a 9 now"), so S2 calling that energy explains nothing.
_SAYS_NOTHING = set("it it's its is a an the i i'm am my me about around at like now today still maybe just so and but "
                    "of out feel feels feeling say i'd would rate got gone up to down".split())
_PAIN_SAID = re.compile(r"\b(?:pain\w*|hurt\w*|ach(?:e|es|ing|y)|dard)\b", re.I)


def _nines(value: Any, span: str) -> list[int]:
    """The 9s and 10s in a payload value; one in a text only when the user wrote that text (never from a date)."""
    if isinstance(value, dict):
        return [n for v in value.values() for n in _nines(v, span)]
    if isinstance(value, list):
        return [n for v in value for n in _nines(v, span)]
    n = _score(value)
    if n is not None:
        return [n] if n in (9, 10) else []
    if isinstance(value, str) and _plain(value) and _plain(value) in span:
        return [int(x) for x in re.findall(r"\b(?:9|10)\b", value)]
    return []


def nine_left_over(ex: Extraction, text: str) -> bool:
    """Could a 9 or 10 in the message still be a pain score, once each number S2 gave to something else (energy 9,
    soreness 9, a what-if) is taken out? A fact takes out one number, inside its own words, and only when those words
    say what it is."""
    low = _plain(text)
    for f in ex.facts:
        span = _plain(f.span)
        at = low.find(span) if span else -1
        words = set(re.findall(r"[a-z']+", span)) - _SAYS_NOTHING - {"nine", "ten"}
        about_pain = f.table != "symptom_reports" and (_PAIN_SAID.search(span) or health.names_body_part(span))
        if at < 0 or not words or about_pain:
            continue
        for n in _nines(f.payload, span):
            number = re.compile(rf"\b(?:{n}|{'nine' if n == 9 else 'ten'})\b(?:\s*(?:/|out of|of)\s*(?:10|ten)\b)?")
            if m := number.search(low, at, at + len(span)):
                low = low[:m.start()] + ";" * len(m.group(0)) + low[m.end():]     # same length: other spans still fit
    return safety.could_be_severe(low)


# † In a message nobody read, any of these keeps every 9 a possible pain score.
_PAIN_UNREAD = re.compile(r"pain|hurt|dard|\w*ach(?:e|es|ing|y)\b|\b(?:sharp|throb|stab|sting|twinge|cramp|spasm|swoll|swell|"
                          r"numb|tingl|injur|sore|back\b)", re.I)


def unread_nine_left_over(text: str) -> bool:
    """nine_left_over for a message S2 could not read: only a number plainly given as energy, stress or sleep quality is
    taken out, and none when the message mentions a pain or a body part."""
    if _PAIN_UNREAD.search(text) or health.names_body_part(text):
        return safety.could_be_severe(text)
    return safety.could_be_severe(safety.without_wellness_scores(text))


async def unreported_nine_flags(conn: asyncpg.Connection, user_id: UUID, ex: Extraction | None, text: str,
                                asked: str) -> list[safety.S1Flag]:
    """A possible 9 or 10 in a message S2 reports no pain for, or could not read (decided 21 Dec): red when it answers
    the coach's score question, or when a pain is active and S2 did not give the number to something else (with S2 down: the user
    did not plainly give it as energy, stress or sleep quality)."""
    if ex is not None and any(_is_pain(f) for f in ex.facts):
        return []                                         # severe_pain_told reads it
    flag = [safety.S1Flag("SEVERE_PAIN", "red", False, "self", "9 or 10")]
    if safety.SCORE_QUESTION.search(asked):
        return flag
    if not (unread_nine_left_over(text) if ex is None else nine_left_over(ex, text)):
        return []
    return flag if await active_pain(conn, user_id) else []


def with_known_kinds(ex: Extraction, text: str, recent: list[dict[str, str]]) -> Extraction:
    """Each symptom report's type as one the database takes, before the safety gate and S3 read it: with any other
    word the CHECK dropped the whole report, score and all (seen live 21 Dec). A word nobody knows, or none, is pain
    (decided 21 Dec), but it may never end one: with no score high enough to flag, a relax_or_reset or an unknown word's
    low score ("swelling 2/10"), is left as it came, so nothing is stored and the coach asks again.
    A "dull" the message does not say is left out (decided 21 Dec: S2 took it from an earlier turn, and it can end a
    sharp pain), unless the coach's last message asked how it feels. "Sharp" and "joint" always stay."""
    asked = next((m["content"] for m in reversed(recent) if m["role"] == "assistant"), "")
    dull_said = health.says_dull(text) or UNCLEAR_PAIN_QUESTION in asked
    facts = []
    for f in ex.facts:
        if (f.table in ("symptom_reports", "health_constraints") and not dull_said
                and health.pain_quality(f.payload.get("quality")) == "dull"):
            f = f.model_copy(update={"payload": {k: v for k, v in f.payload.items() if k != "quality"}})
        if f.table == "symptom_reports":
            word = f.payload.get("kind")
            kind, quality = health.symptom_kind(word)
            missing = word is None or word == ""
            if kind is None:
                shown = word if isinstance(word, str) and len(word.split()) == 1 and len(word) <= 30 else "(not one word)"
                log.warning("symptom kind missing" if missing else "symptom kind not known: %s", *([] if missing else [shown]))
                score = _score(f.payload.get("intensity"))
                flags = score is not None and score >= health.PAIN_FLAG_FROM
                low = not missing and score is not None and not flags
                kind = "pain" if flags or not (low or f.change == "relax_or_reset") else None
            if kind is not None:
                said = {"quality": quality} if quality and not health.pain_quality(f.payload.get("quality")) else {}
                f = f.model_copy(update={"payload": {**f.payload, "kind": kind, **said}})
        facts.append(f)
    return ex.model_copy(update={"facts": facts})


def safety_gate(flags: list[safety.S1Flag], ex: Extraction | None, text: str = "",
                stored_severe: bool = False) -> safety.GateResult:
    """stored_severe: S3 holds a severe pain report from this message (Recorded.severe_pain), e.g. from an earlier
    run of a retried turn whose re-extraction read it differently."""
    s2 = None
    if ex is not None:
        a = ex.safety_assessment
        s2 = safety.S2Assessment(a.level, a.negated, a.subject)
    return safety.gate(flags, s2, severe_pain=stored_severe or severe_pain_told(ex, text))


_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def _plain(s: str) -> str:
    return " ".join(s.translate(_QUOTES).lower().split())


def _score(v: Any) -> int | None:
    """A score as the database would store it: 9, 9.0 and "9" are 9 (S2's payload is not typed)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


def severe_pain_told(ex: Extraction | None, text: str) -> bool:
    """Did the user give a pain score of safety.SEVERE_PAIN_FROM or more in this message? Fails closed: any S2 pain
    fact (not a what-if) whose words are in the message, at any confidence, whatever day it is about. Its span must
    be in this message (S3's own check), so a score from an earlier turn that S2 reads again does not count.
    Whatever score S2 gives, a pain in a message with a number that could be a 9 or 10 counts (decided 21 Dec)."""
    if ex is None:
        return False
    if any(_is_pain(f) for f in ex.facts) and safety.could_be_severe(text):
        return True
    low = _plain(text)
    for f in ex.facts:
        n = _score(f.payload.get("intensity"))
        if (f.table in ("symptom_reports", "health_constraints") and not f.hypothetical
                and f.payload.get("kind", "pain") == "pain" and n is not None and n >= safety.SEVERE_PAIN_FROM
                and _plain(f.span) and _plain(f.span) in low):
            return True
    return False


def eating_gate(text: str, ex: Extraction | None) -> eating.EdGate:
    """S1 eating cues on the raw text plus S2's eating_concern (spec §1B disordered-eating signals).
    With S2 failed only a strong cue signals (eating.ed_gate). The concern's span is dropped here:
    only codes ever reach the stored event."""
    concern = None
    if ex is not None and ex.eating_concern is not None:
        c = ex.eating_concern
        concern = eating.EdConcern(c.kind, c.subject, c.hypothetical, c.confidence)
    return eating.ed_gate(eating.ed_cues(text), concern, s2_failed=ex is None)


SIGNAL = "DISORDERED_EATING_SIGNAL"


def with_eating_codes(decisions: list[DomainDecision], ed: eating.EdGate) -> list[DomainDecision]:
    """The stored event names the signal and its ED_ codes (never the user's words) in the nutrition
    decision, so the quiet-days check (last_eating_signal) can find it. S6 adds that decision on every
    signal turn except a red one and an S2-failed one, which decide nothing for nutrition: there the
    decision is added for the record only (the escalation and nothing-saved templates still answer)."""
    if not ed.signal:
        return decisions
    out, found = [], False
    for d in decisions:
        if d.domain == "nutrition" and SIGNAL in d.reason_codes:
            d = replace(d, reason_codes=d.reason_codes + tuple(c for c in ed.codes if c not in d.reason_codes))
            found = True
        out.append(d)
    if not found:
        out.append(DomainDecision("nutrition", Decision.MODIFY, (SIGNAL, *ed.codes)))
    return out


async def last_eating_signal(conn: asyncpg.Connection, user_id: UUID) -> datetime | None:
    """When the latest event carrying a disordered-eating signal happened (index on user_id, occurred_at)."""
    return await conn.fetchval(
        "SELECT occurred_at FROM coaching_events WHERE user_id = $1 AND domain_decisions @> $2 "
        "ORDER BY occurred_at DESC LIMIT 1", user_id, [{"reason_codes": [SIGNAL]}])


END_SUPPORTIVE_SUMMARY = "Show calorie targets again? Confirm only if you feel ready to see the numbers."


async def end_supportive_cards(conn: asyncpg.Connection, user_id: UUID, text: str, ed: eating.EdGate,
                               gate: safety.GateResult) -> tuple[list[dict[str, Any]], str | None]:
    """The Confirm card that ends supportive mode, and what the reply should say about leaving it.

    Chat never ends supportive mode: only the user confirming an 'end_supportive_mode' card does
    (apply_confirmation, 0014). The card is offered only when the user explicitly asks for their
    calorie targets back, is in supportive mode, this turn carries no eating signal and no red, and
    † RULES["quiet_days_before_exit"] days have passed since the last signal. At most one open card.
    Returns (cards, exit status): status is None when the user did not ask, else 'card_offered',
    'card_open' (an earlier card is still usable) or 'not_yet'."""
    if not eating.asks_to_end_supportive(text):
        return [], None
    mode = await conn.fetchval("SELECT nutrition_mode FROM users WHERE id = $1", user_id)
    if mode != "supportive":
        return [], None
    if ed.signal or gate.level == "red":
        return [], "not_yet"
    if await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pending_confirmations WHERE user_id = $1 AND kind = 'end_supportive_mode' "
            "AND used_at IS NULL AND expires_at > now())", user_id):
        return [], "card_open"
    last = await last_eating_signal(conn, user_id)
    now = await conn.fetchval("SELECT now()")
    if last is not None and now - last < timedelta(days=eating.RULES["quiet_days_before_exit"]):
        return [], "not_yet"
    return [{"kind": "end_supportive_mode", "payload": {}, "summary": END_SUPPORTIVE_SUMMARY}], "card_offered"


# ---------- S3 ----------

@dataclass
class Recorded:
    receipts: list[dict[str, Any]] = field(default_factory=list)
    clarifications: list[str] = field(default_factory=list)
    confirmations: list[dict[str, Any]] = field(default_factory=list)
    restriction_domains: set[str] = field(default_factory=set)
    symptom_reported: bool = False   # a symptom report recorded from this message (S6 then decides training)
    pain_unclear: bool = False       # a pain from this message was lost or has no known body part: asked, not stored
    symptom_ids: set[Any] = field(default_factory=set)   # those reports (stored or reused): compose.relief_card
    severe_pain: bool = False      # a stored pain report from this message at safety.SEVERE_PAIN_FROM or more
    earlier_run: bool = False      # an earlier run of this message already committed its S3


async def active_pain(conn: asyncpg.Connection, user_id: UUID) -> list[dict[str, Any]]:
    """Pain that still stops movements, from every stored pain report (form, chat, logger): health.active_pain."""
    # In the order told: when the user first told it (a correction keeps that time), then the time it was about
    # ("7/10 yesterday, 2/10 today" in one message). reported_at alone mixes S2's dates with clock times.
    # onset: the start of the day after the stated onset date, in the user's time zone, so "for a week" is a week,
    # not a week and some hours (REFERRAL_AFTER is "more than 7 days").
    reports = [pain_report(r) for r in await conn.fetch(
        "SELECT s.body_region, s.intensity, s.quality, s.provoking_movements, s.constraint_id, s.reported_at, s.id, "
        "  s.source_message_id, "
        "  ((s.onset_date + 1)::timestamp AT TIME ZONE (SELECT timezone FROM users WHERE id = $1)) AS onset, "
        "  (SELECT min(o.recorded_at) FROM symptom_reports o WHERE o.lineage_id = s.lineage_id) AS told_at "
        "FROM symptom_reports s WHERE s.user_id = $1 AND s.voided_at IS NULL AND s.kind = 'pain' "
        "AND (s.intensity IS NOT NULL OR s.quality IS NOT NULL OR s.provoking_movements <> '{}') "
        "ORDER BY told_at, s.reported_at, s.id", user_id)]
    constraints = [{"lineage": r["lineage_id"], "region": r["body_region"], "status": r["status"],
                    "recorded_at": r["recorded_at"], "provoking": list(r["provoking_movements"] or []),
                    "onset": r["onset"], "message": r["source_message_id"]}
                   for r in await conn.fetch(
        "SELECT lineage_id, body_region, status, recorded_at, provoking_movements, source_message_id, "
        "  ((onset_date + 1)::timestamp AT TIME ZONE (SELECT timezone FROM users WHERE id = $1)) AS onset "
        "FROM health_constraints "
        "WHERE user_id = $1 AND voided_at IS NULL AND constraint_type = ANY($2::text[])", user_id, list(CHAT_RESOLVABLE))]
    return health.active_pain(reports, constraints)


_PAIN_GONE = re.compile(r"\b(?:gone|healed|recovered|fine|okay|ok|pain[- ]free|no (?:more |longer any )?pain|"
                        r"(?:doesn'?t|does not|don'?t|do not|isn'?t|is not) (?:hurt|hurting|painful|sore)|"
                        r"stopped hurting|no longer (?:hurts|hurting|painful|sore))\b", re.I)


async def _pain_gone(conn: asyncpg.Connection, user_id: UUID, f: ExtractedFact) -> tuple[ExtractedFact | None, str | None]:
    """A relax_or_reset about a pain that came from chat alone (no constraint, so no card): the user is giving a
    new score (decided 19 Dec 2026: pain counts until a lower score or a resolve). Returns (the fact to record as a
    pain report, None), (None, a question) or (None, None) when this is not such a fact.
    Only a pain fact: not a condition, a medicine, stiffness or soreness. A score the user gave is kept (a 5/10 still
    counts); with none, "gone", "fine" or "doesn't hurt" is 0, and anything vaguer ("better") gets a question. No
    region named: only an explicit pain fact, and only when one pain is active. A pain behind a constraint is left
    to its card."""
    p = f.payload
    if (f.table == "health_constraints" and p.get("constraint_type") in health.MEDICAL_TYPES) or (
            f.table == "symptom_reports" and p.get("kind") not in (None, "pain")):
        return None, None
    active = await active_pain(conn, user_id)
    region = p.get("body_region")
    if isinstance(region, str) and region.strip():
        hit = [a for a in active if a["region"] in health._covers(region)
               and health._sides_meet(health.region_side(region), a["side"])]
    elif p.get("kind") == "pain" or p.get("constraint_type") in ("pain", "injury"):
        hit = active if len(active) == 1 else []
    else:
        hit = []
    if not hit or any(a["lineage"] is not None for a in hit):
        return None, None
    region = region if isinstance(region, str) and region.strip() else hit[0]["region_said"]
    score = p.get("intensity")
    if not (type(score) is int and 0 <= score <= 10):
        if not _PAIN_GONE.search(f.span):
            return None, f"What would you score your {region} pain now, from zero to ten?"
        score = 0
    kept = {k: p[k] for k in ("quality", "movements", "provoking_movements") if p.get(k)}   # "only when I squat"
    return f.model_copy(update={"table": "symptom_reports", "change": "log",
                                "payload": {"kind": "pain", "intensity": score, "body_region": region, **kept}}), None


def pain_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """S2's symptom_reports payload as S3 stores it: quality as one of health.QUALITIES (else left out), and the
    movements, under either key S2 uses, as library patterns (health.pain_movements: any word it cannot read keeps
    none, so the region stays swapped)."""
    out = dict(payload)
    quality = health.pain_quality(out.pop("quality", None))
    if quality:
        out["quality"] = quality
    words = [w for key in ("movements", "provoking_movements")
             for w in (lambda v: v if isinstance(v, list) else [v] if v is not None else [])(out.pop(key, None))]
    moves = health.pain_movements(words)
    if moves:
        out["provoking_movements"] = moves
    return out


def pain_report(row: Any) -> dict[str, Any]:
    """A stored pain report (active_pain's query row) as health.active_pain reads it."""
    return {"id": row["id"], "region": row["body_region"], "intensity": row["intensity"], "quality": row["quality"],
            "movements": list(row["provoking_movements"] or []), "lineage": row["constraint_id"],
            "told_at": row["told_at"], "onset": row["onset"], "message": row["source_message_id"]}


def score_questions(active: list[dict[str, Any]]) -> list[str]:
    """The score question for every active sharp or joint pain that has no score yet: asked again on later turns
    until answered, first among the turn's questions (a 9 or 10 is a red flag, decided 19 Dec 2026)."""
    return list(dict.fromkeys(
        q for p in active if p["intensity"] is None and p.get("quality") in health.FLAGGING_QUALITIES
        for q in [pain_question({"kind": "pain", "intensity": None, "quality": p["quality"],
                                 "body_region": p["region_said"]})] if q))


UNCLEAR_PAIN_QUESTION = "A dull ache in the muscle that eases as you warm up, or sharp or joint pain?"   # spec §1B


# Asked when a score cannot be put on the 1-to-5 scale these are stored on (recovery.to_five).
WELLNESS_QUESTIONS = {"energy": "How is your energy, from 1 to 5?", "stress": "How is your stress, from 1 to 5?",
                      "sleep_quality": "How well did you sleep, from 1 to 5?"}
WHERE_QUESTION = "Where does it hurt, and how bad is it from 0 to 10?"


async def _place_pain(conn: asyncpg.Connection, user_id: UUID, kind: Any, text: str,
                      asked: str) -> tuple[str | None, str | None]:
    """The body part of a symptom report that names none, as (region, None) or (None, a question) (decided 21 Dec).
    First the pain the coach's last message asked about, then the one active pain; two are asked about, never guessed,
    and so is a message that does name a body part S2 left out. (None, None): not a pain, left as it came."""
    named = health.names_body_part(text)
    active = await active_pain(conn, user_id)
    said: list[str] = []
    if UNCLEAR_PAIN_QUESTION in asked:
        said = [r["body_region"] for r in await conn.fetch(
            "SELECT body_region FROM symptom_reports s WHERE user_id = $1 AND voided_at IS NULL AND kind = 'pain' "
            "AND intensity IS NULL AND quality IS NULL AND recorded_at > now() - $2::interval AND source_message_id = "
            "(SELECT source_message_id FROM symptom_reports WHERE user_id = $1 AND voided_at IS NULL AND kind = 'pain' "
            " AND intensity IS NULL AND quality IS NULL ORDER BY recorded_at DESC, id DESC LIMIT 1) ORDER BY body_region",
            user_id, health.ANSWER_WITHIN)]
    else:
        said = [p["region_said"] for p in active if any(q in asked for q in score_questions([p]))] or [
            r["body_region"] for r in await conn.fetch(
                "SELECT DISTINCT body_region FROM symptom_reports WHERE user_id = $1 AND voided_at IS NULL "
                "AND kind = 'pain' AND intensity IS NULL AND body_region IS NOT NULL "
                "AND recorded_at > now() - $2::interval", user_id, health.ANSWER_WITHIN)
            if plain_score_question(r["body_region"]) in asked]
    if not said and kind == "pain":
        said = [p["region_said"] for p in active]
    places = list(dict.fromkeys(w for r in said if (w := health.display_region(r))))
    if kind != "pain" and not places:
        return None, None
    if named or not places:
        return None, WHERE_QUESTION
    if len(places) == 1:
        return next(r for r in said if health.display_region(r) == places[0]), None
    listed = " or ".join([", ".join(f"your {p}" for p in places[:-1]), f"your {places[-1]}"])
    return None, f"Is that {listed}? Please say which, with a score from 0 to 10."


def plain_score_question(region: Any) -> str:
    """Asked when S2's score is not in the message (with_told_scores)."""
    where = health.display_region(region)
    return f"How bad is the pain{f' in your {where}' if where else ''}, from 0 to 10?"


def pain_question(payload: dict[str, Any]) -> str | None:
    """The one question a stored pain report needs (spec §1B; decided 19 Dec 2026). No score and no word on how it
    feels ("my knee hurts"): soreness or pain? Nothing changes until the answer. Sharp or joint pain with no score:
    flagged already, and the score decides the rest (safety.SEVERE_PAIN_FROM or more is a red flag)."""
    if payload.get("kind", "pain") != "pain" or type(payload.get("intensity")) is int:
        return None
    quality = payload.get("quality")
    if quality is None:
        return UNCLEAR_PAIN_QUESTION
    if quality in health.FLAGGING_QUALITIES:
        where = health.display_region(payload.get("body_region"))
        what = "sharp pain" if quality == "sharp" else "joint pain"
        return f"How bad is the {what}{f' in your {where}' if where else ''}, from 0 to 10?"
    return None


def _local_day(at: Any, tz: str, today: date) -> date:
    """The user's local date of an S2 time (an ISO string, naive = local). Today when missing, unreadable or later."""
    try:
        t = datetime.fromisoformat(str(at)) if at else None
    except ValueError:
        t = None
    if t is None:
        return today
    day = t.astimezone(ZoneInfo(tz)).date() if t.tzinfo else t.date()
    return min(day, today)


def _receipt_summary(f: ExtractedFact) -> str:
    return f.span.strip()


async def _same_weigh_in(conn: asyncpg.Connection, user_id: UUID, payload: dict[str, Any]) -> UUID | None:
    """The current weigh-in this one repeats (decided 21 Dec): the same value on the same local day. Two different
    named times ("this morning", "this evening") are two weigh-ins, and so is a repeat that first says when: the
    trend follows one series, so a morning weight must reach it. A payload it cannot read repeats nothing."""
    if payload.get("metric") != "body_weight" or payload.get("unit") != "kg":
        return None
    try:
        value, day = Decimal(str(payload.get("value"))), date.fromisoformat(str(payload.get("local_date")))
    except (InvalidOperation, ValueError):
        return None
    return await conn.fetchval(
        "SELECT id FROM measurements WHERE user_id = $1 AND metric = 'body_weight' AND voided_at IS NULL "
        "AND local_date = $2 AND value = round($3::numeric, 2) AND ($4 = 'unspecified' OR series::text = $4) "
        "ORDER BY recorded_at, id LIMIT 1", user_id, day, value, str(payload.get("series") or "unspecified"))


CHAT_RESOLVABLE = ("injury", "pain")      # constraint types a chat Confirm card may resolve
FORM_ONLY_ATTRIBUTES = ("parq_answers",)   # profile facts chat never writes (the health screen's answers)
DAY_NAMES = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat", 7: "Sun"}     # ISO weekdays


async def _confirmation_for(conn: asyncpg.Connection, user_id: UUID, f: ExtractedFact) -> dict[str, Any] | None:
    p = f.payload
    if f.table in ("health_constraints", "symptom_reports") and p.get("constraint_type") not in health.MEDICAL_TYPES \
            and p.get("kind") in (None, "pain"):
        # Only an injury or pain. A PAR-Q+ yes ends only with a confirmed confirm_clearance card (0018 refuses any
        # other way); a condition, a medicine or a pregnancy is never resolved from chat (how they end is open).
        rows = await conn.fetch(
            "SELECT lineage_id, constraint_type, body_region FROM health_constraints WHERE user_id = $1 "
            "AND voided_at IS NULL AND status <> 'resolved' AND constraint_type = ANY($2::text[]) "
            "ORDER BY recorded_at DESC, id DESC", user_id, list(CHAT_RESOLVABLE))
        wanted = health.matching_regions(p.get("body_region"))
        row = next((r for r in rows if wanted is None or r["body_region"] in wanted), None)
        if row:
            # A pain told twice is stored twice: the card names the newest and resolves every record of it (0022).
            same = [str(r["lineage_id"]) for r in rows if r is row or health.same_problem(r, row)]
            what = " ".join(x for x in ((row["body_region"] or "").replace("_", " "), row["constraint_type"]) if x)
            return {"kind": "resolve_constraint", "payload": {"constraint_lineage_id": str(row["lineage_id"]),
                                                               "constraint_lineage_ids": same},
                    "summary": f"Mark your {what} as resolved?"}
    elif f.table == "diet_rules" and (rule := diet.normalise_rule(p)) and rule["rule_type"] == "weekday_pattern":
        # "Not vegetarian on Tuesdays": a rule of that pattern on an overlapping day, the exact one first. A rule
        # also holds days the user did not name ("Tue and Thu"); Confirm removes the whole rule, so the card names
        # every day it removes rather than only the one asked about.
        row = await conn.fetchrow(
            "SELECT lineage_id, value FROM diet_rules WHERE user_id = $1 AND voided_at IS NULL AND active "
            "AND rule_type = 'weekday_pattern' AND value->>'pattern' = $2 "
            "AND EXISTS (SELECT 1 FROM jsonb_array_elements(value->'weekdays') d WHERE d::int = ANY($3::int[])) "
            "ORDER BY value = $4::jsonb DESC, recorded_at DESC, id DESC LIMIT 1",
            user_id, rule["value"]["pattern"], rule["value"]["weekdays"], rule["value"])
        if row:
            days = " and ".join(DAY_NAMES[d] for d in row["value"]["weekdays"])
            return {"kind": "remove_diet_rule", "payload": {"rule_lineage_id": str(row["lineage_id"])},
                    "summary": f"Remove {row['value']['pattern'].replace('_', ' ')} on {days}?"}
    elif f.table == "diet_rules" and rule:
        # a whole-pattern removal never picks a weekday rule (containment would match one)
        lineage = await conn.fetchval(
            "SELECT lineage_id FROM diet_rules WHERE user_id = $1 AND voided_at IS NULL AND active "
            "AND value @> $2::jsonb AND (rule_type = 'pattern') = ($3 = 'pattern') "
            "AND rule_type <> 'weekday_pattern' ORDER BY recorded_at DESC, id DESC LIMIT 1",
            user_id, rule["value"], rule["rule_type"])
        if lineage:
            return {"kind": "remove_diet_rule", "payload": {"rule_lineage_id": str(lineage)},
                    "summary": "Remove this diet rule?"}
    elif f.table == "goals" and p.get("goal_type"):
        current = await conn.fetchval(
            "SELECT lineage_id FROM goals WHERE user_id = $1 AND voided_at IS NULL AND status = 'active' "
            "ORDER BY priority LIMIT 1", user_id)
        return {"kind": "change_goal",
                "payload": {"goal_type": p["goal_type"], "replaces_goal_lineage_id": str(current) if current else None},
                "summary": f"Change your goal to {p['goal_type'].replace('_', ' ')}?"}
    return None


TRAINING_SETUP = ("equipment", "training_location")      # profile facts only a Confirm card changes (0007, 0025)
WHERE_TRAIN_QUESTION = "Do you train at a gym, at home, or both?"
HOME_KIT_QUESTION = "What equipment do you have at home?"


def _is_setup(f: ExtractedFact) -> bool:
    return f.table == "profile_facts" and f.payload.get("attribute") in TRAINING_SETUP


def _kit_words(kit: list[str]) -> str:
    """Home equipment as the user reads it: a pair of dumbbells is stored with `dumbbell` too, and named once."""
    names = ["pull-up bar" if k == "pull_up_bar" else k.replace("_", " ") for k in kit
             if k != "none" and not (k == "dumbbell" and "dumbbells" in kit)]
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


async def _setup_card(conn: asyncpg.Connection, user_id: UUID, f: ExtractedFact, kit_told: bool,
                      ) -> tuple[dict[str, Any] | None, str | None]:
    """The Confirm card for where the user trains or what they have at home, or the question to ask when it cannot be
    read; neither when that is what is stored. The two are stored apart, so a gym never replaces the home list.
    kit_told: this message also gives the home equipment, so the location card says nothing about the stored list."""
    told = f.payload.get("value")
    stored = {r["attribute"]: r["value"] for r in await conn.fetch(
        "SELECT attribute, value FROM profile_current WHERE user_id = $1 AND attribute = ANY($2::text[])",
        user_id, list(TRAINING_SETUP))}
    has = _kit_words(library.home_kit(stored.get("equipment")))
    where = library.place(told)
    if f.payload["attribute"] == "training_location" or where:
        if where is None:
            return None, WHERE_TRAIN_QUESTION
        if where == stored.get("training_location"):
            return None, None
        summary = {"gym": "Change where you train to the gym?", "home": "Change where you train to home?",
                   "both": "Change where you train to both the gym and home?"}[where]
        if where == "gym" and has:
            summary += " Your home equipment list stays saved."
        elif where == "home" and not kit_told:
            summary = (f"Change where you train to home, with your {has}?" if has else
                       f"{summary} You'll get bodyweight exercises until you tell me what equipment you have.")
        return {"kind": "change_equipment", "payload": {"training_location": where}, "summary": summary}, None
    kit = library.home_kit(told)
    if not kit:
        return None, HOME_KIT_QUESTION
    if kit == stored.get("equipment"):
        return None, None
    summary = f"Set your home equipment to {_kit_words(kit) or 'none, for bodyweight exercises only'}?"
    if stored.get("equipment"):
        summary += " This replaces your current list."
    return {"kind": "change_equipment", "payload": {"equipment": kit}, "summary": summary}, None


async def _only_safety_holds(conn: asyncpg.Connection, user_id: UUID) -> bool:
    """True when a safety hold is the only health limit chat could relax: an active hold and no unresolved
    injury or pain (a PAR-Q+ yes, a condition or a medicine waits for a doctor, so it does not count)."""
    return await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM movement_restrictions WHERE user_id = $1 AND status = 'active' "
        "AND restriction = 'safety_hold') AND NOT EXISTS (SELECT 1 FROM health_constraints WHERE user_id = $1 "
        "AND voided_at IS NULL AND status <> 'resolved' AND constraint_type = ANY($2::text[]))",
        user_id, list(CHAT_RESOLVABLE))


# Every table record_extracted_fact() may write (db/migrations/0007_functions.sql, allowlist).
FACT_TABLES = ("measurements", "recovery_logs", "symptom_reports", "cardio_sessions", "food_logs",
               "profile_facts", "diet_rules", "health_constraints", "supplements")


def _span_key(table: str, span: str) -> tuple[str, str]:
    return table, " ".join(span.lower().split())


# Columns S6's inputs are read from on a retried turn (NULL for tables without them). Pain needs none: S5 reads
# every stored pain report (active_pain), this message's included.
_S6_COLUMNS = {"status": "text", "active": "boolean"}
_S6_SOURCES = {"health_constraints": {"status"}, "diet_rules": {"active"}}


async def recorded_from(conn: asyncpg.Connection, message_id: UUID) -> list[asyncpg.Record]:
    """Facts already recorded from this message, voided ones included. S3 commits before S9, so a turn
    that failed or was killed after S3 leaves facts and no coaching_events row; its retry (same key) must
    not record them again, and a fact the user has since undone or corrected must not come back."""
    def cols(t: str) -> str:
        return ", ".join(f"{c}::{typ} AS {c}" if c in _S6_SOURCES.get(t, ()) else f"NULL::{typ} AS {c}"
                         for c, typ in _S6_COLUMNS.items())
    sql = " UNION ALL ".join(
        f"SELECT '{t}' AS tbl, id, source_span, voided_at IS NOT NULL AS voided, recorded_at, {cols(t)} "
        f"FROM {t} WHERE source_message_id = $1 AND capture_method = 'chat_extraction'" for t in FACT_TABLES)
    return await conn.fetch(f"SELECT * FROM ({sql}) f ORDER BY recorded_at, tbl", message_id)


def _s6_inputs_from_rows(out: Recorded, prior: list[asyncpg.Record]) -> None:
    """S6's inputs on a retried turn come from what the earlier run stored, never from this run's
    re-extraction: it can word a span differently, and the stored row is what the record says (pain comes
    from the stored rows through S5). Fails closed: an active constraint or diet rule recorded from this message
    counts as a new restriction (the extraction's change kind is not stored)."""
    for r in prior:
        if r["voided"]:                       # undone or corrected since: it no longer says anything
            continue
        if r["tbl"] == "symptom_reports":
            out.symptom_reported = True
            out.symptom_ids.add(r["id"])
        if r["tbl"] == "health_constraints" and r["status"] != "resolved":
            out.restriction_domains.add("training")
        elif r["tbl"] == "diet_rules" and r["active"]:
            out.restriction_domains.add("nutrition")


async def s3_record(conn: asyncpg.Connection, user_id: UUID, message_id: UUID, ex: Extraction | None,
                    cipher: FieldCipher | None, min_conf: float, today: date | None = None,
                    tz: str = "UTC", text: str = "", asked: str = "") -> Recorded:
    """text, asked: this message and the coach's last one, for a pain that names no body part (_place_pain)."""
    out = Recorded()
    born: date | None = None              # read once, only for a stated pain duration
    # Two runs of one message never record at once, and a retry sees what an earlier run committed.
    # Checked even when S2 failed: an earlier run's facts are saved, and the turn must not say otherwise.
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('s3:' || $1::text, 0))", str(message_id))
    prior = await recorded_from(conn, message_id)
    out.earlier_run = bool(prior)
    _s6_inputs_from_rows(out, prior)
    unmatched: dict[tuple[str, str], list[asyncpg.Record]] = {}
    for r in prior:
        unmatched.setdefault(_span_key(r["tbl"], r["source_span"]), []).append(r)
    if ex is None:
        _receipts_for_unmatched(out, unmatched)
        return out
    only_holds: bool | None = None
    kit_told = any(_is_setup(f) and f.payload["attribute"] == "equipment" and not f.hypothetical
                   and f.confidence >= min_conf and library.home_kit(f.payload.get("value")) for f in ex.facts)
    for f in ex.facts:
        if f.hypothetical:
            continue                                  # what-ifs and targets are never facts
        if f.confidence < min_conf:
            out.clarifications.append(f'Just to check, did you mean "{f.span.strip()}"?')
            continue
        if (prior and f.change == "relax_or_reset" and f.table in ("health_constraints", "symptom_reports")
                and unmatched.get(_span_key("symptom_reports", f.span))):
            # the earlier run recorded this as a pain score (_pain_gone): reuse that row below, ask nothing
            f = f.model_copy(update={"table": "symptom_reports", "change": "log"})
        if _is_setup(f):
            c, ask = await _setup_card(conn, user_id, f, kit_told)
            if c and c not in out.confirmations:
                out.confirmations.append(c)
            if ask and ask not in out.clarifications:
                out.clarifications.append(ask)
            continue
        if f.change == "relax_or_reset" or f.table == "goals":
            c = await _confirmation_for(conn, user_id, f)
            if c:
                out.confirmations.append(c)
                continue
            gone, ask = (await _pain_gone(conn, user_id, f)
                         if f.table in ("health_constraints", "symptom_reports") and f.change == "relax_or_reset"
                         else (None, None))
            if ask:
                out.clarifications.append(ask)
                continue
            if gone is not None:
                f = gone                                   # recorded below as pain 0 for that region
            elif f.table in ("health_constraints", "symptom_reports"):
                if only_holds is None:
                    only_holds = await _only_safety_holds(conn, user_id)
                if only_holds:
                    # "I feel fine now" during a hold: the only thing it could relax is the hold, which no
                    # chat can lift (lift_hold_cards). Asking "which item did you mean?" has no answer.
                    continue
            if gone is None:
                out.clarifications.append(f'Which item did you mean by "{f.span.strip()}"?')
                continue
        payload = dict(f.payload)
        ask_score = payload.pop(ASK_SCORE, False)
        if f.table == "profile_facts" and payload.get("attribute") in FORM_ONLY_ATTRIBUTES:
            log.warning("s3_record: %s is set by the onboarding form only", payload.get("attribute"))
            continue
        payload.pop("description_enc", None)     # only ciphertext made here may reach that column
        if "description" in payload and f.table in ("health_constraints", "symptom_reports"):
            described = str(payload.pop("description"))      # not `text`: that is the user's message
            if cipher is not None:
                payload["description_enc"] = FieldCipher.as_pg_bytea_literal(cipher.encrypt(described))
            else:   # only the dev provider may run without FERNET_KEY (app.auth.startup_problems)
                log.warning("s3_record: no FERNET_KEY, %s description not stored", f.table)
        # defaults use the user's own clock: a 00:30 log in India must not land on the previous day
        now_iso = datetime.now(ZoneInfo(tz)).isoformat()
        today_iso = (today or datetime.now(ZoneInfo(tz)).date()).isoformat()
        if f.table == "measurements":
            if payload.get("metric") in ("weight", "bodyweight", "body weight"):
                payload["metric"] = "body_weight"
            if not payload.get("measured_at"):
                payload["measured_at"] = now_iso
            if not payload.get("local_date"):
                payload["local_date"] = today_iso
        elif f.table == "recovery_logs":
            for name in [n for n in WELLNESS_QUESTIONS if payload.get(n) is not None]:
                score = recovery.to_five(name, payload.pop(name), text or f.span)
                if score is None:                 # the rest of the log is still stored
                    out.clarifications.append(WELLNESS_QUESTIONS[name])
                else:
                    payload[name] = score
            if not any(v is not None for k, v in payload.items() if k != "local_date"):
                continue
            if not payload.get("local_date"):
                payload["local_date"] = today_iso
        elif f.table == "food_logs":
            payload = {k: v for k, v in payload.items() if k not in meals.PHONE_ONLY}      # never a note, key or link
            if not payload.get("eaten_at"):
                payload["eaten_at"] = now_iso
            if not payload.get("local_date"):
                payload["local_date"] = today_iso
        elif f.table == "cardio_sessions":
            if not payload.get("started_at"):
                payload["started_at"] = now_iso
            said = text or f.span
            kind = cardio.activity(payload.get("modality"), f.span, said, asked)
            alone = sum(x.table == "cardio_sessions" and not x.hypothetical for x in ex.facts) == 1
            mins = cardio.minutes(payload.get("duration_min"), f.span, said, alone)
            if mins is None and not prior:            # the database needs them, and only the user may give them
                out.clarifications.append(cardio.minutes_question(kind))
                continue
            payload = {k: v for k, v in payload.items() if k in cardio.CHAT_FIELDS}     # never a note, key or session
            payload.update(modality=kind, duration_min=mins, intensity=cardio.effort(payload.get("intensity")))
        elif f.table == "symptom_reports":
            if not payload.get("reported_at"):
                payload["reported_at"] = now_iso
            payload = pain_payload(payload)
            region = payload.get("body_region")
            if not prior and (not isinstance(region, str) or health.display_region(region) is None):
                place, ask = await _place_pain(conn, user_id, payload.get("kind"), text or f.span, asked)
                if ask:
                    out.clarifications.append(ask)
                    out.pain_unclear = True       # not stored, but S6 still speaks for the pains already active
                    continue
                if place:
                    payload["body_region"] = place
        if f.table in ("symptom_reports", "health_constraints"):
            # onset: a date only ever comes from the duration the user stated (never a date from S2), counted back
            # from the day the report is about, so it can never fall after it (0019's CHECK would drop the report)
            payload.pop("onset_date", None)
            days = payload.pop("duration_days", None)
            if days is not None:
                about = _local_day(payload.get("reported_at"), tz, date.fromisoformat(today_iso))
                if born is None:
                    born = await conn.fetchval("SELECT birth_date FROM users WHERE id = $1", user_id)
                onset = health.stated_onset(days, about, born)
                if onset is not None:
                    payload["onset_date"] = onset.isoformat()
        if f.table == "diet_rules" and not prior:
            rule = diet.normalise_rule(payload)
            if rule is None:                          # a shape S4 could not read is never stored
                log.warning("s3_record: diet rule not understood")
                out.clarifications.append(f'Could you say that again: "{f.span.strip()}"?')
                continue
            payload = rule
        if f.table == "health_constraints":
            payload.setdefault("status", "active")
            payload.setdefault("description_enc", FieldCipher.as_pg_bytea_literal(b""))
        if prior:
            # An earlier run of this turn already recorded the message's facts (S3 is one transaction:
            # all of them or none). Reuse the matching row and record nothing new, even if this run's
            # extraction found something the first did not.
            same = unmatched.get(_span_key(f.table, f.span))
            if not same:
                repeat = await _same_weigh_in(conn, user_id, payload) if f.table == "measurements" else None
                if repeat is not None:                # the earlier run stored nothing for it either
                    out.receipts.append({"table": f.table, "id": str(repeat), "summary": _receipt_summary(f)})
                    continue
                log.info("s3_record: %s (%s) not recorded again on a retried turn", f.table, f.span)
                continue
            r = same.pop(0)
            if r["voided"]:                           # undone or corrected since then: stays that way
                continue
            fid = r["id"]
        elif f.table == "measurements" and (repeat := await _same_weigh_in(conn, user_id, payload)) is not None:
            fid = repeat                              # told twice: one weigh-in, still shown as logged
        else:
            try:
                async with conn.transaction():          # savepoint: one bad fact never aborts the rest
                    fid = await conn.fetchval("SELECT record_extracted_fact($1, $2, $3::jsonb, $4, $5)",
                                              user_id, f.table, payload, message_id, f.span)
            except (asyncpg.CheckViolationError, asyncpg.InvalidTextRepresentationError,
                    asyncpg.DataError, asyncpg.RaiseError, asyncpg.InsufficientPrivilegeError,
                    asyncpg.NotNullViolationError) as exc:
                log.warning("s3_record skipped %s (%s): %s", f.table, f.span, exc)
                out.clarifications.append(f'Could you say that again: "{f.span.strip()}"?')
                continue
        out.receipts.append({"table": f.table, "id": str(fid), "summary": _receipt_summary(f)})
        unclear = False
        if f.table == "symptom_reports":       # asked from the stored row: a retry's re-extraction may differ
            row = await conn.fetchrow("SELECT kind, intensity, quality, body_region FROM symptom_reports "
                                      "WHERE id = $1", fid)
            ask = pain_question(dict(row)) if row else None
            if ask_score and row and row["intensity"] is None:
                out.pain_unclear = True
                if row["quality"] not in health.FLAGGING_QUALITIES:
                    ask = plain_score_question(row["body_region"])
            if ask:
                out.clarifications.append(ask)
            # "my knee hurts" or "a dull ache" with no score: no change to the plan until it is clear (decided 19 Dec)
            unclear = bool(row) and row["intensity"] is None and row["quality"] not in health.FLAGGING_QUALITIES
        if prior:
            continue                          # S6's inputs came from the stored rows (_s6_inputs_from_rows)
        if f.change == "new_restriction" and not unclear:
            out.restriction_domains.add("nutrition" if f.table == "diet_rules" else "training")
        if f.table == "symptom_reports":
            out.symptom_reported = True
            out.symptom_ids.add(fid)
    _receipts_for_unmatched(out, unmatched)
    out.severe_pain = bool(await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM symptom_reports WHERE source_message_id = $1 AND voided_at IS NULL "
        "AND kind = 'pain' AND intensity >= $2)", message_id, safety.SEVERE_PAIN_FROM))
    return out


def _receipts_for_unmatched(out: Recorded, unmatched: dict[tuple[str, str], list[asyncpg.Record]]) -> None:
    """Receipts for facts the earlier run recorded and this run did not extract (or could not: S2 failed)."""
    for rows in unmatched.values():
        out.receipts += [{"table": r["tbl"], "id": str(r["id"]), "summary": r["source_span"].strip()}
                         for r in rows if not r["voided"]]


HOLD_SYMPTOMS = {"BREATHING": "trouble breathing", "WEAKNESS": "sudden weakness"}


# Holds the workout logger adds (0028 workout_safety_event): pain on a set, or a note
LOGGER_HOLDS = {"SET_SEVERE_PAIN": "severe pain logged in a workout", "SET_CHEST_PAIN": "chest pain logged in a workout",
                "SET_HEAD_PAIN": "head pain logged in a workout", "NOTE_SEVERE_PAIN": "severe pain in a workout note",
                "CARDIO_SEVERE_PAIN": "severe pain logged during cardio", "CARDIO_CHEST_PAIN": "chest pain logged during cardio",
                "CARDIO_HEAD_PAIN": "head pain logged during cardio", "MEAL_SEVERE_PAIN": "severe pain in a meal entry"}


def _hold_symptoms(reason_code: str) -> str:
    parts = reason_code.split(",")
    codes = [c.removeprefix("S1_") for c in parts if c.startswith("S1_")]
    said = [HOLD_SYMPTOMS.get(c, c.replace("_", " ").lower()) for c in codes]
    if said and ("NOTE" in parts or "MEAL" in parts):
        said[-1] += " in a meal entry" if "MEAL" in parts else " in a workout note"
    return ", ".join([*said, *(LOGGER_HOLDS[c] for c in parts if c in LOGGER_HOLDS)]) or "a symptom you described"


async def lift_hold_cards(conn: asyncpg.Connection, user_id: UUID, text: str, ex: Extraction | None,
                          gate: safety.GateResult, min_conf: float, tz: str) -> list[dict[str, Any]]:
    """One Confirm card per active safety hold when the user says a doctor has checked them. One each,
    because a check-up for one symptom says nothing about another. Creating a card changes nothing:
    only apply_confirmation() lifts a hold."""
    mc = ex.medical_check if ex else None
    if mc is None or mc.confidence < min_conf or not safety.may_offer_lift(
            text, mc.span, mc.status, mc.subject, gate.level):
        return []
    rows = await conn.fetch(
        "SELECT m.id, m.reason_code, e.occurred_at FROM movement_restrictions m "
        "JOIN coaching_events e ON e.id = m.event_id "
        "WHERE m.user_id = $1 AND m.status = 'active' AND m.restriction = 'safety_hold' ORDER BY e.occurred_at", user_id)
    cards = []
    for r in rows:
        day = r["occurred_at"].astimezone(ZoneInfo(tz)).strftime("%d %b %Y").lstrip("0")
        cards.append({"kind": "lift_hold", "payload": {"restriction_id": str(r["id"])},
                      "summary": f"Lift the safety hold set on {day} ({_hold_symptoms(r['reason_code'])})? "
                                 "Confirm only if a doctor has checked this."})
    return cards


async def clearance_cards(conn: asyncpg.Connection, user_id: UUID, text: str, ex: Extraction | None,
                          gate: safety.GateResult, min_conf: float) -> list[dict[str, Any]]:
    """The doctor-clearance step (spec §3 stage 5; decided 19 Dec 2026: the user confirms a card). One Confirm card
    per pending parq_positive when the user says a doctor has checked or cleared them: the same † policy as
    lift_hold_cards (safety.may_offer_lift; never on a red turn). Creating a card changes nothing: only
    apply_confirmation() resolves the parq_positive (0018 refuses any other way)."""
    mc = ex.medical_check if ex else None
    if mc is None or mc.confidence < min_conf or not safety.may_offer_lift(
            text, mc.span, mc.status, mc.subject, gate.level):
        return []
    rows = await conn.fetch(
        "SELECT lineage_id FROM health_constraints WHERE user_id = $1 AND voided_at IS NULL "
        "AND constraint_type = 'parq_positive' AND status <> 'resolved' ORDER BY recorded_at, id", user_id)
    if not rows:
        return []
    parq = await conn.fetchval("SELECT value FROM profile_current WHERE user_id = $1 AND attribute = 'parq_answers'",
                               user_id)
    pregnant = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM health_constraints WHERE user_id = $1 AND "
                                   "voided_at IS NULL AND constraint_type = 'pregnancy' AND status <> 'resolved')",
                                   user_id)
    flagged = health.screen_summary(parq, pregnant)
    return [{"kind": "confirm_clearance", "payload": {"constraint_lineage_id": str(r["lineage_id"])},
             "summary": f"Your health screen flagged {flagged}. Has a doctor since cleared you to exercise on "
                        "your own? Confirm only if they have: until then I won't add or increase any training."}
            for r in rows]


# ---------- S5 ----------

@dataclass
class Computed:
    readiness: recovery.ReadinessResult
    trend: progress.Trend | None
    trend_series: str | None
    progressions: list[training.Progression] = field(default_factory=list)
    pain_flags: list[str] = field(default_factory=list)          # active_pain: movements pain still stops
    pain_referrals: list[dict[str, Any]] = field(default_factory=list)   # {"region", "reasons"} (health.referral_reasons)
    active_pain: list[dict[str, Any]] = field(default_factory=list)      # health.active_pain, as S5 read it


def pain_referrals(active: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """One referral per region named in a reply (None: no body part was given), with every reason any of its pains
    gives and the reports behind it (the stored referral's based_on). eased: every one that got worse has gone down
    since, so it is not "getting worse"; the referral stays (decided 21 Dec)."""
    out: dict[str | None, dict[str, Any]] = {}
    for a in active:
        if reasons := health.referral_reasons(a, now):
            o = out.setdefault(health.display_region(a["region_said"]), {"reasons": set(), "report_ids": [], "eased": []})
            o["reasons"] |= set(reasons)
            o["eased"] += [bool(a.get("eased"))] if "worse" in reasons else []
            o["report_ids"] += [i for i in a["report_ids"] if i not in o["report_ids"]]
    return [{"region": r, "reasons": sorted(o["reasons"]), "report_ids": o["report_ids"],
             **({"eased": True} if o["eased"] and all(o["eased"]) else {})} for r, o in out.items()]


async def s5_compute(conn: asyncpg.Connection, user_id: UUID, today: date, experience: str | None,
                     session_id: UUID | None = None, in_deficit: bool = False,
                     now: datetime | None = None) -> Computed:
    rec = await today_recovery(conn, user_id, today)
    progs: list[training.Progression] = []
    streak = 0
    if session_id is not None:
        progs, streak = await _session_progressions(conn, user_id, session_id, experience or "beginner", in_deficit)
    ready = recovery.readiness(recovery.RecoveryInputs(
        sleep_hours=float(rec["sleep_hours"]) if rec.get("sleep_hours") is not None else None,
        sleep_fragmented=rec.get("sleep_fragmented"), energy=rec.get("energy"), stress=rec.get("stress"),
        max_soreness_planned_muscles=rec.get("max_soreness"), volume_drop_streak=streak))
    if session_id is not None and ready.level is not Readiness.GREEN:
        progs = [training.Progression(Decision.MAINTAIN, ("READINESS_NOT_GREEN",), p.next_target) for p in progs]
    series = await weight_points(conn, user_id, today)
    pick = progress.pick_series(series)
    trend = None
    if pick:
        trend = progress.weight_trend([progress.WeightPoint(d, v, pick) for d, v in series[pick]], today)
    active = await active_pain(conn, user_id)
    pain = [flag for a in active for flag in a["flags"]]
    return Computed(ready, trend, pick, progs, list(dict.fromkeys(pain)), pain_referrals(active, now or datetime.now(timezone.utc)),
                    active_pain=active)


async def _session_progressions(conn, user_id: UUID, session_id: UUID, experience: str,
                                in_deficit: bool) -> tuple[list[training.Progression], int]:
    cur = await conn.fetchrow("SELECT started_at, plan_session_id FROM workout_sessions WHERE id = $1", session_id)
    rows = await conn.fetch(
        "SELECT se.exercise_id, e.load_type, e.load_increment_kg, e.load_mode, "
        "coalesce(e.implement_count, 1) AS implements, pe.sets, pe.rep_low, pe.rep_high, pe.target_rir, "
        "pe.load_kg, pe.stack_slab, pe.target_seconds FROM session_exercises se JOIN exercises e ON e.id = se.exercise_id "
        "JOIN plan_exercises pe ON pe.id = se.plan_exercise_id WHERE se.session_id = $1 AND se.voided_at IS NULL",
        session_id)
    cur_ex = {r["exercise_id"] for r in rows}
    since = cur["started_at"] - timedelta(days=training.RULES["comparable_window_days"])
    progs, streak = [], 0
    for r in rows:
        hist_rows = await conn.fetch(
            "SELECT ws.id, ws.started_at, ws.plan_session_id, es.reps, es.load_kg, es.load_unit, es.stack_slab, es.rir, es.duration_seconds, "
            "es.pain_score, es.is_warmup, es.completed FROM workout_sessions ws "
            "JOIN session_exercises se ON se.session_id = ws.id JOIN exercise_sets es ON es.session_exercise_id = se.id "
            "WHERE ws.user_id = $1 AND ws.voided_at IS NULL AND se.voided_at IS NULL AND es.voided_at IS NULL "
            "AND (ws.status = 'completed' OR ws.id = $5) AND se.exercise_id = $2 AND ws.started_at >= $3 "
            "AND ws.started_at <= $4 ORDER BY ws.started_at DESC, es.set_index", user_id, r["exercise_id"], since,
            cur["started_at"], session_id)       # finished sessions only, and the one being judged (decided 22 Dec)
        # How the machine they used last is marked. A slab number and a weight cannot be compared, so on a
        # change between the two, earlier sets with the other marking are left out of the history.
        unit = hist_rows[0]["load_unit"] if hist_rows else "kg"
        slabs = unit == "slab"
        sessions: dict[UUID, list] = {}
        for h in (h for h in hist_rows if (h["load_unit"] == "slab") == slabs):
            sessions.setdefault(h["id"], []).append(h)
        history = []
        for sid, sets in sessions.items():
            other_ex = {x["exercise_id"] for x in await conn.fetch(
                "SELECT exercise_id FROM session_exercises WHERE session_id = $1 AND voided_at IS NULL", sid)}
            if sid != session_id and not training.is_comparable(
                    cur_ex, other_ex, cur["started_at"].date(), sets[0]["started_at"].date(),
                    same_template=sets[0]["plan_session_id"] == cur["plan_session_id"] and cur["plan_session_id"] is not None):
                continue
            history.append(training.SessionLog(sets[0]["started_at"].date(), tuple(
                training.SetLog(reps=s["reps"], load_kg=float(s["load_kg"]) if s["load_kg"] is not None else None,
                                rir=s["rir"], duration_s=s["duration_seconds"], pain_score=s["pain_score"],
                                is_warmup=s["is_warmup"], completed=s["completed"], slab=s["stack_slab"]) for s in sets)))
        target = training.Target(
            load_type=r["load_type"], sets=r["sets"], rep_low=r["rep_low"], rep_high=r["rep_high"],
            target_rir=r["target_rir"], load_kg=float(r["load_kg"]) if r["load_kg"] is not None and not slabs else None,
            increment_kg=float(r["load_increment_kg"]) if r["load_increment_kg"] is not None else None,
            target_seconds=r["target_seconds"], load_mode=r["load_mode"], implements=r["implements"],
            load_unit=unit, slab=r["stack_slab"] if slabs else None)
        streak = max(streak, training.volume_drop_streak(history))
        progs.append(training.next_targets(target, history, experience, Readiness.GREEN, in_deficit))
    return progs, streak


# ---------- S6 ----------

RECOVERY_OR_TRAINING = {"recovery_logs", "cardio_sessions"}      # the tables chat stores such facts in


def advice_said(decisions: list[dict[str, Any]]) -> set[tuple[str, ...]]:
    """The pain advice in some stored decisions: each movement to swap, and each reason to see someone per region."""
    out: set[tuple[str, ...]] = set()
    for c in (c for d in decisions for c in d.get("proposed_changes") or []):
        if c.get("type") == "substitution":
            out.add(("swap", c.get("pattern")))
        elif c.get("type") == "referral":
            out |= {("see", c.get("region"), why) for why in c.get("reasons") or []}
    return out


async def pain_advice_due(conn: asyncpg.Connection, user_id: UUID, comp: Computed, rec: Recorded, today: date, tz: str,
                          paused: bool) -> bool:
    """Should this reply give the active pain's advice, whatever S2 called the message (decided 21 Dec 2026)? Yes when
    the message told something about recovery or training, or when some of it is in none of today's chat replies (the
    user's own day). paused: a safety hold or a pending clearance, when only the advice to see someone can be given."""
    due = {("see", p["region"], why) for p in comp.pain_referrals for why in p["reasons"]}
    if not paused:
        due |= {("swap", p) for p in comp.pain_flags}
    if not due:
        return False
    if any(r["table"] in RECOVERY_OR_TRAINING for r in rec.receipts) or any(
            q in WELLNESS_QUESTIONS.values() or cardio.is_minutes_question(q) for q in rec.clarifications):
        return True
    rows = await conn.fetch("SELECT domain_decisions FROM coaching_events WHERE user_id = $1 AND trigger_type = 'chat' "
                            "AND occurred_at >= $2", user_id, datetime.combine(today, datetime.min.time(), ZoneInfo(tz)))
    return bool(due - advice_said([d for r in rows for d in r["domain_decisions"] or []]))


def s6_decide(intents: list[str], gate: safety.GateResult, comp: Computed, rec: Recorded,
              weekly: dict[str, Any] | None = None, *, safety_hold: bool, nutrition_mode: str,
              clearance_pending: bool, pregnant: bool, ed: eating.EdGate = eating.NO_SIGNAL,
              advice_due: bool = False) -> list[DomainDecision]:
    """safety_hold, nutrition_mode, clearance_pending and pregnant have no default on purpose: a caller that forgets one must fail,
    not ignore the hold or give a supportive user standard nutrition rules (the weekly review's
    calorie target_change included).
    Compensatory exercise adds a cardio decision only on a signal turn: a weak cue alone (S2 silent)
    is no signal, and "extra cardio" talk on its own is ordinary training talk."""
    x = DecideInputs(intents=intents, safety_level=gate.level, safety_hold=safety_hold,
                     clearance_pending=clearance_pending, pregnant=pregnant, readiness=comp.readiness.level,
                     pain_flags=comp.pain_flags,          # S5 reads every stored report, this turn's included
                     constraint_changed=rec.restriction_domains,
                     progressions=comp.progressions, nutrition_mode=nutrition_mode, eating_signal=ed.signal,
                     compensatory_exercise=ed.signal and ed.compensatory_exercise,
                     pain_referrals=comp.pain_referrals, symptom_reported=rec.symptom_reported,
                     pain_unclear=rec.pain_unclear, pain_advice_due=advice_due)
    if "progress_question" in intents and (comp.trend is None or comp.trend.status != "ok"):
        x.insufficient.add("nutrition")
    if weekly:
        x.weekly_review = True
        x.__dict__.update(weekly)
    return decide(x)
