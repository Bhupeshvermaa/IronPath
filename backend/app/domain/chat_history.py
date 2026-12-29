"""What of an old chat message may be read again today (decided 29 Dec 2026). A reply was checked against the day it was
written: since then supportive mode may have begun, or the targets may be paused. Checked on every read, never stored, so a
message comes back when the mode ends. A message that may not be read is hidden whole: one sentence taken out could leave
"eat that every day". It rather hides too much, but never the fixed safety and support texts."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Literal

from .validate import _CALORIES, _LOSS_RATE, _MACRO, _SENTENCE, _plain, SUPPORTIVE_WORDING, _unexcused, supportive_numbers

Shown = Literal["all", "calories_only", "none"]
HIDDEN_TEXT = "This message is hidden for now."

# A number with no unit that may be calories ("stay on 1,750", "had 1200 today"). Not a year after a month, nor 112.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_YEAR = re.compile(rf"\b{_MONTH}\.?,?\s+(?:19|20)\d\d\b", re.I)
_BARE = re.compile(r"(?<![\w.,:/-])(?!112\b)\d[\d,]{2,}(?:\.\d+)?(?![\d:/])"
                   r"(?!\s*(?:steps|kms?|m|metres|meters|ml|l|g|gms?|grams?|mg|mcg|iu|kgs?|kilos?|lbs?|pounds?|reps|bpm|sec|seconds|mins?|minutes|rs|rupees)\b)", re.I)
# † Body weight: the dashboard leaves it out in supportive mode. A load in a sentence with "weight" is hidden with it.
_KG = re.compile(r"\d\s*-?\s*(?:kgs?|kilos?|kilograms?|lbs?|pounds?|stone|किलो)(?![a-z])", re.I)
_WEIGHT = re.compile(r"\b(?:weigh\w*|body\s*weight|bw|scales?|w[ae]ight|[vw]a[jz]h?an|wazn|los[et]|losing|loss|gain\w*|dropped|down to|up to"
                     r"|i\s*(?:am|['’]?m|was)|you\s*(?:are|['’]re|were))\b|वज़?न", re.I)
_WEIGHT_SAID = re.compile(r"\b(?:weigh\w*|body\s*weight|[vw]a[jz]h?an|wazn)\b[^.!?\n]{0,25}?\d{2,3}(?:\.\d+)?(?!\s*(?:min|sec|reps|sets|steps|days?|weeks?|%))", re.I)
_MACROS = re.compile(rf"\b{_MACRO}\b", re.I)


def _bare(text: str) -> bool:
    return bool(_BARE.search(_YEAR.sub(" ", text)))


def _body_weight(text: str) -> bool:
    return any(_KG.search(s) and _WEIGHT.search(s) or _WEIGHT_SAID.search(s) for s in _SENTENCE.split(_plain(text)))


def _barred(text: str, *, mine: bool, supportive: bool, part: Shown) -> bool:
    """mine: the user's own words. Those are left out in supportive mode only, and never for their wording."""
    if supportive:
        return bool(supportive_numbers(text) or _bare(text) or _body_weight(text)
                    or not mine and any(True for _ in _unexcused(text, SUPPORTIVE_WORDING)))
    if mine or part == "all":
        return False
    figures = [q for q in supportive_numbers(text) if not _LOSS_RATE.search(q) or re.search(r"\bg|gram", q, re.I)]   # the weight trend stays
    if part == "none":
        return bool(figures) or _bare(text)
    return any(not _CALORIES.search(q) for q in figures)


def shown_message(text: str, *, supportive: bool, weighed: bool = False) -> str | None:
    """The user's own message, or None: hidden. weighed: a body weight was stored from it, whatever its words were."""
    return None if supportive and weighed or _barred(text, mine=True, supportive=supportive, part="all") else text


def shown_reply(reply: dict[str, Any], *, supportive: bool, part: Shown, weights: Iterable[str] = ()) -> dict[str, Any]:
    """The stored reply as it may be read now, in the same shape. `hidden` is set when its words are left out. A red reply is a
    fixed text and always stays, like the support and relief cards. What was saved are the user's words: each is judged alone.
    weights: the ids of stored body weights."""
    weights = set(weights)
    receipts = [r for r in reply.get("receipts") or [] if not (supportive and str(r.get("id")) in weights)
                and not _barred(r.get("summary") or "", mine=True, supportive=supportive, part=part)]
    words = [t for t in (reply.get("message_markdown"), reply.get("question")) if t]
    if reply.get("safety_level") == "red" or not any(_barred(t, mine=False, supportive=supportive, part=part) for t in words):
        return {**reply, "receipts": receipts, "hidden": False}
    return {**reply, "message_markdown": HIDDEN_TEXT, "question": None, "receipts": receipts, "hidden": True}
