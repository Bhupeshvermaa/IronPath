# Iron Path

Adaptive AI fitness coach (v0.9 pilot backend). Built to the frozen **spec v1.1**: a copy is
in `docs/spec-v1.1.md` (stage contracts §1A, decision rules §1B, packet/prompt/validator §1C,
schema §2, screens §3, test scenarios §4, phasing §5). Read the relevant section before changing
a stage. The original Claude Doc is the source of truth; where the copy and the code differ on
prompt wording or provider details, the code is newer. README.md covers layout and database
guarantees; its test count and env-loading steps are out of date.

## Architecture in one breath
- Layer A: versioned prompts in `backend/app/llm/prompts.py` (prompt_version 1.5).
- Layer B: PostgreSQL structured memory (`db/migrations/`), RLS on every user table.
- Layer C: chat pipeline S0–S10 in `backend/app/pipeline/orchestrator.py`:
  S0 ingest → S1 safety pre-flag → S2 extract (LLM fast tier) → safety gate → S3 record
  → S4 retrieve + S5 compute → S6 decide (deterministic rules) → S7 compose (LLM reasoning
  tier) → S8 validate (+1 repair) → S9 write-back → S10 SSE status stream.

## Rules that matter
- **Provenance is strict.** Every stored value is a user fact, a recommendation, or an estimate.
  The engine never writes facts directly; chat facts go through `record_extracted_fact()`.
- **S6 decides, S7 explains.** The LLM never overrides a decision; S8 enforces it.
- **Never hardcode defaults from the reference persona** (the June–Sept 2026 coaching journey).
- **Fail closed on safety.** If S2 fails, the S1 red flags alone can escalate; with no red
  flag, nothing is saved and the user is told so (`extraction_unavailable_reply`).
- **Chat never lifts a safety hold.** If the user says a doctor has checked them, `lift_hold_cards()`
  offers one Confirm card per active hold (never on a red turn; same rule for fail-closed holds);
  only confirming lifts it. † Policy in `safety.may_offer_lift`, awaiting expert sign-off.
  A red from S2 alone while a hold is active still escalates but adds no second hold
  († `safety.adds_hold`): S2 reads the earlier symptom into harmless follow-ups.
- Thresholds marked † in the spec live in `RULES` dicts and still need expert sign-off.
- **The S1 lexicon is a † item too.** `tests/data/s1_labelled.tsv` is its labelled phrase set:
  add a row for every lexicon change. Ordinary mentions are fixed only by tightening the
  lexicon, and any red-flag cue in the same sentence cancels an exclusion.
- **S8 ties S7 to S6.** A recommendation must be one of the S6 decision's `proposed_changes`
  (same values, no other numbers); reply text may not contradict the decision returned (check 12);
  grounding and wording checks cover every user-visible string. S9 refuses untied recommendations.
- **Supportive nutrition mode** (spec §1B disordered-eating signals, scenario 14). `app/domain/eating.py`:
  S1 eating cues on the raw text + S2 `eating_concern` → `ed_gate`. A strong cue (purging, restriction
  as a fix) signals alone, also when S2 fails; a weak cue needs S2. A signal turn: S9 calls
  `enter_supportive_mode()` (0014; the engine can only enter it), the reply carries a `support` card
  (`SUPPORT_RESOURCES_TEXT`), the event stores `DISORDERED_EATING_SIGNAL` + `ED_` codes (never the text),
  S6 gives nutrition MODIFY with no changes and cardio `NO_COMPENSATORY_CARDIO`. In the mode the packet
  drops the nutrition target, BMR/TDEE and the weight trend, S6 never proposes `target_change`, and S8
  check 13 bars calorie/macro figures, loss rates and diet wording. Only a confirmed
  `end_supportive_mode` card ends it, offered on an explicit ask after † 14 quiet days. † The eating
  lexicon (`tests/data/ed_labelled.tsv`: a row per change), `eating.RULES`, the support text and the
  supportive templates (`compose.SIGNAL_TEXT` etc.).
- **English only** (interface and replies, decided 19 Dec 2026; Hindi is dropped): users may write Hinglish, but S8 check 14 rejects a
  Hinglish or Hindi-script reply, because the other wording checks read English only.
- **`load_kg` is the total weight in kg** in plans, sets and the engine: bar plus plates, both dumbbells
  together, or the pinned stack. How many dumbbells is part of the exercise (`exercises.implement_count`, 1 or
  2), never asked per set; per hand = `load_kg / implement_count`. `exercise_sets.load_unit` is how the equipment is
  marked (kg, lb or slab). A stack with slab numbers only stores `stack_slab` and no `load_kg`: its weight is
  unknown and never guessed, progress is one slab, and slab sets are never compared with kg sets. `training.next_load()` proposes only weights on the equipment's steps (`LOAD_STEPS`).
- **Progress needs the coach's weight.** Full reps below the target load keep the target (`BELOW_TARGET_LOAD`);
  at or above it, the next load steps up from the lightest working set.
- **Diet rules have one stored shape** (`domain/diet.py`, enforced by a CHECK in 0015): vegetarian excludes
  eggs, eggetarian allows them. S3 asks again when it cannot read a rule; it never stores it as it came.
