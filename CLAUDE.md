# Iron Path

Adaptive AI fitness coach (v0.9 pilot backend). Built to the frozen **spec v1.1**: a copy is
in `docs/spec-v1.1.md` (stage contracts §1A, decision rules §1B, packet/prompt/validator §1C,
schema §2, screens §3, test scenarios §4, phasing §5). Read the relevant section before changing
a stage. The original Claude Doc is the source of truth; where the copy and the code differ on
prompt wording or provider details, the code is newer. README.md covers setup, layout and database
guarantees.

## Two tabs, one writer
- **Tab 1 (Founder OS: `/morning`, `/plan-slice`, `/solve`, `/eod`)** plans and coaches. It writes only `docs/MILESTONES.md`, `docs/SPRINT_LOG.md`, `docs/DECISION_LOG.md` and `docs/HANDOFF.md`; code, `BUILD_STATE.md`, `CLAUDE.md` and git are read-only there.
- **Tab 2 (Builder: `/build-slice`)** is the only writer of `backend/`, `frontend/`, `db/`, `BUILD_STATE.md`, `CLAUDE.md`, `.claude/` and local commits. In `docs/HANDOFF.md` it changes only the `Status:` line. It commits the four founder files separately, each time with the founder's yes.
- No nested session or subagent edits `CLAUDE.md` or `BUILD_STATE.md`. If a session doesn't know which tab it is and is asked to write, it asks.
- `.claude/hooks/guardrails.sh` blocks `git push`, `rm -rf`, real model calls and `.env` edits. Never work around it; only the founder sets an override.

## Architecture in one breath
- Layer A: versioned prompts in `backend/app/llm/prompts.py` (prompt_version 1.26).
- Layer B: PostgreSQL structured memory (`db/migrations/`), RLS on every user table.
- Layer C: chat pipeline S0–S10 in `backend/app/pipeline/orchestrator.py`:
  S0 ingest → S1 safety pre-flag → S2 extract (LLM fast tier) → safety gate → S3 record
  → S4 retrieve + S5 compute → S6 decide (deterministic rules) → S7 compose (LLM reasoning
  tier) → S8 validate (+1 repair) → S9 write-back → S10 SSE status stream.

## Rules that matter
Only the safety rules and those both sides need are here. The others load when a matching file is opened: `.claude/rules/backend.md` (`backend/`, `db/`) and
`.claude/rules/frontend.md` (`frontend/`). Read the matching file yourself before planning, reviewing or creating files on that side. "The entry below" may be in either file.
A new rule goes into the file of its side; a safety rule goes here.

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
- **The doctor step is off for now** (decided 28 Dec; `config.doctor_step()`, the one reader). In development a PAR-Q+ yes no longer holds back the plan, targets, workouts or chat; `IRONPATH_DOCTOR_STEP=1` turns it on, and it is always on in every other environment.
  The yes is still stored (`parq_positive`) and counts again once it is on. Unchanged: safety holds, the pregnancy stop, the 10% deficit cap. While off, the packet leaves the constraint out (prompt rule 20 would hold back) and no clearance card is offered or listed. The suite runs with it on; `test_doctor_step.py` covers both. Step 5's sentence only asks to check with a doctor: before the step returns, word it for a wait again.
