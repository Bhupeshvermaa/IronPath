# Iron Path — v0.9 pilot scaffold

Backend scaffold for the Iron Path coaching engine, built to the frozen **spec v1.1**
(Iron Path — foundational architecture spec). It covers the database, the rules engine,
the S0–S10 chat pipeline, invite-only sign-in, onboarding and the read endpoints a client needs. There
is no client app yet; screens, plan generation, logging and the weekly review job come next.

## Run it locally

```bash
docker compose up -d                       # Postgres on localhost:5433, Redis on 6379
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # pyproject needs Python 3.12 or later
OWNER=postgresql://postgres:postgres@localhost:5433/ironpath     # the schema owner: never export it
DATABASE_URL=$OWNER .venv/bin/python ../db/migrate.py
DATABASE_URL=$OWNER .venv/bin/python ../db/load_foods.py          # the 54 reference foods; safe to repeat
docker compose exec -T postgres psql -U postgres -d ironpath < ../db/dev_service_user.sql   # the API's login
cp ../.env.example .env                    # app/config.py loads backend/.env itself
.venv/bin/python scripts/gen_secrets.py    # fills FERNET_KEY and AUTH_PEPPER; prints no values
.venv/bin/uvicorn app.main:app --reload
```

Give the owner URL only to the two commands that need it, as above. A `DATABASE_URL` exported in
your shell overrides `backend/.env`, and the server would then log in as the superuser instead of
`ironpath_service`. Its pools still switch to `app_api` and `coach_engine` (`SET ROLE`), so row-level
security holds, but the process would carry far more rights than it needs, and a grant missing from
the service login would go unnoticed. If a `.env` change doesn't show in the startup line
(`ironpath: provider=…`), clear stale exports with `unset $(grep -oE '^[A-Z_][A-Z0-9_]*' .env)` and
restart.

`.env.example` ships with `IRONPATH_DEV_AUTH=0`, so the server needs `SMTP_*` to start. For a
machine nobody else can reach, set `IRONPATH_DEV_AUTH=1`: login codes then go to the server log
and the `X-User-Id` header is accepted for any user. Startup refuses dev auth with
`IRONPATH_ENV=production`.

`IRONPATH_LLM=dev` uses a no-network provider that extracts nothing and restates the rules
engine's decisions, so the whole loop runs without a model. Add a real vendor adapter in
`app/llm/` by implementing `LLMProvider.complete()`.

## Tests

```bash
cd backend
.venv/bin/pytest tests/test_domain.py                  # pure rules, no services needed
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/ironpath_test \
TEST_REDIS_URL=redis://localhost:6379/15 .venv/bin/pytest -q    # recreates ironpath_test, flushes Redis db 15
```

Over 1,500 tests run with both services set (`CLAUDE.md` has the exact count). They cover the rules,
onboarding, the health screen and pain rules, foods and allergens, pickable loads, diet patterns, the S1 lexicon against a labelled
phrase set (`tests/data/s1_labelled.tsv`), the disordered-eating cues against theirs
(`tests/data/ed_labelled.tsv`), the safety gate, S6, the S8 validator, database integrity and
RLS, the end-to-end pipeline (scenario 14 and supportive mode included), retried and concurrent
turns, and auth. Tests never call a real model.

## Layout

