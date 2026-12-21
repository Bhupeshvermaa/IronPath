"""A cardio session as the database takes it (0004's CHECKs), from the words S2 gives (decided 21 Dec 2026: "walking"
was refused, so the walk was lost). † Word lists: add a row to tests/test_cardio_words.py for every change."""
from __future__ import annotations

import re
from typing import Any

# How each activity is named in the minutes question, which carries it to the answer ("30")
LABELS = {"walk": "walk", "incline_walk": "incline walk", "run": "run", "cycle": "bike ride", "swim": "swim",
          "cross_trainer": "cross-trainer session", "stair": "stair session", "other": "activity"}
_ACTIVITY = {
    "walk": r"walk(?:s|ed|ing)?|stroll(?:s|ed|ing)?", "run": r"runs?|ran|running|jog(?:s|ged|ging)?|sprint(?:s|ed|ing)?",
    "cycle": r"(?:bi)?cycl(?:e|es|ed|ing)|bik(?:e|es|ed|ing)|spin(?:ning)?", "swim": r"sw[iau]m(?:s|ming)?",
    "cross_trainer": r"elliptical|cross[ -]?trainers?", "stair": r"stairs?(?:master)?|stepper",
}
_KIND = {k: re.compile(rf"\b(?:{words})\b") for k, words in _ACTIVITY.items()}
_EFFORT = {"easy": {"easy", "light", "gentle", "slow", "low", "relaxed"}, "moderate": {"moderate", "medium", "steady"},
           "hard": {"hard", "intense", "vigorous", "high", "tough"}}

_NUMBER = r"(?:\d+(?:\.\d+)?|two|three|five|ten|fifteen|twenty|thirty|forty|forty[ -]five|fifty|sixty|ninety)"
_NOT_MINUTES = re.compile(
    rf"\b\d{{1,2}}:\d\d\b|\b{_NUMBER}[ -]*(?:k|kms?|kilomet(?:er|re)s?|miles?|met(?:er|re)s?|steps?|laps?|floors?|flights?|"
    r"kgs?|kcals?|calories|cals?|am|pm|days?|weeks?|times)\b|\b\d+(?:st|nd|rd|th)\b|\d+(?:\.\d+)? ?%")
_TIME = re.compile(rf"\b{_NUMBER}(?=\b|[a-z])|\b(?:an|one|half|quarter|couple)\b[^.,;!?]{{0,12}}\b(?:hours?|hrs?)\b|\bhour and\b")
_MINUTES = re.compile(r"(\d+(?:\.\d+)?)\s*(?:m|mins?|minutes?)?")
_ONLY_A_TIME = re.compile(
    rf"(?:{_NUMBER}|m|mins?|minutes?|h|hours?|hrs?|an?|one|half|quarter|of|and|it|its|it's|was|for|about|around|maybe|"
    r"roughly|like|just|only|nearly|almost|probably|i|think|the|ish|or|so|to|say)")
DAY_MINUTES = 24 * 60

_QUESTION = 'How many minutes was your {}? For example, "20 minutes".'
_ASKED = re.compile(r"How many minutes was your ([a-z -]+)\? For example")


def _kinds(words: Any) -> set[str]:
    low = str(words or "").lower().replace("_", " ")
    return {k for k, r in _KIND.items() if r.search(low)}


def _one(kinds: set[str], words: Any) -> str:
    kind = next(iter(kinds)) if len(kinds) == 1 else "other"             # "a run and a walk" in one fact: not guessed
    return "incline_walk" if kind == "walk" and "incline" in str(words).lower() else kind


def activity(word: Any, span: str, text: str, asked: str = "") -> str:
    """The activity as stored: a bare answer to the minutes question is about the activity it named; else the user's own
    words, else S2's word. A treadmill alone could be a walk or a run, and an unknown word is `other`; the span keeps
    what the user said."""
    told = _ASKED.search(asked)
    if told and only_a_time(text):
        return next((k for k, label in LABELS.items() if label == told.group(1)), "other")
    if said := _kinds(span):
        return _one(said, span)
    if "treadmill" in span.lower():
        return "other"
    return _one(_kinds(word), f"{word} {span}")


def only_a_time(text: str) -> bool:
    words = re.findall(r"[a-z']+|\d+(?:\.\d+)?", text.lower().replace("’", "'"))
    return bool(words) and all(_ONLY_A_TIME.fullmatch(w) for w in words)


def effort(word: Any) -> str | None:
    words = re.findall(r"[a-z]+", str(word or "").lower())
    found = {level for level, known in _EFFORT.items() if known & set(words)}
    return found.pop() if len(found) == 1 else None


def tells_a_time(text: str) -> bool:
    """Does the text give a length of time? A distance, a step count or a clock time does not."""
    return bool(_TIME.search(_NOT_MINUTES.sub(" ; ", text.lower())))


def minutes(value: Any, span: str, text: str, alone: bool) -> float | None:
    """S2's minutes, only when the user gave a time: in the words of this session, or anywhere in the message when it is
    the only session (alone). None: ask."""
    if not (tells_a_time(span) or (alone and tells_a_time(text))) or isinstance(value, bool):
        return None
    m = _MINUTES.fullmatch(str(value).strip().lower())
    n = float(m.group(1)) if m else 0.0
    return n if 0 < n <= DAY_MINUTES else None


def minutes_question(kind: str) -> str:
    return _QUESTION.format(LABELS[kind])


def is_minutes_question(text: str) -> bool:
    return bool(_ASKED.search(text))


# What chat may store about a cardio session (S3): never a note, an idempotency key or a workout session.
CHAT_FIELDS = ("modality", "started_at", "duration_min", "distance_km", "incline_pct", "speed_kmh", "intensity")
INTENSITIES = ("easy", "moderate", "hard")


def weekly_load(sessions: list[tuple[str | None, float]]) -> dict[str, float]:
    """Spec §1B: minutes by intensity over the sessions given (the caller picks the 7 days); walks and swims count.
    A session told with no intensity is counted as unspecified, never guessed."""
    out = {k: 0.0 for k in (*INTENSITIES, "unspecified")}
    for intensity, minutes in sessions:
        out[intensity if intensity in INTENSITIES else "unspecified"] += float(minutes)
    return {**{k: round(v, 1) for k, v in out.items()}, "total": round(sum(out.values()), 1)}