- **A PAR-Q+ yes waits for a doctor** (when the doctor step is on; onboarding stage 5, `app/domain/health.py`). Any yes or a pregnancy writes
  `parq_positive`; while it is active S6 gives training and cardio maintain `CLEARANCE_PENDING` (prompt rule 20).
  Only a confirmed `confirm_clearance` card clears it (decided 19 Dec: the user confirms a card). Chat offers one per
  pending yes when the user says a doctor checked or cleared them (`stages.clearance_cards`, lift_hold's † policy);
  0018's `resolve_parq_clearance()` is the only path the guard lets void it, and a card is spent once. S8 check 16
  rejects "you're cleared" or "you can train now" while it is pending.
- **Pain lasts until a lower score or a resolve** (decided 19 Dec; `health.active_pain`, S5 → `pain_flags`). A report
  of † 4/10 or more keeps its PAIN_FLAG on later days, per region and side ("right knee 1/10" never ends the left knee).
  It ends with a lower score for that region, or when its constraint (form pain/injury) is resolved by card; a chat
  pain also ends when a pain/injury constraint there is resolved after it was told. Flags are the constraint's provoking
  movements, else the region; chest and other non-movement regions are never a swap. "Doesn't hurt any more" about a
  chat-only pain is stored as pain 0 (`stages._pain_gone`), a given score is kept, a vague "better" is asked about.
  A pain flag joins CONSTRAINT_CHANGED, READINESS_YELLOW and DELOAD_WEEK (both reason codes, both changes)
  instead of replacing them (`decide.JOINS_PAIN`; decided 19 Dec: keep it combined, a deliberate change from
  spec §1B's first-match table).
- **One resolve card closes every record of the same pain** (decided 21 Dec; 0022): a pain told twice is stored twice, so
  a chat card lists each open constraint of the same type, region and side (`health.same_problem`) when it is offered.
  "Knee" is not "left knee", an injury is not a pain, and records with no region are never grouped.
- **Sharp or joint pain flags whatever its score** (decided 19 Dec; 0020 `symptom_reports.quality`, `health.FLAGGING_QUALITIES`).
  S2 gives `quality` (sharp, joint, dull; S3 maps its words with `health.pain_quality`, drops others). A sharp or joint
  report flags with any score or none; the coach then asks "How bad is the sharp pain in your knee, from 0 to 10?"
  (`stages.score_questions`, from S5, first among the turn's questions and again each turn until answered). A low
  answer that does not restate the quality keeps the pain (a higher one makes it worse); 0/10, "dull" or a resolve
  ends it, and "dull" with no score never ends a 4/10-or-more pain. "My knee hurts" (no score, no quality) changes
  nothing, not even as a new restriction, and asks the spec's "A dull ache in the muscle … or sharp or joint pain?".
  † A pain score of 9 or more is red (`safety.SEVERE_PAIN_FROM`): S1's lexicon, S2's score in the user's own words
  (`stages.severe_pain_told`, reason `S2_SEVERE_PAIN`, always its own hold), a 9/10 S3 stored on an earlier run of the
  message, and with S2 down a bare "9" answering the score question (`safety.severe_answer_flags`). S2 sees the
  coach's last question (`_recent_turns`). † A pain told this turn with a known, non-severe score that S6 swaps for gets
  the fixed `pain_relief` card (`compose.PAIN_RELIEF_TEXT`, `relief_card`): never written by the model, never on red.
- **A flagging pain swaps the movements that bring it on** (decided 19 Dec; 0021 `symptom_reports.provoking_movements`,
  spec §1B "reproduced by a movement"). A movement never makes a pain flag (it still needs † 4/10 or more, or sharp or
  joint); it says what to swap: "Sharp pain in my lower back when I bend" swaps the hinge, not the lower back. S2 gives
  exercise patterns; S3 reads them (`stages.pain_payload`, `health.pain_movements`, † `MOVEMENT_WORDS`) and fails
  closed: any word it cannot read keeps none, so the whole region stays swapped. A pain's run keeps every movement told
  while it lasts, plus the constraint's provoking movements; movements told with an unclear pain carry to its answer
  within † 2 days (`ANSWER_WITHIN`).
- **Pain referral** (spec §1B; `health.referral_reasons`, `decide._referral`). An active pain that was first told
  † more than 7 days ago (lasting), or that rose while active (worse: a higher report than an active one it covers,
  from any source; it sticks until the pain ends), adds a `referral` decision beside any training decision (a hold's
  and a pending clearance's too, never on a red turn); a pain report makes S6 decide training even when S2 tagged
  only `general`. S8 check 17 wants a clause that sends the user to a physiotherapist or doctor (`referral_stated`);
  check 12 (`_REFERRAL_DISMISSED`, nothing excuses it) bars "nothing to worry about", "no need to see a doctor",
  "wait and see" and "see a physio if it gets worse"; check 7 bars guessed diagnoses ("sounds like tendinitis").
  With no referral decision the text may still suggest a physiotherapist or doctor (decided 21 Dec: early advice is
  cautious); only the recommendation needs S6's decision.
  "Is getting worse" is said only while the last change in score was upward (decided 21 Dec; `active_pain`'s `eased`, prompt rule 21):
  after a drop the referral stays and says the pain "got worse at one point and hasn't gone away".
  S9 stores one active `referral` recommendation per region (based on the pain reports), replaces only that region's,
  and expires it when the pain ends. Chest, head and belly pain are not referred here (S1 and the hold handle them).
- **A pain that was lost or could not be placed never raises the weights** (decided 21 Dec; `Recorded.pain_unclear` → S6): training
  is decided, active pains still give their swaps and referral, and an earned step up becomes maintain `PAIN_UNCLEAR` (a hold,
  clearance, lighter day and deload still come first). When anything was lost, the template says "I haven't changed your
  plan.", never "Got it" (`fallback_reply(unread=…)`).
- **A 9 is red even when S2 reports no pain** (decided 21 Dec; `stages.unreported_nine_flags`, before the safety gate, also with S2
  down): a possible 9 or 10 that answers one of the coach's score questions, or that comes while a pain is active, is red. With
  an active pain, a number S2 gave to something else (energy 9, soreness 9) does not count (`nine_left_over`: one number per
  fact, inside its own words, and only when they say what it is; "it's a 9 now" as energy explains nothing). With no active
  pain nothing changes. A new score question must match `safety.SCORE_QUESTION` (`tests/test_unreported_nine.py` finds them).
  With S2 down, only a number plainly given as energy, stress or sleep quality is taken out (`safety.without_wellness_scores`:
  "energy 9", never "low energy 9" or soreness), and none when the message mentions a pain or a body part. † A row in
  `tests/test_energy_nine_down.py` for every change.
- **An active pain is never played down** (decided 21 Dec; prompt rule 8, S8 check 19 `PAIN_DISMISSED`): while S5 has an
  active pain (`PacketView.pain_active`), "nothing to worry about", "your knee pain is normal", "it will go away on its
  own" and "no need to see a doctor" are rejected, also before a referral is due. "See a physio if it gets worse" passes
  until then, and so do a missed session or muscle soreness; an unclear "it" counts as the pain. † Word lists: a row in
  `tests/test_pain_dismissed.py` for every change.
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
- **No text may offer a food the user is allergic to** (S8 check 15, `app/domain/allergens.py`, every visible
  field). An allergy or intolerance covers its family ("milk" also means paneer and lassi); a food merely avoided
  covers only its own name. "Avoid paneer" passes, "swap rice for paneer" does not. † Word lists: add a case to
  `tests/test_allergens.py` for every change. It cannot see hidden ingredients (cashew in a korma), and foods that
  break a diet pattern (eggs for a vegetarian) are checked only in recommendation payloads.

## Commands (run from `backend/`)
- Tests: `.venv/bin/pytest -q`. DB and pipeline tests are skipped unless
  `TEST_DATABASE_URL` (superuser; the DB is recreated) and `TEST_REDIS_URL` (db 15 is flushed) are set.
  Expect 3487 passing when both are set. From midnight to about 1 am in India four workout tests fail (their session began yesterday): run them later.
  Bump `PROMPT_VERSION` in `prompts.py` on any prompt edit, and `rules_version` in `config.py`
  on any rules, lexicon or validator change.
- Foods, after migrating (as table owner; safe to repeat): `DATABASE_URL=<owner dsn> .venv/bin/python ../db/load_foods.py`.
- Dev chat page (only with `IRONPATH_DEV_AUTH=1`, else 404): http://127.0.0.1:8000/dev/chat (`backend/app/dev/`). Clients read the
  reply stream with `fetch` and the bearer token (decided 21 Dec), never `EventSource` or a token in the URL.
- Lint: `.venv/bin/python -m pyflakes app tests` (install pyflakes into .venv if missing).
- Server: `.venv/bin/uvicorn app.main:app --reload`. `app/config.py` loads `backend/.env`
  itself; variables exported in the shell override it. If a .env change doesn't show up in
  the startup line (`ironpath: provider=… s2_timeout=… primary_share=… dotenv_keys_loaded=N`),
  a stale export is the cause: `unset $(grep -oE '^[A-Z_][A-Z0-9_]*' .env)` and restart.
- Secrets: `.venv/bin/python scripts/gen_secrets.py` fills `FERNET_KEY` and `AUTH_PEPPER` in `backend/.env`
  if missing (prints names only; never replaces a key: notes encrypted with it would be lost).
- Pilot invites: `ADMIN_DATABASE_URL=<owner dsn> .venv/bin/python scripts/create_invite.py "tester 03"`.
- Model stats from live turns (as the table owner, with the container's psql; host psql is not installed):
  `docker compose exec -T postgres psql -U postgres -d ironpath < scripts/attempt_stats.sql`.
- Compare models at writing replies: `.venv/bin/python scripts/compare_models.py` is a dry run with fake replies (no key, nothing
  sent). `--live` sends paid requests and needs the user's yes each time: made-up messages, `deny`, stops before `--cap` ($2). It uses its
  own database (`ironpath_compare`, dropped afterwards) and writes the blind replies page and results to `backend/logs/`.
  `--gemini` asks the two Flash-Lite models on the free Gemini key instead (made-up messages, real requests, about 4 minutes).
- Probe Gemini models: `.venv/bin/python scripts/probe_models.py`.

## Frontend (run from `frontend/`; Node 22.12 or newer)
- `npm ci`, `npm run dev` (http://localhost:3000, never 127.0.0.1), `npm test` (expect 1339), `npm run typecheck`, `npm run build`.
- `NEXT_PUBLIC_API_URL` sets the API's address (default `http://127.0.0.1:8000`). Exact package versions; ask before adding one.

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
  `IRONPATH_ENV=production`; a missing or invalid `FERNET_KEY` with any real model or in production;
  no SMTP or `AUTH_PEPPER` without dev auth.
- `description_enc` is written only by S3 as ciphertext; corrections may not set it.

## Gemini setup (`IRONPATH_LLM=gemini`)
- Fast: `gemini-3.5-flash-lite`; reasoning: `gemini-4-hydrogen` (thinking low);
  backup for both: `gemini-3.1-flash-lite` (`GEMINI_*_FALLBACK_MODEL`; the code default is none).
- `GeminiProvider` retries once on 429/5xx, then falls back. The primary gets a share of the
  stage budget (`GEMINI_FAST_PRIMARY_SHARE` 0.6, `GEMINI_REASONING_PRIMARY_SHARE` 0.75).
  The S7 repair skips the primary if it never answered on attempt 0.
  A 429 whose retryDelay is over 2 s or past the budget (a used-up daily or per-minute quota) is not
  retried: the model rests until the delay passes and is skipped meanwhile (attempt outcome `cooldown`).
- The dev key was on the free tier on 19 Dec 2026 (Gemini 4 models: 20 requests a day or none), so
  read the 429's `quotaId` before blaming a model (`backend/logs/s7-probe-2026-12-19.md`).
- Every model attempt is logged and stored in `coaching_events.validator_result.attempts`.
- Tests never hit the network: `ScriptedProvider`, or `GeminiProvider` with a fake client.

## OpenRouter setup (`IRONPATH_LLM=openrouter`, added 21 Dec 2026)
- For testing while Gemini billing is off. `app/llm/openrouter_provider.py` has the same retry, fallback,
  `cooldown` and attempt logging as `GeminiProvider`; it uses `GEMINI_*_PRIMARY_SHARE` too. A 404 (model unavailable under
  our settings) or a reply of an unexpected shape goes to the backup. `HTTP_TIMEOUT` stays above the stage budgets.
- Planned models: `nvidia/nemotron-3.5-super-vl:free` for both tiers, `z-ai/glm-5.3:free` as backup.
  Both list JSON-schema output on OpenRouter; Nemotron 3 Ultra and 3.5 Lightning (free) do not, so don't use them.
- `OPENROUTER_DATA_COLLECTION=deny` by default (only providers that neither keep nor train on prompts).
  Free endpoints need `allow`: made-up test people only. Production refuses `allow`.
- Free limits: 20 requests a minute; 50 a day, or 1,000 once $10 of credits were ever bought. Failed
  requests count. A daily-cap 429 rests the model until its reset time.
- First live runs 21 Dec: it reads messages in 3 to 5 s, but Nemotron (free) needs about 30 s or more for a reply. Testing only.

## Working agreements
- Never print, log or echo `GEMINI_API_KEY`, `OPENROUTER_API_KEY` or any value from `.env`; refer to keys by name.
- Don't commit or push without asking. Run the full test suite and lint first.
- Live-test logs live in `backend/logs/` (git-ignored).

## Not built yet (v0.9 weeks 2–5)
The rest of the client app (in chat: whose target it is, edit and undo of saved facts, answering recommendations, "based on"), re-extraction job for `s2_status='failed'` turns, changing a started plan or its targets,
weekly review job, the dashboard's Week card, an email provider for login
codes (any SMTP works; none chosen), consent withdrawal, privacy requests, export and the account-deletion job, deployment,
backups and monitoring. Foods: USDA FoodData Central only; no IFCT 2017 rows until
ICMR-NIN permission is in writing.
Decided 19 Dec: the workout logger supports offline set logging from the start (the client makes
ids and idempotency keys, the queue syncs in order, chat stays online); voice input comes later;
history import (Hevy and Strong first) comes after the pilot and before public launch.

## Product context (India)
- Market: India only in year one. Users are 18+. Prices in INR, weights in kg.
- Users may write Hinglish; the app always replies in English.
- Planned prices: free, ₹249/month, ₹599 for 3 months (no auto-renewal), ₹1,499/year.
- Trials never ask for a card or UPI mandate.
- Cancelling must be as easy as subscribing. No fake urgency, guilt wording or
  repeated offers after a decline.
- Never send health, workout or diet data to ad or analytics tools.
- Before public launch: consent withdrawal, export, deletion and a 72-hour breach
  process (main DPDP duties apply from 13 May 2027).

## Hard stops
- No real user data on a free-tier LLM key.
- Never point TEST_DATABASE_URL or TEST_REDIS_URL at pilot or production.
- Simple set logs should not call the reasoning model. (Target, not built yet.)