- **Chat turns:** S0 stores the message before the per-user lock. A retry with the same key never
  records a fact twice: S3 reuses the facts an earlier run stored. Failures send an `error` status
  with `action: resend_same_key`.

## Commands (run from `backend/`)
- Tests: `.venv/bin/pytest -q`. DB and pipeline tests are skipped unless
  `TEST_DATABASE_URL` (superuser; the DB is recreated) and `TEST_REDIS_URL` (db 15 is flushed) are set.
  Expect 1227 passing when both are set.
  Bump `PROMPT_VERSION` in `prompts.py` on any prompt edit, and `rules_version` in `config.py`
  on any rules, lexicon or validator change.
- Lint: `.venv/bin/python -m pyflakes app tests` (install pyflakes into .venv if missing).
- Server: `.venv/bin/uvicorn app.main:app --reload`. `app/config.py` loads `backend/.env`
  itself; variables exported in the shell override it. If a .env change doesn't show up in
  the startup line (`ironpath: provider=… s2_timeout=… primary_share=… dotenv_keys_loaded=N`),
  a stale export is the cause: `unset $(grep -oE '^[A-Z_][A-Z0-9_]*' .env)` and restart.
- Secrets: `.venv/bin/python scripts/gen_secrets.py` fills `FERNET_KEY` and `AUTH_PEPPER` in `backend/.env`
  if missing (prints names only; never replaces a key: notes encrypted with it would be lost).
- Pilot invites: `ADMIN_DATABASE_URL=<owner dsn> .venv/bin/python scripts/create_invite.py "tester 03"`.
- Model stats from live turns: `psql "$DATABASE_URL" -f scripts/attempt_stats.sql` (as table owner).
- Probe Gemini models: `.venv/bin/python scripts/probe_models.py`.

## Auth (pilot)
- Invite-only signup + email one-time codes: `POST /api/v1/auth/code` → `/auth/login` (404 `no_account`
  leaves the code unspent) or `/auth/signup` (invite, birth date 18+, timezone, health_data consent)
  → bearer token; `/auth/logout`, `GET /api/v1/me`. Tables are owner-only; the app goes through
  SECURITY DEFINER `auth_*` functions (`db/migrations/0011_auth.sql`, hardened in `0012`). Only hashes are stored.
- 0012: one code request or check per email at a time; 10 wrong codes per email in 24 h gives 429
  (`Settings.login_max_failed_per_day`; an operator lifts it by deleting that email's `login_codes` rows);
  login codes are kept 24 h at most; invites are accepted in any case, spacing or dashes; deleting
  a user removes their sessions and login codes; signup rejects ages over 100.
- `X-User-Id` works only with `IRONPATH_DEV_AUTH=1` (off in `.env.example`; `scripts/live_hold_test.sh` needs it on); without SMTP, codes go to the server log
  only in that mode. Startup (`app.auth.startup_problems`) refuses: dev auth with
  `IRONPATH_ENV=production`; a missing or invalid `FERNET_KEY` with Gemini or in production;
  no SMTP or `AUTH_PEPPER` without dev auth.
- `description_enc` is written only by S3 as ciphertext; corrections may not set it.

## Gemini setup (`IRONPATH_LLM=gemini`)
- Fast: `gemini-3.5-flash-lite`; reasoning: `gemini-4-hydrogen` (thinking low);
  backup for both: `gemini-3.1-flash-lite`.
- `GeminiProvider` retries once on 429/5xx, then falls back. The primary gets a share of the
  stage budget (`GEMINI_FAST_PRIMARY_SHARE` 0.6, `GEMINI_REASONING_PRIMARY_SHARE` 0.75).
  The S7 repair skips the primary if it never answered on attempt 0.
  A 429 whose retryDelay is over 2 s or past the budget (a used-up daily or per-minute quota) is not
  retried: the model rests until the delay passes and is skipped meanwhile (attempt outcome `cooldown`).
- The dev key was on the free tier on 19 Dec 2026 (Gemini 4 models: 20 requests a day or none), so
  read the 429's `quotaId` before blaming a model (`backend/logs/s7-probe-2026-12-19.md`).
- Every model attempt is logged and stored in `coaching_events.validator_result.attempts`.
- Tests never hit the network: `ScriptedProvider`, or `GeminiProvider` with a fake client.

## Working agreements
- Never print, log or echo `GEMINI_API_KEY` or any value from `.env`; refer to keys by name.
- Don't commit or push without asking. Run the full test suite and lint first.
- Live-test logs live in `backend/logs/` (git-ignored).

## Not built yet (v0.9 weeks 2–5)
The client app (and CORS), re-extraction job for `s2_status='failed'` turns, onboarding with
PAR-Q+ and plan generation, workout
logger and meal endpoints, weekly review job, dashboard endpoint, an email provider for login
codes (any SMTP works; none chosen), consent withdrawal, privacy requests, export and the account-deletion job, deployment,
backups and monitoring. Foods: USDA FoodData Central only; no IFCT 2017 rows until
ICMR-NIN permission is in writing.
