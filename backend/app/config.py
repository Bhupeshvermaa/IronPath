"""Runtime settings, read from the environment once at startup.

backend/.env is loaded automatically on import (so `uvicorn --reload` picks it up on every
restart without `source .env`). Variables already set in the environment always win, so the
shell, CI and pytest can override any value. Set IRONPATH_SKIP_DOTENV=1 to skip the file.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .llm.prompts import PROMPT_VERSION

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def load_dotenv(path: Path = ENV_FILE) -> list[str]:
    """Set KEY=VALUE lines from `path` into os.environ unless the key is already set.
    Returns the keys it set (names only; values are never logged)."""
    if os.environ.get("IRONPATH_SKIP_DOTENV") == "1" or not path.is_file():
        return []
    loaded = []
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


DOTENV_KEYS = load_dotenv()

# † Placeholder until the support contacts have expert review: it names no helpline on purpose.
DEFAULT_SUPPORT_RESOURCES_TEXT = (
    "Support contacts for eating concerns are awaiting expert review and will be listed here before the "
    "pilot. Until then, please talk to a doctor or a mental-health professional you trust about how eating "
    "has been feeling. If you ever feel unsafe, contact your local emergency number.")


def environment_name(value: str | None = None) -> str:
    """IRONPATH_ENV (or a value given in its place) as every check compares it: "Production " is production. The one reader."""
    return (os.environ.get("IRONPATH_ENV", "") if value is None else value).strip().lower() or "development"


def doctor_step() -> bool:
    """Whether a yes on the health questions waits for a doctor's OK before training. Off for now in development (decided
    28 Dec 2026); IRONPATH_DOCTOR_STEP=1 turns it on. Always on in every other environment, whatever that says. The yes is
    stored either way, so it counts again the moment this is on. The one reader."""
    return environment_name() != "development" or os.environ.get("IRONPATH_DOCTOR_STEP", "").strip() == "1"


def cors_origins(raw: str | None = None, environment: str | None = None) -> tuple[str, ...]:
    """The web pages that may call this API from a browser: IRONPATH_CORS_ORIGINS, comma-separated. Not set: the local
    frontend in development, none anywhere else. app.auth.startup_problems refuses an unsafe list."""
    raw = os.environ.get("IRONPATH_CORS_ORIGINS", "") if raw is None else raw
    given = tuple(dict.fromkeys(o.strip() for o in raw.split(",") if o.strip()))
    return given or (("http://localhost:3000",) if environment_name(environment) == "development" else ())


@dataclass(frozen=True)
class Settings:
    # Without DATABASE_URL: the local docker-compose Postgres (port 5433). backend/.env (from .env.example)
    # carries the service login's password.
    database_url: str = field(default_factory=lambda: os.environ.get(
        "DATABASE_URL", "postgresql://ironpath_service@localhost:5433/ironpath"))
    redis_url: str = field(default_factory=lambda: os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
    fernet_key: str = field(default_factory=lambda: os.environ.get("FERNET_KEY", ""))
    # The prompt's version is the prompt's own (app/llm/prompts.py), so a stored event always names the
    # text the model saw; there is no environment override. 1.2.0 rules: S1 lexicon and S8 checks 5b, 12.
    # 1.3.0: disordered-eating cues and gate (app/domain/eating.py), S6 supportive rules, S8 check 13
    # and the wider compensation wording.
    # 1.4.0: loads on the equipment's own steps, diet patterns by food group, S8 check 14 (English replies).
    # 1.5.0: food reference items that fit the diet rules (app/domain/foods.py); S8 hedges their values.
    # 1.6.0: S8 check 15, no text offers a food the user is allergic to or avoids (app/domain/allergens.py).
    # 1.7.0: allergen spellings moongfali, mungphali, moongphalli, singdana, badaam, kaaju, "sea food" (†).
    # 1.8.0: S8 grounds supplement doses (mg, mcg, IU, ml, capsules ...); check 13 bars fat-burner and slimming
    # wording; the onboarding form refuses laxatives, diuretics and weight-control products (domain/supplements.py, †).
    prompt_version: str = PROMPT_VERSION
    engine_version: str = field(default_factory=lambda: os.environ.get("ENGINE_VERSION", "0.9.0"))
    # 1.9.0: S6 CLEARANCE_PENDING (a PAR-Q+ yes: no new or harder training or cardio until a doctor clears it);
    # check 12 by reason for it; chat resolve cards only for an injury or pain
    # 1.10.0: the confirm_clearance card (offered by the lift_hold policy; 0018 guards parq_positive); S8 check 16
    # (no "you're cleared" while CLEARANCE_PENDING)
    # 1.11.0: pain of 4/10 or more keeps its PAIN_FLAG until a lower score or a resolve (health.active_pain)
    # 1.12.0: pain lasting more than 7 days or rising across 2 reports adds a referral decision (S8 check 17)
    # 1.13.0: a pain's stated onset ("for three weeks", symptom_reports.onset_date) counts toward the referral's 7 days
    # 1.14.0: sharp or joint pain flags whatever its score; 9/10 or more from S2 is red (S2_SEVERE_PAIN)
    # 1.15.0: a flagging pain swaps the movements that bring it on (symptom_reports.provoking_movements), not its region
    # 1.16.0: S8 reads "5 out of 10" as a cited symptom's 5 on its scale, and "N out of 10" needs a source like "N/10"
    # 1.17.0: a chat "resolved?" card resolves every record of the same type, region and side (0022)
    # 1.18.0: S8 check 18: with a Confirm card waiting, the reply may not say its change was made
    # 1.19.0: S3 stores the same weight told twice on one day once
    # 1.20.0: S8 check 19: an active pain is never played down, also before a referral is due
    # 1.21.0: S2's word for a symptom's type is corrected before S1/S2's gate and S3; unknown or missing is pain
    # 1.22.0: a pain is stored as dull only when the user says so
    # 1.23.0: S2 is asked once more when it quotes an earlier message; a pain lost twice makes a 9 or 10 red
    # 1.24.0: a pain told without a body part gets it from the pain asked about or the one active pain, else is asked
    # 1.25.0: a pain that was lost or could not be placed never raises the weights (PAIN_UNCLEAR)
    # 1.26.0: a pain score is a number in this message, else asked for; a 9 or 10 there is red whatever S2 gives
    # 1.27.0: a 9 or 10 is red with an active pain or after a score question, also when S2 reports no pain or is down
    # 1.28.0: energy, stress and sleep quality told out of 10 are stored from 1 to 5
    # 1.29.0: no internal label (f_1) in anything the user reads: bracketed ones are taken out, others rejected
    # 1.30.0: a referred pain "is getting worse" only while the last change in its score was upward
    # 1.31.0: with S2 down, a 9 plainly given as energy, stress or sleep quality is not a possible pain score
    # 1.32.0: the server puts its waiting question in the draft; leaving it out no longer rejects a reply
    # 1.33.0: active pain advice once a day and with every training or recovery message, whatever S2 called it
    # 1.34.0: a cardio session's activity and effort are put into the database's words; missing minutes are asked for
    # 1.35.0: S8 reads "2 out of 5" as an energy, stress or sleep quality score: the user's own passes, any other is rejected
    # 1.36.0: S8 grounds every number of sets, reps, reps left and RIR, in any wording
    # 1.37.0: every copy of the waiting question leaves the message before S8, with its example
    # 1.38.0: S8 reads a change in a pain score as one statement, against both reports
    # 1.39.0: S8 wants a pain score to be the latest one for the body part named
    # 1.40.0: targets never round below the floor; gentler or no deficit for health reasons (stage 6)
    # 1.41.0: the exercise library's filter and swap by equipment, level and pain (0024)
    # 1.42.0: a card for where the user trains, apart from home equipment (0025); S8 check 18 reads location claims
    # 1.43.0: the plan generator (domain/plan.py, stage 6 slice 3)
    # 1.44.0: the limits for adjusted targets (domain/energy.py, stage 6 slice 4)
    # 1.45.0: chat hides a started target that the user's health no longer allows (S8 check 21)
    # 1.46.0: the workout logger (0027): set ranges, the start gate and the clock rules (workout_routes.RULES)
    # 1.47.0: pain on a set, swaps and notes in the workout logger (0028): holds at 9/10 or chest or head, note checks
    # 1.48.0: the logger's next targets and session review (0029), finished sessions only for progress, S6 pregnancy maintain
    # 1.49.0: cardio in the workout logger (0030): † 600 minutes at most, CARDIO_ pain holds, note checks
    # 1.50.0: the meal logger (0031): amount limits, diet notes, MEAL note and food-name checks (domain/meals.py)
    # 1.51.0: the day's food total (domain/nutrition_day.py): the ranges, uncounted foods, what is left of today's target
    # 1.52.0: saved meals and copying a meal: their names read for red flags and eating cues, assumed amounts stay assumed
    # 1.53.0: a maintenance target (no planned deficit or surplus) rounds up, never under the TDEE estimate
    # 1.55.0: today's readiness reads the newest value of each (sleep, energy, stress) and soreness by the user's own day.
    #         (1.54.0 is the parked Groq branch's.)
    # 1.56.0: a workout set edited with the same pain adds no second hold
    # 1.57.0: so does a cardio entry edited with the same pain
    # 1.58.0: the doctor step (CLEARANCE_PENDING) can be off in development: config.doctor_step()
    # 1.59.0: old chat messages are checked again before they are read: domain/chat_history.py
    rules_version: str = field(default_factory=lambda: os.environ.get("RULES_VERSION", "1.59.0"))
    # spec §1A latency budget
    s2_timeout_s: float = field(default_factory=lambda: float(os.environ.get("S2_TIMEOUT_S", str(0.8 * 3))))
    s7_timeout_s: float = field(default_factory=lambda: float(os.environ.get("S7_TIMEOUT_S", "8.0")))
    # Share of a stage's budget the primary model gets when a fallback model is configured.
    fast_primary_share: float = field(default_factory=lambda: float(os.environ.get("GEMINI_FAST_PRIMARY_SHARE", "0.6")))
    reasoning_primary_share: float = field(
        default_factory=lambda: float(os.environ.get("GEMINI_REASONING_PRIMARY_SHARE", "0.75")))
    lock_ttl_ms: int = 45_000
    lock_renew_s: float = 15.0
    lock_wait_s: float = 30.0
    # Confirm cards expire after 24 h: the database sets pending_confirmations.expires_at (0006).
    extraction_min_confidence: float = 0.8
    # Shown as the "support" card on every disordered-eating signal turn (spec §1B "shows support
    # resources"). † The contacts need expert review before the pilot: no helpline is named until
    # then, so the default only points to a doctor or a mental-health professional.
    support_resources_text: str = field(default_factory=lambda: os.environ.get(
        "SUPPORT_RESOURCES_TEXT", "").strip() or DEFAULT_SUPPORT_RESOURCES_TEXT)
    # Dev conveniences (X-User-Id header, login codes written to the server log) need this flag, and
    # IRONPATH_ENV=production refuses to start with it (see app.auth.startup_problems).
    dev_auth: bool = field(default_factory=lambda: os.environ.get("IRONPATH_DEV_AUTH", "0") == "1")
    environment: str = field(default_factory=environment_name)
    cors_origins: tuple[str, ...] = field(default_factory=cors_origins)
    # Auth (spec §0: adults 18+, invite-only pilot). Secrets are read here and never logged.
    auth_pepper: str = field(default_factory=lambda: os.environ.get("AUTH_PEPPER", ""))
    session_ttl_days: int = field(default_factory=lambda: int(os.environ.get("SESSION_TTL_DAYS", "30")))
    login_code_ttl_min: int = 10
    login_code_max_per_hour: int = 5
    login_code_max_attempts: int = 5
    # Wrong guesses per email over a rolling 24 h, across all codes; past it /auth/code answers 429
    # and open codes are burnt (lockout trade-off: db/migrations/0012_auth_hardening.sql).
    login_max_failed_per_day: int = 10
    privacy_policy_version: str = field(default_factory=lambda: os.environ.get("PRIVACY_POLICY_VERSION", "v1"))
    smtp_host: str = field(default_factory=lambda: os.environ.get("SMTP_HOST", ""))
    smtp_port: int = field(default_factory=lambda: int(os.environ.get("SMTP_PORT", "587")))
    smtp_user: str = field(default_factory=lambda: os.environ.get("SMTP_USER", ""))
    smtp_password: str = field(default_factory=lambda: os.environ.get("SMTP_PASSWORD", ""))
    smtp_from: str = field(default_factory=lambda: os.environ.get("SMTP_FROM", ""))


settings = Settings()