| Path | Spec | What it does |
| --- | --- | --- |
| `db/migrations/0001–0009` | §2 | Schema, fact envelope, lineage guards, immutability and status-only triggers, `memory_index` + `sync_memory_index()`, `record_extracted_fact()`, `apply_confirmation()`, roles, grants, RLS, seed library |
| `db/migrations/0010–0013` | §1A, §2 | `s2_status` on chat turns; invite and login-code auth (owner-only tables behind `SECURITY DEFINER` `auth_*` functions) and its hardening; `source_message_id` indexes so a retried turn never records a fact twice |
| `db/migrations/0014` | §1B | Supportive nutrition mode: `enter_supportive_mode()` (the engine may only enter it) and the `end_supportive_mode` Confirm card in `apply_confirmation()` |
| `db/migrations/0015` | §1B, §2 | `load_kg` as the total weight, dumbbell count per exercise, slab numbers for unmarked stacks, pickable increments, four exercises, diet rules in one shape, `who_cooks` |
| `db/migrations/0016`, `db/load_foods.py`, `db/foods/` | §1B, §2 | Diet groups, allergen words and cooked/dry state on `foods`; 54 Indian foods from USDA FoodData Central and package labels, and their loader |
| `db/migrations/0017–0021` | §1B, §2 | Onboarding health screen (`parq_answers`; a PAR-Q+ yes writes `parq_positive`), the doctor-clearance card and `resolve_parq_clearance()`, and pain onset, quality and provoking movements on `symptom_reports` |
| `db/migrations/0025` | §1C, §2 | The Confirm card for where the user trains, apart from home equipment |
| `db/migrations/0026` | §1C, §3 | Starting the plan: start dates, and a plan or target always has its recommendation's status |
| `db/migrations/0027` | §2, §3 | The workout logger: one open session, one current set per number, set ranges, nothing new into a closed session |
| `db/migrations/0028` | §1B, §2 | Pain on a set as a pain report, encrypted session notes, and `workout_safety_event()`, the logger's only way to add a hold |
| `db/migrations/0029` | §1B, §3 | One `session_review` recommendation per finished session, written only by `workout_review()` |
| `db/migrations/0030` | §2, §3 | Cardio from the logger: phone keys, encrypted notes, range checks, open-session trigger, pain linked by `source_cardio_id` |
| `db/migrations/0024`, `backend/app/domain/library.py` | §1B, §2 | 48 exercises, fixed equipment words, a pain tag for every body region (†), and the filter that reads them |
| `db/migrations/0023` | §1B, §3 | A nutrition target may hold calories only (no protein amount while a medical constraint is active) |
| `db/migrations/0022` | §1B | One Confirm card resolves every record of the same pain or injury |
| `backend/app/domain/` | §1B, §1C | Deterministic services: energy and targets, trends, double progression, readiness, safety pre-flag and gate, disordered-eating cues and gate (`eating.py`), per-domain S6, the S8 validator, the health screen and pain rules (`health.py`: PAR-Q+, pain flags, referrals), foods, allergens and supplements |
| `backend/app/pipeline/` | §1A, §1C | S0 ingest, S2 extract, S3 record, S4 retrieval recipes and alias map, S5 compute, S7 compose, S9 write-back, orchestrator |
| `backend/app/lock.py` | §1A | Redis per-user lock: owner token, 45 s TTL, Lua renew and compare-and-delete |
| `backend/app/status.py` | §1A | Per-event Redis stream behind the SSE endpoint; status events, then the validated payload |
| `backend/app/api/routes.py` | §3 | me, chat, stream, history, confirmations (list, confirm), memory items, dashboard, profile (onboarding stages 1–5), correct, undo, respond, healthz |
| `backend/app/api/plan_routes.py`, `backend/app/domain/assessment.py` | §1B, §3 | Onboarding stage 6 so far: `GET`/`POST /plan/assessment` (BMR, TDEE, proposed targets) |
| `backend/app/pipeline/plan_facts.py` | §1B | Which part of a started target may be shown today: one rule for the plan screen, chat and "based on" |
| `backend/app/domain/plan.py` (routes in `plan_routes.py`) | §1B, §3 | `GET`/`POST /plan/training`: the proposed week, built by fixed rules from the exercise library |
| `backend/app/api/plan_routes.py` | §3 | `POST /plan/targets/adjust` (the user's own figures, inside the limits) and `POST /plan/start` (plan and targets active together) |
| `backend/app/api/workout_routes.py` | §3 Screen 3 | The workout logger: `GET /workouts/today`, `POST /workouts`, sets with pain, swaps, added and removed exercises, notes, finish (with its review), abandon; next targets in `workout_targets.py`; cardio (`PUT`/`DELETE /workouts/cardio/{id}`, `GET /workouts/cardio` with the 7-day minutes) in `cardio_routes.py` |
| `backend/app/api/auth_routes.py`, `backend/app/auth.py` | — | `/auth/code`, `/auth/login`, `/auth/signup`, `/auth/logout`; bearer sessions; startup checks for secrets |
| `backend/app/llm/` | §1C | Provider interface, Gemini adapter, structured-output schemas, Layer A prompts |

## Guarantees enforced by the database, not by convention

- **Facts are append-only.** A trigger allows only `voided_at` to be set, once. An open workout session may finish in place, then freezes.
- **Lineage.** Corrections inherit `lineage_id`; a partial unique index allows one current version per lineage; `CHECK (supersedes_id IS NOT NULL OR lineage_id = id)`.
- **The engine cannot write facts.** `coach_engine` has no INSERT on fact tables; chat facts go through `record_extracted_fact()`, which checks the span is in the message, the table is allowlisted, values are plausible, and refuses relaxations and equipment/goal changes.
- **Recommendations and estimates** change only their status columns; `coaching_events` never changes.
- **Row-level security** on every user table, including child tables, with a parent-ownership check trigger. Views use `security_invoker`.
- **Confirm** commits the payload stored server-side (rolling 24 h), writes its own `coaching_events` row, and lifts linked restrictions in the same transaction.
- **Concurrency.** S9 supersedes with `WHERE id = $old AND status IN ('active','proposed')` and aborts unless exactly one row changes; it also aborts if the Redis lock was lost.

## Choices made while building

- `sync_memory_index()` takes the kind from the trigger argument, or from the row's `provenance` when none is given (needed for `workout_plans`, which can be either).
- Derived values (weight trend) get `d_` aliases so the model can cite them; they resolve to `derived:<type>` and are never stored as rows.
- The readiness estimate's id is assigned before S7, so the model can cite it and S9 inserts it with that id.
- Symptom and constraint free text is encrypted (Fernet) and is not sent to the model in v0.9.
- Thresholds marked † in the spec live in `RULES` dicts in each domain module and still need dietitian/physiotherapist sign-off.

## Not built yet (v0.9 weeks 2–5, spec §5)

- Plan generation (the plan-request pipeline) and the user-authored plan path.
- Workout logger endpoints (sessions and sets; the progression service already reads them), with offline set
  logging from the start: the client makes ids and idempotency keys and the queue syncs in order (decided 19 Dec).
- Meal sheet: food search, saved meals, copy-yesterday, meal estimates. `foods` has 54 foods once `db/load_foods.py` has run; mixed dishes still need reviewed cooked-staples recipes; no IFCT 2017 rows until ICMR-NIN permission is in writing.
- Weekly review job, and the dashboard's Today, Food and Week cards.
- The client app (spec §0: Next.js); browser access also needs CORS and a stream that works without an `Authorization` header.
- Privacy: consent withdrawal, privacy requests, data export, the account-deletion job, privacy notice and breach runbook.
- An email provider for login codes (any SMTP works), deployment, backups and monitoring.
- S7 read-only tools (interface ready; part of v0.9 scope, §1C). Deferred to v1.0: pgvector recall, S11 outcome evaluator, photos.

## Production notes

- Run migrations as a dedicated non-superuser owner; `SECURITY DEFINER` functions run as that owner.
- The service login needs membership in `app_api` and `coach_engine` only.
