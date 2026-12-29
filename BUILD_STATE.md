# Iron Path — build state

Last checked: 29 Dec 2026, on `main`. The repo has a private GitHub remote (`origin`), so it is no longer only on this Mac; you run `git push` yourself.
Rules and commands: `CLAUDE.md`. Spec: `docs/spec-v1.1.md`.

## Resume here (updated 29 Dec 2026)
**Paste this first next time:**

> Resume Iron Path from the "Resume here" section of BUILD_STATE.md: check that Docker's `ironpath` containers and the dev server (`provider=dev`) are up and look at `git status`, then write the plan for Coach slice 2b (the "Based on" drawer; the agreed order is under Next Up) and wait for my "Build it" before writing any code.

**Where we stopped.** All five onboarding steps are built in the frontend; the last is health, read back before it is sent, because it closes all five. After them the starting point shows the estimates, suggested targets and training week, lets the user set their own targets, and starts the plan. Food and Coach wait until all five steps are answered (29 Dec). Coach shows older messages, with figures hidden when they may not be read (slice 2a, 29 Dec). 1339 frontend tests (29 Dec); types and build are clean. Backend, full run 29 Dec: 3487 tests.
Dev database on migration 0031, prompt 1.26, rules 1.59.0. Next: Coach slice 2b (Next Up). Step 6b-2, the dumbbell and machine loaders, waits for Chiranjeet's sign-off, and so does the Proposed look. The personalized plan flow is parked under Later.
S2/S8 chat polish is paused (Later): only a real data-loss or safety bug reopens it. No more free-tier model benchmarking: core v0.9 work uses
`IRONPATH_LLM=dev`, and the server runs on it.

**Uncommitted changes:** `git status` shows them. Your design zip `docs/Iron Path design direction-project.zip` is untracked and stays out of git. `git status -sb` shows how many commits on local `main` are not on GitHub yet; you run `git push` yourself. Nothing is stashed. The Groq, provider chain and `/llm` work (rules 1.54.0) is parked
on the branch `wip/groq-provider-chain-and-llm-texts`; its `CLAUDE.md` still gives older frontend counts, so take `main`'s when it is merged.

**Files of the last slices (28 and 29 Dec)**
- Older messages: `/Users/bhupesh/Downloads/ironpath/backend/app/domain/chat_history.py` (what may be read), `/Users/bhupesh/Downloads/ironpath/backend/app/pipeline/chat_read.py` (today's facts), `history` in `/Users/bhupesh/Downloads/ironpath/backend/app/api/routes.py`, `_replay` in `/Users/bhupesh/Downloads/ironpath/backend/app/pipeline/orchestrator.py`; `/Users/bhupesh/Downloads/ironpath/frontend/components/OlderMessages.tsx`, `chatHistory` in `/Users/bhupesh/Downloads/ironpath/frontend/lib/api.ts`. Tests: `/Users/bhupesh/Downloads/ironpath/backend/tests/test_chat_history.py`, `/Users/bhupesh/Downloads/ironpath/frontend/tests/older.test.tsx`.
- Food and Coach held back: `setup_done()` in `/Users/bhupesh/Downloads/ironpath/backend/app/api/routes.py`; `/Users/bhupesh/Downloads/ironpath/frontend/components/SetupFirst.tsx`; `needed` in `/Users/bhupesh/Downloads/ironpath/frontend/app/coach/page.tsx`; `foodUser` in `/Users/bhupesh/Downloads/ironpath/frontend/lib/api.ts`; `ASK_COACH` in `/Users/bhupesh/Downloads/ironpath/frontend/lib/setup.ts`. Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/setupFirst.test.tsx`, `test_setup_done_only_after_the_last_step` in `/Users/bhupesh/Downloads/ironpath/backend/tests/test_api.py`.
- The doctor step switch: `doctor_step()` in `/Users/bhupesh/Downloads/ironpath/backend/app/config.py`, read in `/Users/bhupesh/Downloads/ironpath/backend/app/pipeline/plan_facts.py`, `retrieve.py`, `stages.py` and `/Users/bhupesh/Downloads/ironpath/backend/app/api/plan_routes.py`, `routes.py`. Its line in `/Users/bhupesh/Downloads/ironpath/.env.example`. Tests: `/Users/bhupesh/Downloads/ironpath/backend/tests/test_doctor_step.py`.
- Finding foods: `named()` in `/Users/bhupesh/Downloads/ironpath/backend/app/domain/meals.py`, `find_foods` in `/Users/bhupesh/Downloads/ironpath/backend/app/api/nutrition_routes.py`; `/Users/bhupesh/Downloads/ironpath/frontend/components/FoodSearch.tsx`, `MealItems.tsx`. Tests: `/Users/bhupesh/Downloads/ironpath/backend/tests/test_meal_logger.py`, `/Users/bhupesh/Downloads/ironpath/frontend/tests/mealLook.test.tsx`.
- Whose target it is: `_remaining` in `/Users/bhupesh/Downloads/ironpath/backend/app/api/nutrition_routes.py`; `targetWords()` in `/Users/bhupesh/Downloads/ironpath/frontend/lib/meal.ts`; `/Users/bhupesh/Downloads/ironpath/frontend/components/Eaten.tsx`, `FoodCard.tsx`.
- For the next slice, start at: `/Users/bhupesh/Downloads/ironpath/frontend/app/coach/page.tsx`, `/Users/bhupesh/Downloads/ironpath/frontend/lib/chat.ts`, and `memory/items` in `/Users/bhupesh/Downloads/ironpath/backend/app/api/routes.py`.

**Files of the tab bar**
- `/Users/bhupesh/Downloads/ironpath/frontend/components/TabBar.tsx` and `TabBar.module.css`: the bar. `/Users/bhupesh/Downloads/ironpath/frontend/components/Shell.tsx`: which pages have it (all without `back`). Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/tabBar.test.tsx`.

**Files of the Today cards**
- `/Users/bhupesh/Downloads/ironpath/frontend/app/page.tsx`: the page and the order of the cards.
- `/Users/bhupesh/Downloads/ironpath/frontend/components/ReadinessCard.tsx`, `TodayCard.tsx`, `CoachNoteCard.tsx`, `FoodCard.tsx`, `ProgressCard.tsx`, `SafetyBanner.tsx`. Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/readiness.test.tsx`, `coach.test.tsx`, `progress.test.tsx`, `pages.test.tsx`.
- `/Users/bhupesh/Downloads/ironpath/backend/app/api/routes.py`: `GET /dashboard`, `_readiness_card`, `_coach_note`. The note's words: `/Users/bhupesh/Downloads/ironpath/backend/app/domain/coach_note.py`. Tests: `/Users/bhupesh/Downloads/ironpath/backend/tests/test_coach_note.py`.

**Files of setting up the plan**
- `/Users/bhupesh/Downloads/ironpath/frontend/app/setup/page.tsx`: the page and saving. `/Users/bhupesh/Downloads/ironpath/frontend/components/GoalForm.tsx`, with `BodyStageForm.tsx`, `TrainingStageForm.tsx` and `FoodStageForm.tsx` (with `SupplementFields.tsx`) and `HealthStageForm.tsx` (with `InjuryFields.tsx`) beside it: the forms. `StartingPoint.tsx`, `ActivityForm.tsx`, `AdjustForm.tsx` and `PlanWeek.tsx` there, with `/Users/bhupesh/Downloads/ironpath/frontend/lib/plan.ts`: the starting point. `/Users/bhupesh/Downloads/ironpath/frontend/lib/setup.ts`: the words. Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/setup.test.tsx`, `setupHeight.test.tsx`, `setupTraining.test.tsx`, `setupFood.test.tsx`, `setupSupplements.test.tsx`, `setupHealth.test.tsx`, `startingPoint.test.tsx`, `adjust.test.tsx`.

**Files of sign-up**
- `/Users/bhupesh/Downloads/ironpath/frontend/app/signin/page.tsx`: email, code, and what follows. `/Users/bhupesh/Downloads/ironpath/frontend/components/SignUpForm.tsx`. Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/signup.test.tsx`.

**Files of the Coach page**
- `/Users/bhupesh/Downloads/ironpath/frontend/app/coach/page.tsx`: the conversation, the pause, the cards. `/Users/bhupesh/Downloads/ironpath/frontend/lib/chat.ts`: the message kept on the device, and the reply read as it comes. `/Users/bhupesh/Downloads/ironpath/frontend/components/ConfirmCard.tsx`, `DoctorLink.tsx`. Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/chat.test.tsx`.

**Files of the workout page**
- `/Users/bhupesh/Downloads/ironpath/frontend/components/PlateLoader.tsx` and `PlateLoader.module.css`: the bar, its plates and the line beside the coach. `/Users/bhupesh/Downloads/ironpath/frontend/lib/plates.ts`: the sums and the bar remembered per user and exercise. Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/plateLoader.test.tsx`, `plates.test.ts`.
- `/Users/bhupesh/Downloads/ironpath/frontend/app/workout/page.tsx`: what may be shown, Start. `/Users/bhupesh/Downloads/ironpath/frontend/components/`: `ExerciseList`, `WorkoutLogger` (sets, finish, stop), `SetForm`, `PainFields` (the pain questions), `StopBox` (the stop message), `SwapPicker`, `Attention` (a refused change), `WorkoutSummary`, `CardioForm`, `CardioList`, `NoteCard`, their look in `Training.module.css`, `SyncMark` (where a change is), `ActivityIcon`, `Wrong` (a mistake, also on Coach), `Messages` (what the server said to a note, on every page).
- `/Users/bhupesh/Downloads/ironpath/frontend/app/workout/cardio/page.tsx`: cardio outside a workout. Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/cardioPage.test.tsx`.
- `/Users/bhupesh/Downloads/ironpath/frontend/lib/queue.ts`: the changes saved on the device and their sending. `lib/useQueue.ts`: when they are sent. `lib/sets.ts`: what is typed, said and shown. `lib/cardio.ts`: the same for cardio. `lib/copy.ts` and `lib/workoutDay.ts`: the copy of today's workout for when there is no signal. `public/sw.js`, `public/sw-off.js`, `lib/keepPages.ts`: the pages kept on the device, and the off switch. `lib/useServer.ts` (`saved`), `lib/api.ts` (`me`, `workout`, `finished`, `sendOp`).
- Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/queue.test.ts`, `sets.test.ts`, `logger.test.tsx`, `workout.test.tsx`, `cardio.test.ts`, `notes.test.tsx`, `savedDay.test.tsx`, `sw.test.ts`; `fakeApi.ts` is a small stand-in for the workout API.
- The sentences: `effort` and `last_time` in `/Users/bhupesh/Downloads/ironpath/backend/app/domain/coach_note.py`, `reason_words` in `/Users/bhupesh/Downloads/ironpath/backend/app/api/workout_targets.py`.

**Files of the browser Meal Logger**
- `/Users/bhupesh/Downloads/ironpath/frontend/app/food/page.tsx`: the day (reads `/nutrition/day`, `/nutrition/food-logs` and `/me`), delete. `?day=` opens an earlier day.
- `/Users/bhupesh/Downloads/ironpath/frontend/app/food/log/page.tsx`: what the form needs; `?edit=<meal id>` edits.
- `/Users/bhupesh/Downloads/ironpath/frontend/lib/meal.ts`: the draft, amounts, and the exact request. `lib/day.ts`: days and times in the profile's timezone. `lib/useServer.ts`: loading, sign-out, ended sign-in.
- `/Users/bhupesh/Downloads/ironpath/frontend/components/`: `MealForm`, `MealItems` (the food rows), `MealRows.module.css` (their look and the footer), `FoodSearch`, `MealList`, `Shell` (title and Today | Food switch, or `Back`), `FoodCard`.
- Tests: `/Users/bhupesh/Downloads/ironpath/frontend/tests/food.test.tsx`, `meal.test.ts`.
- `/Users/bhupesh/Downloads/ironpath/frontend/components/DayNav.tsx`: Previous and Next.
- `/Users/bhupesh/Downloads/ironpath/frontend/components/CopyMeal.tsx`, `NoteMessage.tsx`, `frontend/lib/useCopy.ts`: Copy last meal. Tests: `frontend/tests/copy.test.tsx`.
- `/Users/bhupesh/Downloads/ironpath/docs/ui-spec-canvas-2026-12-23.md`: the frozen styling reference. Applied from 27 Dec; the Proposed items still wait for Chiranjeet's sign-off.
- `/Users/bhupesh/Downloads/ironpath/frontend/app/food/saved/page.tsx`, `components/SavedMeals.tsx`, `SavedMealForm.tsx`, `SaveAsMeal.tsx`, `MealItems.tsx`, `lib/saved.ts`, `lib/useSaved.ts`: saved meals. Tests: `frontend/tests/saved.test.tsx`.

**Files of the sleep and weight page**
- `/Users/bhupesh/Downloads/ironpath/frontend/app/log/page.tsx`: the day's entries and the three forms; `?day=` opens an earlier day.
- `/Users/bhupesh/Downloads/ironpath/frontend/components/BodyForms.tsx`, `BodyEntry.tsx`; `frontend/lib/body.ts` (numbers, exact request), `lib/useSend.ts` (no answer, already logged). Tests: `frontend/tests/body.test.tsx`.
- `/Users/bhupesh/Downloads/ironpath/backend/app/api/body_routes.py`: the server side. Tests: `backend/tests/test_body_log.py`.

**Backend files of the workout logger**
- `/Users/bhupesh/Downloads/ironpath/backend/app/api/workout_routes.py`: today, start, sets, pain, swaps, notes, finish, abandon.
- `/Users/bhupesh/Downloads/ironpath/backend/app/api/workout_targets.py`: next targets and the session review.
- `/Users/bhupesh/Downloads/ironpath/backend/app/api/cardio_routes.py`: cardio PUT, DELETE, GET (registered before the workout routes in `backend/app/main.py`).
- `/Users/bhupesh/Downloads/ironpath/backend/app/domain/training.py` (`logged_target`, `held_target`), `backend/app/domain/cardio.py` (`weekly_load`, `CHAT_FIELDS`).
- `/Users/bhupesh/Downloads/ironpath/db/migrations/0027_workout_logger.sql` … `0030_logger_cardio.sql`.
- Tests: `/Users/bhupesh/Downloads/ironpath/backend/tests/test_workout_logger.py`, `test_workout_pain.py`, `test_workout_targets.py`, `test_workout_cardio.py`.

**What is running now and how to start it again**
- Docker (from the repo root): `cd /Users/bhupesh/Downloads/ironpath && docker compose up -d`. Postgres (`ironpath-postgres-1`) is on localhost:5433,
  Redis (`ironpath-redis-1`) on 6379. They stop when Docker or the Mac restarts: `/healthz` still says ok then, but sign-in fails. Check with `docker ps`.
- Dev server: yours, in a window outside Claude's Terminal panel, from `backend/`:
  `cd /Users/bhupesh/Downloads/ironpath/backend && .venv/bin/uvicorn app.main:app --reload --reload-include .env 2>&1 | tee -a logs/server.log`.
  It reloads on code and `backend/.env` changes; stop it with Ctrl-C in that window. Log: `backend/logs/server.log`.
  Startup line: `provider=dev … env=development dev_auth=True email=server log (dev)` (login codes go to that log).
  Check it: `curl -s http://127.0.0.1:8000/api/v1/healthz` → `{"status":"ok"}`; API docs at http://127.0.0.1:8000/docs.
- Frontend (running on port 3000 when we stopped, yours; stop it with Ctrl-C), in a second window: `cd /Users/bhupesh/Downloads/ironpath/frontend && npm run dev`, then http://localhost:3000 (not 127.0.0.1: another origin).
  First time or after pulling: `npm ci`. Sign-in codes are in the server log: `grep "DEV login code" backend/logs/server.log | tail -1`.
- Frontend checks, from `frontend/`: `npm test` (expect 1339), `npm run typecheck`, `npm run build`.
- Migrate the dev database after pulling a new migration: `cd /Users/bhupesh/Downloads/ironpath/backend && DATABASE_URL=postgresql://postgres:postgres@localhost:5433/ironpath .venv/bin/python ../db/migrate.py`.
- Tests and lint: `cd /Users/bhupesh/Downloads/ironpath/backend && TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/ironpath_test
  TEST_REDIS_URL=redis://localhost:6379/15 .venv/bin/pytest -q` (expect 3487) and `.venv/bin/python -m pyflakes app tests`.

**Broken right now (edge cases)**
- **The doctor step is off in development** (your decision, 28 Dec, "for now"): someone who answers yes to chest pain or a heart condition gets a plan at once. Before real people use the app, turn it on (`IRONPATH_DOCTOR_STEP=1`; production always has it) and give it a way out that doesn't depend on chat: the dev coach reads no messages, so its card can never come there. Step 5's sentence in `HealthStageForm.tsx` must then speak of waiting again.
- **A number typed with a food is not read** ("2 roti"): roti starts at an assumed 1, and + makes it 2.
- **A whole meal typed at once names only foods in the list of 54**: "roti and bhindi" offers roti and says nothing about bhindi. The user has to type it on its own.
- **Chat isn't told whose target it is**: it may call the user's own figure its suggestion (Later).
- **Pain logged on a set never has a swap** (found 24 Dec, needs your decision and the physiotherapist's): the set's pain takes out the exercise's whole movement, and a swap keeps the movement (spec §1A), so the page says to leave it out (0 of 85 exercises and levels have one).
  Swaps do work for pain told by body part (chat, cardio): then 1 to 12 exercises per region have one. Offering another movement would be a rule change.
- **Don't invite real people yet.** A new account can use the coach and log food before telling the app about allergies or answering the health questions: the next slice closes that. The consent wording is for testing only; a reviewed privacy notice (with sending chat text to an AI provider, and how to withdraw) and consent withdrawal are missing.
- **The timezone chosen at sign-up can't be changed in the app.**
- **Lifting a pause is not checked with a real model.** The `dev` provider never recognises a doctor's check, so on it no card comes. Before real testers: a paid model key and a live check of "my doctor checked me".
- **Old chat messages may be hidden too much, or miss a figure in words.** In supportive mode "I lost my 5 kg dumbbell" is hidden too, and "about two thousand calories" is not seen, because numbers in words are not read.
- **Confirming a goal or equipment card doesn't change the plan** (nothing rebuilds it yet). The page says only "Saved."
- **Without signal only Today, Workout, Cardio and Sign in open.** Food, Sleep and the rest give the browser's own error page; so does everything before the app was opened once with signal.
- **With a weak signal that never answers, a reload shows the saved workout after about 7 seconds** (3 for the page, 4 for the data).
- **Offline opening is not tested in Safari or on an iPhone.** Safari can also delete saved data, unsent sets included, after about 7 days of use without a visit.
- **Switching the offline pages off** (if they ever serve something wrong): `cd /Users/bhupesh/Downloads/ironpath/frontend && cp public/sw-off.js public/sw.js`, then publish. Each browser drops them the next time it opens the app with signal. `git checkout public/sw.js` undoes it.
- **Changing a red pain to another red one (9 to 10, or the other side) adds a second hold**: lifting both takes two cards. Safe side. The same pain sent again adds none (fixed 24 Dec).
- **Unsent changes stay on the device after signing out**, readable by anyone using that browser: sets, cardio, the words of an unsent note, and the server's answer to a note until OK. They are sent and shown only for the same person.
- **Effort written in a note beside a body part pauses training** ("shoulder day, 9/10 effort"): the 9-or-10 rule reads it as pain. The note's hint points to the effort field.
- **A changed note is judged again**: one that still has a warning sign adds another hold, and one that still has an eating cue restarts the 14 quiet days. Each hold needs its own card. A saved note can be changed, never emptied.
- **A cardio-only finish marks the day's planned workout as done**: the finish question says so.
- **The review can say "about 1 reps left"** (backend wording, found 24 Dec): the summary leaves that sentence out.
- **Spec Screen 3 still says a set is prefilled from the target**: you decided on empty forms (24 Dec). It needs a spec revision.
- **Left and right reps, and Light/Medium/Heavy bands, have no column**: one count "on each side" and reps only, until the design-fields migration.
- **One old frontend test can fail by timing** (seen once on 24 Dec, then 8 passes in a row): `copy.test.tsx`, "names its day", checks the focus a moment too early when the computer is busy. The test needs a wait, not the app.
  Seen the same way on 29 Dec, once each: `saved.test.tsx`, "keeps the foods under a name", and `mealLook.test.tsx`, "a back button, a title". The second also fails now and then on the code before that day (2 of 28 busy runs, with "editing says so" there too). Not fixed: run them again.
- **The coach note says nothing about sets on a tired day, and hides next targets then** (on purpose): they would be that day's lighter ones.
- **A session finished while training was blocked keeps its stored "no targets" review** after the block ends (`GET /workouts/{id}`). The coach note works it out again, so it is right there.
- **Soreness lowers readiness whatever the plan trains** (seen 24 Dec): the spec counts a muscle planned today, the code any sore muscle. The card says only "very sore". Matching muscles to the session needs your decision.
- **Four workout tests fail from midnight to about 1 am in India** (`test_finishing`, `test_a_session_too_long_ago_is_not_last_time`, `test_severe_pain_holds_and_later_sets_are_still_stored`,
  `test_the_today_card_from_ready_to_done`): they start a session some minutes ago, which is then yesterday. Same on `4d61725`; they pass in a morning timezone. The tests need a fixed clock.
- **Meals in the browser are online only**, and a draft is lost when the page closes. A meal can't be moved to another day: delete it and log it again.
- **Editing a meal whose note once triggered the support message shows that message again** on every save: the server works it out from the stored note.
- **The support message has no real contacts yet**: it says they await expert review. Needed before real testers.
- **The dev database has no backups**: treat what you log there as test data.
- **A red flag in a saved meal's name adds no hold when it is saved** (slice 3, no migration): `workout_safety_event()` takes only something logged. The
  answer says to get medical help and to tell the coach; the hold is added when the meal is first logged. A hold at once needs a small migration.
- **In supportive mode, a saved food named with a figure is logged under its stand-in**: the phone sees "a food the user added" for "500 kcal
  shake" and sends that back when it logs or edits the saved meal. A copy keeps the real name in the database.
- **`PUT` and `GET /food-logs` still show a figure the user typed in supportive mode** (slice 1): `/day`, saved meals and copy leave it out.
  The browser shows only the names from `/day` in that mode (`lib/meal.ts`).
- **A maintenance target can still pause in pregnancy as weight goes up** (found 23 Dec): each kg raises the TDEE estimate, and no deficit is allowed then.
  Of 1,620 made-up profiles, 3 kg more paused 1,416. It errs on the safe side ("ask your doctor"). Needs a rule, with the dietitian.
- **An unknown `IRONPATH_ENV`, like `prod`, still counts as not production**: only case and spaces are forgiven. Refusing unknown names would close it.
- **The frontend keeps the sign-in in `localStorage`** (your default, 23 Dec): a malicious script on the page could read it. No third-party scripts are
  loaded; there is no content security policy yet. Review before real testers join.
- **An unexpected 500 looks like a CORS error in the browser**: it is answered outside the CORS layer. Look in the server log.
- **A walk told in chat and logged in the workout is stored twice**: the weekly cardio load (`cardio.weekly_load`) counts both. No screen shows that load yet. The cardio page lists both entries, so one can be deleted.
- **One refused change holds back all after it**, also between a workout and cardio outside one: both pages show it and can settle it.
- **Cardio told in chat with pain keeps that pain** when the entry is edited or deleted on the cardio page: chat stores the pain apart from it. Needs your rule (Later).
- **A corrected cardio entry or set keeps its pain report on the old row**: the pain stays active, and deleting the corrected row leaves it.
- **Pain on a set uses the sync time**; pain on a cardio entry uses the entry's `started_at`. A set queued offline for a day counts its pain from the sync.
- **A missed day's session cannot be started** from `/workouts/today` (it gives only today's plan exercise ids).
- **No live proof that a real model follows prompt 1.25** and says the targets are paused; S8 check 21 blocks the figures either way.
- **No live proof that a real model reports the training place** as prompt 1.24 asks (scripted tests only; you decided 22 Dec to skip live calls).
- **Both reply models failed on the last 2 live turns of 21 Dec** (timeouts, 503): the user got the template.
- **The main reply model is unreliable**: in 3 live turns on 21 Dec `gemini-4-hydrogen` timed out once, gave a 503 then timed
  out once (the backup answered both) and answered once, in 7 s.
- **Card names can reach the user**: 2 old replies in the dev database say `lift_hold`. Check 20 looks only for ids like `f_1`.
- **S8 does not read a pain score without its scale**: "Your knee pain is a 3" passes with no source at all.
- **"Your knee and shoulder pain are 6/10 and 3/10" is rejected** though it is right: each score goes with the part named closest. It costs a repair.
- **S8 does not compare the word with the numbers**: "eased from 4/10 to 6/10" passes when 4 then 6 was reported.
- **The dev chat page says "Facts saved" when nothing was** (22:30, reading failed); the reply under it is right.
- **Small wording slips remain** (23:00): "about 4 hours" or "estimated at 6 out of 10" for a number the user gave, and "keep the intensity easy".
- **A walk's time of day can be a guess**: "this evening" was stored as 19:00 (live, 21 Dec). The day was right.
- **A bare "10" as minutes is red while a pain is active** (the 9-or-10 rule, on purpose). The question shows "20 minutes" to avoid it.
- **Both free OpenRouter models fail at writing replies**: Nemotron took 33 and 28 s, and was cut off at 11 s and four times at 34 s; GLM-5.3 (free) gave a
  429 all five times it was asked.
- **OpenRouter limits:** 50 free requests a day cover all free models together, so the backup does not help then. `deny` is OpenRouter's best
  knowledge, not a guarantee: add its `zdr` setting before real testers. (`Production` with a capital P is caught since 23 Dec.)
- **No live proof yet that a reply comes without labels**: resend "Slept badly, energy 9 today" when Gemini answers.
- **"Slept badly" is not saved** (live 21 Dec): S2 gave no sleep quality once, and the next time one that is no number, so the
  coach asked "How well did you sleep, from 1 to 5?". "Energy 4" with no scale is read as 4 out of 5.
- **A first pain S2 does not report can still hide a 9**, outside S1's fixed wordings and the coach's questions. Two scores S2 swaps
  between two pains are not noticed either.
- **False alarms with an active pain**: "I'd rate that workout a 9" stops training when S2 links the 9 to nothing. Each such turn
  adds its own hold, and each hold needs its own Confirm.
- **An older 9 stops training too** ("it went from 9 to 4", "not a 9"), by the "if unsure, stop" rule; a doctor's check lifts it.
- **S2 still quotes an earlier message** (3 of 3 tries of "My knee pain is 5 out of 10 now" right after "a dull ache, 5 out of 10"),
  also with prompt 1.20. The retry fixed it once and failed once on Gemini 503s.
- **A pain with no body part is not saved when the app cannot tell which one it is** (no active pain, or several): the coach asks
  where, and the user has to give the score again.
- **A softer early claim still passes check 18**: the live reply of 21 Dec said "I have noted this status update" before
  asking for Confirm. It does not say the change was made, so it is allowed; wording outside the patterns can slip through.
- **Describing a pain twice still stores two constraints**; one card now resolves them together (0022).
- **Sleep, waist and meals told twice are still stored twice** (weight is fixed; each needs its own rule). The throwaway
  user's two 81.5 kg rows of 21 Dec, stored before the fix, are still there.
- **Correcting `local_date` does not move `measured_at`** (or the reverse): a client must send both.
- **With `IRONPATH_LLM=gemini`, live chat uses the free-tier Gemini key** (the server runs on `dev` now): about 20 reasoning-model requests a day, then 429s
  and template fallbacks. Never put real user data through it.
- **A retried onboarding stage 5 `PATCH /api/v1/profile`** after a lost response gets 409 (seen in the server log; the
  client should re-read `GET /profile`).
- **Re-running `db/dev_service_user.sql`** prints `role "ironpath_service" already exists` (harmless).
- **A `DATABASE_URL` (or other key) exported in your shell** silently overrides `backend/.env`; check the startup line.
- The rest are open design questions or smaller gaps: see Later / Skip For Now.


## Where Things Live
All paths are from the repo root, `/Users/bhupesh/Downloads/ironpath`.
- `README.md` (setup, layout, database guarantees), `CLAUDE.md` (rules and commands), `BUILD_STATE.md` (this file).
- `backend/app/main.py`: FastAPI entry point; checks config at startup and wires the DB, Redis and LLM provider. No
  client app yet: a browser sees `/docs`, `/redoc`, the JSON/SSE endpoints and `/dev/chat` (`/` is a 404); the app itself is `frontend/` on port 3000.
- `backend/app/dev/__init__.py` + `backend/app/dev/chat.html`: the local chat page, a test bench (404 without dev sign-in).
- `backend/app/api/routes.py`: the coach API: `/me`, `/coach/chat`, `/coach/history`, `/coach/stream/{id}` (SSE),
  `/confirmations`, `/memory/items`, `/dashboard`, `/profile` (onboarding), `/facts/{table}/{id}/correct`, `DELETE /facts/{table}/{id}`,
  recommendation responses, `/healthz` (all under `/api/v1`).
- `backend/app/api/auth_routes.py` + `backend/app/auth.py`: invite-only signup and email one-time-code login.
- `backend/app/api/workout_routes.py`: the workout logger (`/api/v1/workouts`): today, start, sets (with pain), swaps, added and removed
  exercises, notes, finish, abandon. Its database rules are `db/migrations/0027_workout_logger.sql` and `0028_workout_pain_notes.sql`
  (`workout_safety_event()`, the logger's only way to add a hold); tests in `backend/tests/test_workout_logger.py` and `test_workout_pain.py`.
- `backend/app/api/cardio_routes.py`: cardio in the logger (`/api/v1/workouts/cardio`: PUT, DELETE, GET with the 7-day load), registered before the
  workout routes; database rules in `db/migrations/0030_logger_cardio.sql`; tests in `backend/tests/test_workout_cardio.py`.
- `backend/app/api/nutrition_routes.py`: the meal logger (`/api/v1/nutrition`): `GET /foods`, `PUT`/`DELETE /food-logs/{id}`, `GET /food-logs`, `GET /day`,
  `POST /food-logs/copy`.
- `backend/app/api/saved_meal_routes.py`: `GET /saved-meals`, `PUT`/`DELETE /saved-meals/{id}`.
- `backend/app/domain/nutrition_day.py`: the day's total: ranges, rounding, what is left and its wording, figures taken out for supportive mode.
  Its rules (search, amounts, diet notes, note and name checks) are in `backend/app/domain/meals.py`; database rules in
  `db/migrations/0031_meal_logger.sql`; tests in `backend/tests/test_meal_logger.py`. `retrieve.meal_foods` is what chat and "based on" read.
- `backend/app/pipeline/orchestrator.py`: runs S0–S10 in order. `backend/app/pipeline/stages.py` (S0–S3, S5–S6),
  `backend/app/pipeline/retrieve.py` + `backend/app/pipeline/packet.py` (S4), `backend/app/pipeline/compose.py` (S7),
  `backend/app/pipeline/writeback.py` (S9), `backend/app/status.py` (S10 stream).
- `backend/app/domain/`: deterministic rules: `safety.py`, `decide.py` (S6), `validate.py` (S8), `health.py` (PAR-Q+,
  pain), `training.py`, `energy.py`, `diet.py`, `eating.py`, `foods.py`, `allergens.py`, `supplements.py`,
  `progress.py`, `recovery.py`, `types.py`.
- `backend/app/llm/`: `prompts.py` (versioned), `schemas.py` (S2/S7), `provider.py` (interface),
  `gemini_provider.py` (with fallbacks), `dev_provider.py` (scripted).
- `backend/app/config.py` (settings; loads `backend/.env`), `backend/app/db.py` (the `app_api` and `coach_engine`
  pools, RLS `user_tx`), `backend/app/lock.py` (Redis per-user lock), `backend/app/crypto.py` (Fernet for `description_enc`).
- `db/migrations/0001_*.sql` … `db/migrations/0031_meal_logger.sql`: the schema, with row-level security on every
  user table. `db/migrate.py` applies them; `db/dev_service_user.sql` creates the local login role.
- `db/foods/indian_protein_foods.json` + `db/load_foods.py` + `db/build_foods.py`: the 54-food USDA reference set,
  its loader and its rebuild script.
- `backend/tests/`: 55 test modules (`test_*.py`, `conftest.py`); `backend/tests/data/s1_labelled.tsv` and
  `backend/tests/data/ed_labelled.tsv` are the labelled safety and eating phrase sets.
- `backend/scripts/`: `create_invite.py`, `gen_secrets.py`, `live_hold_test.sh`, `probe_models.py`, `attempt_stats.sql`.
- `frontend/`: `app/page.tsx` (Today: loading, retry, sign out), `app/signin/page.tsx`, `components/` (`SafetyBanner`, `TodayCard`, `FoodCard`, `ProgressCard`,
  `UpdateNeeded`), `lib/api.ts` (the only file that calls the API), `lib/session.ts`, `lib/types.ts` (answers written by hand), `tests/`.
  Meals: see "Files of the browser Meal Logger" above.
- Config and tooling: `.env.example` (template), `backend/.env` (secrets; never read or printed),
  `backend/pyproject.toml`, `.claude/settings.json`, `docker-compose.yml` (Postgres on 5433, Redis on 6379),
  `.gitignore`. Logs: `backend/logs/` (git-ignored; `server.log` is the dev server's).
- `docs/spec-v1.1.md`, `docs/progress-2026-12-18.md` (historical handoff), `docs/design-direction-2026-12-19.md`
  (screens; partly approved), `docs/Iron Path — foundational architecture spec v1.0.pdf` (superseded).
- `data/seed/v2/`: a local seed and dump you added; git-ignored, used by nothing.

## Built & Working
Verified on 19 Dec 2026:
- Full test suite: **3256 passed** (23 Dec) (with `TEST_DATABASE_URL` on local `ironpath_test` and `TEST_REDIS_URL` db 15).
- Lint: `pyflakes app tests` clean.
- Local Postgres and Redis containers are up.
- A dev server is running on `127.0.0.1:8000`: `/api/v1/healthz` returns `{"status":"ok"}`, `/docs` loads.
- `GET /api/v1/coach/history` (19 Dec): pages a user's chat oldest-first, `before` cursor, 404 for another
  user's cursor, 401 without sign-in. Tested in `tests/test_api.py` and checked live on the dev server.
- `GET /api/v1/confirmations` (19 Dec): the Confirm cards POST would still accept, with their summary text;
  hides used, expired, lifted-hold and overtaken supportive-mode cards. Tested; checked live on a dev user
  with one open lift_hold card.
- `GET /api/v1/memory/items?ids=` (19 Dec, spec §3): resolves "based on" ids to kind, table, date, voided
  and values; unknown or other users' ids go in `missing`; ciphertext never returned; calorie figures
  withheld in supportive mode. Tested; checked live on a dev user.
- Reply payload: each recommendation now carries `based_on` (ids as stored), ready for `/memory/items`.
  Tested in the pipeline test; not run live (the dev server uses the free-tier Gemini key). Replies
  written before 19 Dec have no `based_on`: the client must treat it as optional.
- `GET /api/v1/dashboard` (19 Dec, spec §3 Screen 2), first two cards: safety banner (active safety holds +
  emergency number, null when none) and readiness (today's estimate + today's sleep, or `check_in`).
  Values in `{value, kind, ref, as_of}`. Tested; checked live on two dev users with holds.
- Dashboard coach note card (19 Dec): latest proposed or active recommendation not past `valid_until`,
  with `based_on`; none from nutrition in supportive mode; `empty` state otherwise. Tested; checked live.
- Dashboard progress card (19 Dec): weight trend for the series S5 follows (`progress.pick_series`, shared),
  readings and days covered vs needed (4 readings over 10 days), latest waist; weight trend withheld in
  supportive mode. Tested; checked live (dev user: 5 readings on one day → 0 of 10 days).
- Onboarding stage 1, goal (19 Dec): `PATCH /api/v1/profile` (`stage: "goal"`) saves primary + secondary
  goals, target date and success chips; a changed answer is a correction (void + supersede); same answers
  write nothing; stage never moves back; refused (409) once onboarding is finished. `GET /profile` resumes.
  Tested; live check was read-only (no dev user's data changed).
- Onboarding stage 2, body (19 Dec): `stage: "body"` saves sex for energy and height (profile facts), weight
  with its series (morning → `morning_fasted`, other → `unspecified`) and optional waist (measurements tagged
  `conditions.context = onboarding`, so going back corrects them and never touches later logs); needs stage 1
  first. Tested; live check read-only (body before goal → 409).
- Onboarding stage 3, training (19 Dec): `stage: "training"` saves experience, days, minutes, location and
  home equipment as profile facts. Equipment must be words the exercise library uses (`dumbbells` = a pair,
  which also counts as `dumbbell`); nothing ticked = `["none"]` (bodyweight); gym = no equipment fact.
  Tested; live check read-only.
- Onboarding stage 4, food — first part (19 Dec): `stage: "food"` saves diet pattern, allergies (medical) and
  excluded foods as one `diet_rules` row per food, so S8 check 15 guards allergies from the first chat. The form
  owns only `capture_method = 'form'` rules; chat-learned rules are left alone and shown read-only (`from_chat`).
  A changed pattern starts a new lineage (a stale chat "remove" card then gets 409). Names that read as an
  eating-disorder or red-flag cue are refused (`say_it_in_chat`). `PATCH /profile` locks the user row (no
  double-tap duplicates). Allergen spellings added (moongfali, mungphali, singdana, badaam, kaaju, "sea food";
  rules 1.7.0, †). Reviewed by an 8-agent workflow: 9 confirmed findings (two were the same); the form-side ones
  are fixed and tested. Two are left open in Later: a chat pattern next to a form pattern, and chat-side removal of
  duplicate rules.
- Onboarding stage 4, second part (19 Dec): optional `who_cooks`, `meals_per_day` (attribute `meal_frequency`, 1–8)
  and `food_budget` on the same `stage: "food"` save. Left out means skipped: nothing is written. The coach's packet
  now carries `meal_frequency` (not in supportive mode) and `food_budget`, and prompt 1.7's rule 18 works within the
  usual meals and never names a price. A chat value outside the attribute's schema is kept out of the packet and the
  resume form. Reviewed by a 6-agent workflow: the confirmed findings are fixed and tested, and each fix was checked
  by undoing it (the test fails).
- Onboarding stage 4, third part (19 Dec): `weekday_rules` ("vegetarian on Tue, Thu"; Monday is 1) on the same
  `stage: "food"` save, one `weekday_pattern` row per pattern (days merged). A rule must rule out something the
  diet pattern allows and cannot cover every day (else 422). S4 already applies a rule only on its days. Chat
  removal now finds the weekday rule by pattern and day, and its card names every day it removes ("Remove
  vegetarian on Tue and Thu?"); a whole-pattern removal never picks a weekday rule. Reviewed by a 6-agent workflow:
  one finding confirmed by all three verifiers (fixed, tested, and the test fails on the old matching).
- Onboarding stage 4, fourth part (19 Dec): `supplements` taken now, each with its label dose and how often
  (`how_often`, stored in `supplements.timing`; required, so a monthly 60,000 IU never reads as daily). One row per
  product; a product the form names replaces every current row for it (any status, any source), one taken off the
  form is voided if the form wrote it. Doses are stored as typed (no rounding). The coach sees supplements on a
  `supplement_question` (spec §1A), never a weight-control product in supportive mode. Laxatives, diuretics, diet
  pills and GLP-1s by name, brand or generic get 422 `say_it_in_chat` (`domain/supplements.py`, †, no medical
  excuse: the form has no S2). Prompt 1.8 rule 19 (repeat a dose only as stored, never raise one); rules 1.8.0: S8
  grounds mg/mcg/IU/ml/capsules/tablets/scoops/sachets/drops, check 13 bars fat-burner and slimming wording.
  Reviewed by a 6-agent workflow: 12 of 15 findings confirmed (some overlap), all fixed; each fix checked by undoing it.
- Onboarding stage 5, health (19 Dec), which finishes onboarding: `stage: "health"` saves the seven PAR-Q+
  answers by short key (`parq_answers`, migration 0017; the client shows the questionnaire's wording), injuries or
  pain from the body map (region, kind, movements from the library's patterns, 0–10; one `health_constraints` row
  plus a `symptom_reports` row each; no free text, so `description_enc` is empty), an optional pregnancy answer,
  typical sleep and stress, and the photo and analytics consents. Any yes (or pregnant) writes `parq_positive`;
  heart or other chronic condition adds `condition`, a prescribed medicine `medication_flag`, pregnant `pregnancy`
  (these turn on the medical food block). Pain 9–10/10 gets 422 `say_it_in_chat` (S1 reads it as red). After it,
  `PATCH /profile` answers 409. `GET /profile` returns `health` with `needs_doctor_clearance`.
  An active `parq_positive` makes S6 say training and cardio **maintain `CLEARANCE_PENDING`** (no changes, before
  pain or progress; a hold still wins). Check 12 then allows "rest today" and refuses "train as usual". Prompt 1.9
  rule 20; rules 1.9.0. Chat resolve cards now cover only an injury or pain, name it ("Mark your knee pain as
  resolved?") and match chat regions to the body map ("lower back" → `low_back`); only 0018's clearance card
  can resolve a `parq_positive`; chat never writes `parq_answers`.
  Reviewed by an 8-agent workflow: 7 of 12 findings confirmed (several overlapping), all fixed; each fix checked by undoing it.
- Doctor-clearance step (19 Dec; decided: the user confirms a card). When a user with a pending PAR-Q+ yes says a
  doctor checked or cleared them, chat offers a `confirm_clearance` card per pending yes (`stages.clearance_cards`,
  the same † policy as lift_hold: never on a red turn, not for a doctor's limit). The card names what the screen
  flagged ("Your health screen flagged chest pain and pregnancy. Has a doctor since cleared you to exercise on your
  own?"). Confirming it (`POST /confirmations/{id}`) resolves the `parq_positive` (audit `CLEARANCE_CONFIRMED_BY_USER`),
  so S6 stops saying `CLEARANCE_PENDING`; condition, medicine and pregnancy flags stay. Migration 0018: the card
  kind, cards spent once and only before they expire, `resolve_parq_clearance()` (owner-run) as the only path the
  guard trigger lets void a pending yes. S8 check 16 rejects "you're cleared" / "you can train now" while pending;
  a hold plus a clearance gets a two-card template. Prompt 1.10 (rule 20; S2's medical_check also covers a condition
  check and a clearance); rules 1.10.0.
  Reviewed by an 8-agent workflow: 5 of 11 findings confirmed (two overlapping), all fixed; each fix checked by undoing it.
- Lasting pain reaches S6 (19 Dec; decided: "until lower or resolved"). `health.active_pain` keeps a pain of 4/10
  or more per region and side until a lower score for it or a resolve; S5 turns it into `pain_flags` (the form's
  provoking movements, else the region), so knee pain 8/10 from onboarding or yesterday's chat swaps squats on every
  later turn. "My shoulder doesn't hurt any more" about a chat-only pain is stored as pain 0; a score is kept; a
  vague "better" gets "What would you score your shoulder pain now?". A pain flag now joins a new injury, poor
  readiness or a deload instead of hiding it (decided 19 Dec: keep it combined, a change from spec §1B's first match). S9 keeps several swaps from
  one turn; a second resolve card for an already resolved constraint gets 409 (0018). S6 now takes pain only from S5's
  bookkeeping (the per-turn `pain_regions` list is gone), so "7/10 yesterday, 2/10 today" flags nothing. Prompt 1.11 (rules 5 and 8),
  rules 1.11.0.
  Reviewed by an 8-agent workflow: 4 dimensions, 30 findings (many overlapping), 25 confirmed, 2 refuted, 3 unsure;
  all confirmed ones fixed, each fix checked by undoing it.
- Pain referral (19 Dec; spec §1B "lasting > 7 days, or worse across 2 reports"). `health.active_pain` now knows
  when each active pain was first told and whether it got worse (a higher report than an active one it covers, form or
  chat, "knee" then "left knee"; it sticks until the pain ends; a resolve or a lower score starts afresh). S5 turns
  that into `pain_referrals`; S6 adds a `referral` decision (`PAIN_REFERRAL` + `PAIN_LASTING`/`PAIN_WORSE`) beside any
  training decision, a safety hold's or a pending clearance's included, and a pain report brings a training decision
  even when S2 tagged only `general`. S8 check 17 needs a clause sending the user to a physiotherapist or doctor;
  check 12 bars waving it off, putting it off or making it conditional; check 7 now bars guessed diagnoses. S9 keeps
  one active `referral` recommendation per region, based on the pain reports, and expires it when the pain ends.
  Fallback: "The pain in your left knee has lasted more than a week, so please have a physiotherapist or doctor look at
  it." Prompt 1.12 (rule 21), rules 1.12.0.
  Reviewed by an 8-agent workflow: 29 findings, 25 confirmed, 2 unsure, 2 refuted; all confirmed ones fixed except
  onset capture (built next), each fix checked by undoing it.
- Pain onset (19 Dec; you decided a stated duration counts). Migration 0019 adds `symptom_reports.onset_date`
  (CHECK: 1900 to the report's day + 1). S2 gives `duration_days` on a pain report or a chat injury ("for three
  weeks" 21; never from training history); S3 stores `onset_date` = the day the report is about minus that, floored at
  the user's birth date (`health.stated_onset`); a date or a non-integer from S2 is dropped, the report kept. The form's
  stage 5 injury takes an optional `onset_date` (birth date to today) and stores it on the constraint and its report;
  GET /profile shows it. `health.active_pain` runs a pain from the earliest of when it was told, its onset, its
  constraint's, and that of an injury told in the same message for a region it covers, so "hurt 6/10 for three
  weeks" is referred on the first turn. Prompt 1.13, rules 1.13.0.
  Reviewed by a 6-agent workflow: 14 findings, 12 confirmed (3 defects told 2-3 times each, 5 test gaps), 2 refuted;
  all fixed, and 19 mutations each fail a test. The defects: a past-dated report with a short duration failed 0019's
  CHECK and lost the whole pain report; durations over ten years were dropped (no referral); an injury's duration
  never reached the pain told with it.
- Sharp or joint pain (19 Dec; you decided: sharp always flags, joint like sharp, an unclear pain changes nothing and
  asks, a sharp pain gets its score asked, a severe score is red, otherwise the swaps and how to ease it). Migration
  0020 adds `symptom_reports.quality` (sharp, joint, dull). Scenario 4, "Sharp pain in my lower back when I bend",
  swaps the lower back at once and asks "How bad is the sharp pain in your lower back, from 0 to 10?" (asked again on
  later turns until answered). "About a 3" keeps the swap and shows the fixed pain-relief card; "it's a 9" escalates
  with a hold (S2_SEVERE_PAIN; S1_SEVERE_PAIN when S2 is down). "My knee hurts" leaves training as it is and asks the
  spec's "A dull ache in the muscle that eases as you warm up, or sharp or joint pain?". Prompt 1.14 (S2 quality,
  rule 8 no longer promises an end score), rules 1.14.0.
  Reviewed by an 8-agent workflow: 29 findings, all 29 confirmed (about 12 distinct defects), all fixed; 32
  mutations each fail a test. The defects included: a sharp report with no score erased the earlier score (lost the
  "worse" referral); "dull" with no score ended any pain, also a 7/10; the relief card showed for other or unscored
  pains; an unclear pain still changed the plan when tagged a new restriction; S2 never saw the coach's question; a
  "9" sent as a string, a retried turn, or S2 being down lost the red flag; the fallback said the swap ends below 4.
- Pain brought on by a movement (19 Dec; you decided: only at 4/10 or more, or sharp/joint). Migration 0021 adds
  `symptom_reports.provoking_movements` (the library's 12 patterns, CHECKed). Scenario 4 now swaps the hinge, not the
  lower back, also over two turns ("my lower back hurts when I bend", then "sharp"). "Knee 3/10 when I squat" swaps
  nothing. S2 names patterns; S3 maps everyday words († `health.MOVEMENT_WORDS`) and keeps none when any word is
  unreadable, so the region stays swapped. Prompt 1.15, rules 1.15.0.
  Reviewed by a 6-agent workflow: 14 findings, 10 confirmed, 3 refuted, 1 unsure (ambiguous words "rowing" and
  "bench": now left out of the word map); all confirmed fixed, 21 mutations each fail a test. The defects: one
  unreadable word narrowed the swap to the words understood; movements told with an unclear pain were lost; "better,
  3, only when I squat" dropped the squat; a second key could throw away a valid movement; "step-ups" and "horizontal
  push" were not read.
- Cleanup (19 Dec, after the project map). Stale text fixed in README (setup, counts, routes, layout to 0021, "not
  built"), CLAUDE.md, the progress note (now marked as a historical handoff), BUILD_STATE's map, and the comments or
  docstrings in `routes.py`, `main.py`, `stages.py`, `validate.py` and `decide.py`. README's setup no longer exports the
  owner URL (the server would have logged in as the superuser; RLS still held, since the pools `SET ROLE`), runs the
  migrations with the venv's Python and uses the container's psql (checked on a throwaway database). Removed: the
  never-read `Settings.confirm_ttl_hours` and `backend/.gitignore` (the root file covers `backend/logs`). The default
  `DATABASE_URL` now uses compose's port 5433, and `tests/test_repo_consistency.py` keeps every host-side Postgres URL
  on that port. `.env.example` ships `gemini-3.1-flash-lite` as both backup models (decided 19 Dec).
  Reviewed by a 6-agent workflow: 27 findings (many overlapping), 21 confirmed, 5 refuted, 1 unsure; all confirmed
  fixed, plus the unsure one (README names Python 3.12). 8 mutations each fail a test.
- The dev database is on migration 0026 with the 54 foods loaded (22 Dec).
- Date corrections (21 Dec). `POST /facts/{table}/{id}/correct` parses dates, timestamps (timezone required) and times;
  a value it cannot read, a wrong type or a missing required value is a 422 and the old fact stays current (0019's
  onset CHECK still gives a 400). Every case was a 500 before. A test compares the route's field lists with the
  schema; 5 undo-checks each fail a test. Checked live over HTTP with a throwaway user, `throwaway-date-check@test.local`,
  left in the dev database.

- One live chat turn on the migrated dev database (21 Dec, Gemini, throwaway user, 19 s): a weight and a sharp 5/10 knee
  pain when squatting were stored right (sharp, squat, onset 18 Dec); training MODIFY swapped the squat; the pain-relief
  card was attached; the stream finished and `/coach/history` returned both messages. The reply text was the template.
- Pain scores in replies (21 Dec, rules 1.16.0). S8 reads "5 out of 10" or "5/10" citing a symptom as the 5 on its scale;
  a wrong score, one for a pain the user never scored, or an uncited "N out of 10" is refused. 12 tests, 4 undo-checks.
  Proven live: a reply quoting "5 out of 10" passed S8 (from `/dev/chat`, 21 Dec).
- Dev chat page (21 Dec), `/dev/chat`: email and one-time code, then chat with the reply stream read by `fetch` with the
  bearer token. Checked in the browser: real sign-in, one live turn (17 s, all five steps), and with a faked stream a
  dropped connection, split events, HTML shown as text, and a resend with the same key. 12 tests, 3 undo-checks.
- Confirm cards on `/dev/chat` (21 Dec): Confirm and Not now, with plain words for used or expired, no longer applies and
  no connection. Live: "my knee pain is gone" offered the card, one click resolved the constraint. One new test (owner
  only, once); the button states were checked in the browser with faked responses.
- One card resolves every record of the same pain (21 Dec; you decided; 0022, rules 1.17.0): same type, region and side,
  listed when the card is offered; one already resolved is skipped, none left is a 409, older cards still work. 4 tests,
  8 undo-checks. Live on `/dev/chat`: two active knee records, one click, both resolved.
- The reply never says a waiting card's change was made (21 Dec; prompt 1.16 rule 22, S8 check 18, rules 1.18.0), for all
  seven card kinds; the template now points at the card. 57 tests, 9 undo-checks. Of 77 stored replies only the false one
  is flagged. Live on `/dev/chat`: the reply asked for Confirm and the record stayed active. The retry and template paths
  are covered by tests only.
- The same weight told twice in one day is one weigh-in (21 Dec; you decided same value, same day; rules 1.19.0). Before,
  a repeat could complete a trend (3 real weigh-ins read as 4). 20 tests, undo-checks. Live on `/dev/chat`: the weight
  told again stored no new row, and its receipt points at a stored one.
- The reply text may suggest a physiotherapist or doctor before the rules do (21 Dec; you decided); only the stored
  recommendation needs S6's referral decision. 6 tests.
- An active pain is never played down (21 Dec; prompt 1.17 rule 8, S8 check 19, rules 1.20.0). 52 tests, undo-checks; none
  of the 79 stored replies is flagged. Live, the prompt half worked ("I cannot tell if it is serious. Please have a
  physiotherapist or doctor look at your knee."); check 19 was on in a later live reply, which had nothing to reject.
- A pain told in chat is saved whatever S2 calls it, and a 9/10 is red whatever S2 calls it (21 Dec; you decided;
  prompt 1.18, rules 1.21.0). 49 tests, 8 undo-checks. Live: "My knee pain is 5 out of 10 today" was saved, the reply
  swapped movements and the relief card showed, with S8 check 19 on. S2 used an accepted word that time, so the
  correction step itself is covered by tests only.
- "Dull" is stored only when the message says it or it answers the coach's question (21 Dec; you decided; prompt 1.19,
  rules 1.22.0). 22 tests, 8 undo-checks. Live, a said "dull ache" was stored as dull; leaving out a borrowed one is
  covered by tests only.
- S2 is asked once more when it quotes an earlier message, and what is still lost is asked about without the old words
  (21 Dec; you decided; prompt 1.20, rules 1.23.0). 26 tests, 12 undo-checks. Live: the mistake was caught, the retry ran
  and failed (503), and the coach asked "Could you say it again?".
- A pain that names no body part gets the one the coach asked about or the one active pain; two or none are asked about (21
  Dec; you decided; rules 1.24.0). 45 tests, 10 undo-checks. Live: "It's worse now, 7 out of 10" after a 5/10 knee was saved as
  knee 7/10 and the reply sent the user to a physiotherapist or doctor. S2 may have given the knee itself that time.
- A pain that was lost or could not be placed keeps the active pains' advice and never raises the weights (21 Dec; you decided;
  rules 1.25.0). 13 tests, 10 undo-checks. Not seen live: on 21 Dec the retry worked, so nothing was lost. The weight
  increase cannot happen in chat yet either: chat passes no workout to the progress rules until the workout logger exists.
- The ask-again retry saved the new words live (21 Dec): "My knee pain is 5 out of 10 now" stored as 5, without "dull".
- A pain score is a number in the new message, else the coach asks; a 9 or 10 there is red whatever S2 gives (21 Dec; you decided;
  rules 1.26.0). 75 tests, 16 undo-checks. Live: "a dull ache, 6 out of 10" was stored as 6 and "It's a 4 now" as knee 4; S2 read
  both right itself, so the correction, the question and the 9 rule are covered by tests only.
- A 9 or 10 is red with an active pain or after a score question, also when S2 reports no pain or is down (21 Dec; you decided;
  rules 1.27.0). 35 tests, 13 undo-checks. Live: "Slept badly, energy 9 today" with an active knee pain did not stop training. The
  red side is covered by tests only.
- Energy, stress and sleep quality told out of 10 are stored from 1 to 5, and a bad score no longer loses the sleep hours beside it
  (21 Dec; you decided; rules 1.28.0). 48 tests, 12 undo-checks. Live: "energy 9 today" was stored as 5 and not asked again.
- A symptom's description no longer replaces the message when the app looks for a body part (a mistake from `f441480`).
- No internal label (`f_1`, `e_1`) reaches the user: bracketed ones are taken out, others make S8 reject the draft (21 Dec; you
  decided; prompt 1.21, rules 1.29.0). 42 tests, 10 undo-checks. Tests only: the live reply was the fixed one.
- After a pain's score drops, the coach says it "got worse at one point and hasn't gone away", not "is getting worse"; the advice to
  see a physiotherapist or doctor stays (21 Dec; you decided; prompt 1.22, rules 1.30.0). 21 tests, 9 undo-checks. Tests only.
- With Gemini down and a pain active, a 9 plainly given as energy, stress or sleep quality does not pause training; "low energy 9",
  "my knee hurts, energy 9" and a bare 9 still do (21 Dec; you decided; rules 1.31.0). 53 tests. Tests only.
- A waiting question ("How well did you sleep, from 1 to 5?") is added by the app, never left to the model (21 Dec; you decided; rules
  1.32.0). 27 tests, 10 undo-checks. Tests only.
- Active pain advice (swap, and a physiotherapist or doctor when due) comes with the first message of the user's day and every training or
  recovery message; other small talk gets "Got it." (21 Dec; you decided; rules 1.33.0). 15 tests, 13 undo-checks.
- A walk or other activity is saved whatever word is used, and missing minutes are asked for; the coach remembers the question of a fixed
  reply (21 Dec; you decided; rules 1.34.0; checked live). 85 tests, 14 undo-checks.
- `backend/scripts/compare_models.py` compares OpenRouter models at writing replies: six made-up conversations, the app's own rules and
  checks, a spending cap, replies under letters (21 Dec). 16 tests, 11 undo-checks. The Gemini option ran for real; the paid one has not.
- A reply may repeat a score of five the user gave, and no other (21 Dec; you decided; rules 1.35.0). 39 tests, 9 undo-checks; seen live 22:42.
- Replies in plain words, with their numbers and readiness checked by S8 (21 Dec; you decided; prompt 1.23, rules 1.36.0; seen live). 78 tests,
  11 undo-checks.

Covered by tests, not re-checked live: auth flow, safety holds, supportive nutrition mode, load steps, diet rules.
- Slice 3f, the coach note's server side (24 Dec; you approved the order and the three defaults). `coach_note` is `{state, note}`; a note has `type` (referral, swap, easy_cardio, session), `lines`, `next` (session only), `ref`, `as_of`, `based_on`.
  It replaces "the newest open recommendation as stored", which could show "training can proceed as planned" during a hold, codes, and old advice. The review's line for no targets no longer names a cause. Checked: 31 new tests, 29 deliberate breaks, all
  caught; live over the API with 14 old made-up users who had stored advice (10 get no note now) and a new one whose knee pain rose, eased and ended.
- Slice 3g, the coach note card (24 Dec; you approved the three defaults). The note's lines as sent, then a closed "Next time (5 exercises)" row. Each target is one line from the server (`coach_note.target`): total and per hand for two dumbbells, lb with kg,
  "slab 7", "on each side". The plank's wrong reason is fixed, and so are its siblings: a bodyweight, band or timed exercise was told "the weight goes up". Checked: 28 new backend and 16 new frontend tests; 40 deliberate breaks, all caught (one needed a new check);
  live in the browser at phone width: a session with kg, two dumbbells, lb, a slab and a plank, opened by keyboard, and no targets on a tired day. No chat message was sent.
- Slice 4c, pain on a set and swaps (24 Dec; you approved: scores from 1, swaps for pain only, a swap needs a signal, neutral style for the pain questions). Checked: 34 new frontend and 4 new backend tests; 49 deliberate breaks, all caught in the end (3 needed stronger tests, 1 was a needless argument, removed);
  live at phone width with a made-up user: a swap, 9/10 pain with the signal cut, the stop message on both pages, the hold after reconnecting, and an edit with still one hold. No chat message. Not done live: a refused swap, and 4 to 8 pain on a set. Found on the way: the stop message was above the screen, so it now takes the focus.
- The doctor step off for now, and finding foods (28 Dec; from your three screenshots). One switch, `config.doctor_step()`; no migration, prompt change or package. A whole meal typed at once ("2 roti boiled chicken and dal") gives each food to tap; "Show all foods" opens the list of 54; the meal's foods have a heading with their number; amounts take digits only, and a typed food has no dead buttons.
  18 new backend and 6 new frontend tests; 8 backend and 16 frontend breaks are all caught, after two test gaps were closed. Live in a throwaway Chrome as a made-up person who said yes to chest pain: no doctor message on Coach or Today, plan started, workout can be started, a breakfast of four foods logged and compared with the database. 320, 375 and 1280 px: nothing under 44 px, no sideways scrolling. Not checked: Safari, a real phone, a real model.
- Coach slice 2a, older messages (29 Dec; you approved: the last 20 come by themselves, the user's own messages are hidden too, always the whole message). No migration, package, prompt change or model call; rules 1.59.0. `GET /coach/history` now sends only what the page shows.
  55 new backend tests and 20 new frontend tests; 31 undo-checks, 28 caught at first, two tests added, one line is a second lock (the database already keeps other users out). A stricter test found a bug that is fixed: after a reload with an unanswered message the page stayed at the top of the old ones.
  Seen live in the built app at 320, 375 and 1280 px with two made-up users: paging, a pause below the old messages, supportive mode on and off, and history failing. Not checked: Safari, a real phone, a real model.
- Food and Coach wait until setup is done (29 Dec; you approved the plan, with the health button that keeps Coach reachable). `GET /me` and `GET /dashboard` send `setup_done`; no migration, model call or package.
  Food, the meal form and Saved meals show "Finish setting up first"; Today leaves the Food card out. Coach shows the same card with "Something wrong with your health? Tell the coach", which opens the chat.
  Coach opens by itself on any pause or hold, a card to confirm, a message without a reply, a link from setup, or no answer from the server. Checked: 32 new frontend tests, 20 deliberate breaks (two showed a needless line, removed, and a missing test, added), live in throwaway Chrome at 320, 375 and 1280 px
  with a new, a paused, a four-step and a finished made-up user. Not checked: Safari, a real phone.
- Whose target it is, on Today and Food (28 Dec; you approved the plan, "your own target" as the words, and chat left for later). One backend field, `set_by`; no migration, model call or package.
  5 new backend and 6 new frontend tests; 13 deliberate frontend breaks and 3 backend ones are all caught. Live in a throwaway Chrome on the built app with five made-up people, the database compared each time: the coach's figures, their own, their own changed back, calories only after a medicine, and nothing logged. At 320, 375 and 1280 px nothing under 44 px and no sideways scrolling. Not checked: Safari, a real phone.
- Onboarding slice 6b, your own targets (28 Dec; you approved the plan and its three choices: the Coach tag on Today and Food in its own slice, the range only when a figure is refused, carbs shown after saving). Frontend only, no package. The canvas draws only the Adjust button: the form is the app's own boxes and buttons.
  30 new tests (`adjust.test.tsx`), 51 deliberate breaks: 50 caught, after two test gaps were closed; the last is a message that could only flash while leaving for the sign-in page. Live in a throwaway Chrome on the built app with two made-up people, the database compared each time: calories, protein and fat refused with their ranges and nothing stored, a lost answer sent again with nothing new stored, the coach's figures put back,
  own figures started, calories only after a medicine, and a new weight meanwhile (not saved, asked again). At 320, 375 and 1280 px nothing under 44 px and no sideways scrolling. No model call. Not checked: Safari, a real phone.
- Onboarding stage 6a, your starting point (28 Dec; you approved the plan and its three choices: the steps question asked as optional, exact figures with "≈", stay on the page after Start with a link to Today). Frontend only, no package. From the canvas's "Your starting point", without its step target and its "3 weeks" line; days open to show their exercises.
  55 new tests (`startingPoint.test.tsx`). 114 deliberate breaks: 104 caught at first; six test gaps closed (one was supportive mode beginning while the questions are open) and four pieces of code that did nothing removed. Live in a throwaway Chrome on the built app with eight made-up people: the whole way with a lost answer on Start (started once), a health yes, a pregnancy and a medicine after a doctor's OK, no safe exercises, a pause,
  supportive mode (no figure at any point, the plan started alone), and a pain told between seeing and starting (nothing started, squats and lunges left out of the new week). The same answers again wrote nothing. At 320, 375 and 1280 px nothing under 44 px and no sideways scrolling. No model call. The cleared, supportive and no-safe states were set in the database, not through chat. Not checked: Safari, a real phone.
- Onboarding stage 5, your health (28 Dec; you approved the plan and its three choices: our own plain wording instead of the PAR-Q+ text, movements asked as optional, no photo or analytics consent until those features exist). Frontend only, no package. Not on the canvas: the page's own tiles, boxes and buttons.
  38 new tests (`setupHealth.test.tsx`), 67 deliberate breaks: 66 caught, after two test gaps were closed ("No" after adding an injury; step 5 hidden while food is changed); the last removes a guard and still ends in "Try again". Live in a throwaway Chrome on the built app with four made-up people: all no (by keyboard, with a lost answer: finished, nothing new stored), a yes, a pregnancy, a knee and a lower back.
  The database was compared each time; the server's plan state is `clearance_pending` for the yes and the pregnancy, and Today says "Waiting for a doctor's OK". A date in 2031 refused with nothing stored. At 320, 375 and 1280 px nothing under 44 px, no sideways scrolling, no request to another site, no model call.
  Found live and fixed: coach links inside a sentence were 16 to 39 px high (the food form's too); "You get a training plan after that" is not true in pregnancy, so it is gone. Not checked: Safari, a real phone.
- Supplements on step 4 (28 Dec; you approved the plan and its two choices: the label name is optional, supplements told in chat are shown by name only and never in supportive mode). Frontend only, no package. The canvas has no supplement screen: the food form's own boxes, lists and buttons.
  50 new tests (`setupSupplements.test.tsx`), 65 deliberate breaks: 64 caught, after two test gaps were closed (the open form in supportive mode, the focus after Remove); the last removes a guard and still ends in "Try again". Live in a throwaway Chrome on the built app with made-up people: three supplements checked in the database (1.5 scoops, 60,000 IU, 0.0025 mg); an answer lost after saving, sent again with no new row;
  "fat burner" refused with nothing stored; a dose changed, one removed, the untouched ones kept; one told in chat given a dose, the other kept; added and saved by keyboard; none told in chat listed in supportive mode. At 320, 375 and 1280 px nothing under 44 px, no sideways scrolling, no request to another site, no model call.
  Found live and fixed: changing a dose turned "Vitamin D3" into "vitamin d3"; the "You started a supplement" message stayed after it was finished. Not checked: Safari, a real phone.
- Onboarding stage 4, your food (28 Dec; you approved the plan and its three choices: supplements as their own slice, a sixth diet "Fish, no meat" that the canvas doesn't have, allergy tiles plus a box). Frontend only, no package. Fasting and cuisine left out: they wait for the consolidated migration.
  40 new tests (`setupFood.test.tsx`), 59 deliberate breaks, all caught in the end (the first run showed two test gaps, two checks that repeated each other, and one guard only the type checker needs). Live in a throwaway Chrome on the built app with made-up people: everything answered and checked in the database; an answer lost after saving, sent again with no new row; "chest pain" refused and taken out;
  allergies taken off; a supplement kept; an allergy and a diet told in chat kept after answering otherwise; the form by keyboard (Save was focused by the script). At 320, 375 and 1280 px nothing under 44 px, no sideways scrolling, no request to another site, no model call. Found live and fixed: "Mon" ran out of its tile. Differs from the canvas: the page's own tiles, wording "The coach suggests only vegetarian food on these days". Not checked: Safari, a real phone.
- Height in feet and inches on step 2 (28 Dec; you approved the plan and its three choices: cm shows first, whole inches only, no exact match leaves the boxes empty). Frontend only, no package; still saved in cm.
  16 new tests (`setupHeight.test.tsx`, one goes through every whole inch), 29 deliberate breaks, all caught. Live in a throwaway Chrome on the built app with made-up people, at 320, 375 and 1280 px: 5 ft 4 in saved as 162.6 and opened again as typed, the same answers sent again with no new row, 163 cm unchanged after switching both ways, four refused heights, and the boxes by keyboard.
  Nothing under 44 px, no sideways scrolling, no request to another site, no model call. Seen, not changed: with a tile question still open, the browser's own prompt comes before our words (step 2 only, since stage 2). Not checked: Safari, a real phone.
- Onboarding stage 3, your training (28 Dec; you approved the plan and its three choices: the experience wording, minutes typed, feet and inches as its own slice). Frontend only, no package; the backend route was there since 19 Dec. For the trainer (†): what Beginner, Intermediate and Advanced mean, because it decides the sets a week.
  28 new tests (`setupTraining.test.tsx`), 42 deliberate breaks, all caught (the first run showed two test gaps and one needless line, all fixed). Live in a throwaway Chrome on the built app with made-up people: home with equipment, both, gym (the home list is gone from the database), home with nothing; an answer lost after saving, sent again with no new row;
  step 1 changed while step 3 was half filled in; a kettlebell stored before, named and taken off; step 3 by keyboard alone. At 320, 375 and 1280 px nothing under 44 px and no sideways scrolling; no request to another site, no model call. Not checked: Safari, a real phone.
- The bottom tab bar (27 Dec; you approved the plan and its three choices: Sign out on Today only, Train inside the bar as on the canvas, a full-width bar with its tabs in the page's column). Frontend only, no package; `lib/` and `public/sw.js` untouched. Four tabs, no dead ones: Progress gets its place when it is built, and Train is then the middle one.
  12 new tests (`tabBar.test.tsx`), 24 deliberate breaks, all caught. Live in a throwaway Chrome on the built app with made-up people and scripted coach answers, at 320, 375 and 1280 px: Coach with five lines typed, a reply and a card; Food with four long meals and Today to their ends; Today during a hold with Call 112 in view; the whole of Today by keyboard;
  Train and back; an offline reload of Today with the bar in full style. Nothing under the bar at the end of a page, no sideways scrolling, nothing under 44 px, no request to another site, no request to a real model. Not checked: Safari, a real phone with its keyboard open.
  Seen, not changed: without signal the Food and Coach tabs give the browser's own error page (these pages are not kept; the old switch used the same links). On Coach a new card to confirm can arrive partly behind the box to write in, because only the reply is brought into view: it scrolls up as normal.
- Step 6b-1, the barbell plate loader (27 Dec; you approved the plan and its three choices: nothing counts until a plate or "Just the bar" is tapped, the plates stay on after a set is saved, an edit opens as a number). Frontend only, no package; queue, sets, cardio, copy and service worker files, `StopBox` and `Messages` untouched.
  54 new tests (`plates.test.ts`, `plateLoader.test.tsx`, one in `look.test.tsx`), 49 deliberate breaks, all caught (two of the first run showed code that did nothing, now removed). Live in a throwaway Chrome on the built app with made-up people, at 320, 375 and 1280 px: loading, taking off, a 15 kg bar kept after a reload
  without signal and not shown to a second person, over, under and same as the coach, a plate added with the keyboard alone, 47.3 kg typed and edited, a set logged with the servers out of reach and stored once, and no coach line during a hold. Nothing under 44 px, no sideways scrolling, no request to another site, no model call. An edit of a set in lb is checked by tests only.
  Fixed after seeing it: the bar button jumped between rows, and the next plate covered half of a plate's number (also so on the canvas; ours draws the numbers on top). Differs from the canvas: starts empty, not at 45 kg; sits in the exercise card; six plates in two rows on phones. Not checked: Safari, a real phone.
- Step 6a, the training screens with plain inputs (27 Dec; you approved the plan and its three choices: Cardio opens on the last 7 days, exercise names are 22 px, the workout's footer sticks except while a form or question is open). Frontend only, no package; the queue, sets, cardio, copy and service worker files, `StopBox` and `Messages` untouched.
  36 new tests (`trainingLook.test.tsx`), 46 deliberate breaks, all caught (three after closing test gaps). Live in a throwaway Chrome on the built app with made-up people, at 320, 375 and 1280 px: sets in lb, slabs, per hand, bodyweight and seconds; a set and a bike ride saved with the web server stopped and the API out of reach, both pages reloaded in their full look, all sent after; a refused set corrected; a real swap, and an exercise with nothing safe to swap to;
  9/10 pain without signal (Sindoor at once, after a reload, and one hold on the server); a walk logged while paused; cardio with details, pain and a note, and an edit; finish with effort 7 and the summary; stop without finishing. Nothing under 44 px, no sideways scrolling, no words cut off, no chat message sent. Found live and fixed: the footer took two rows at 375 px, and "Moderate" touched its border at 320 px.
  At 320 px the footer still takes two rows. Left out from the canvas, not built: the rest countdown, "Next, exercise 2 of 5", the set table with a "Done" tick, "Swap exercise" without pain, band labels, separate left and right reps, a stopwatch, the tab bar. Not checked: Safari, a real phone with its keyboard open, and the refused server answer was made up in the browser.
- Step 5, the Coach screen (27 Dec; you approved the plan and its choices: the box to write in stays in view, "Saved: …" per row, a safety reply stays on Sindoor until the page is left, a "!" mark for mistakes, `DoctorLink` left alone). Frontend only, no package; `lib/chat.ts` and `SafetyBanner` untouched.
  17 new tests (`coachLook.test.tsx`), 35 deliberate breaks, all caught. Live in a throwaway Chrome on the built app against a temporary second server with scripted answers, with made-up people: a reload in the middle of a reply and "Send again" (the sleep stored once), a failed send, chest pain and Call 112, Not now, a lost Confirm, a card already used, Confirm (hold lifted), supportive mode.
  At 320, 375 and 1280 px, also with five lines typed: the last reply, the card and "Send again" stay above the box, nothing under 44 px, no sideways scrolling, no request to another site, no request to a real model. Found live and fixed: the page went blank on the first reply, because the newest Chrome gives a promise from `scrollIntoView()` and the effect handed it to React.
  Seen live, not changed: when a safety reply opens a new hold on a short conversation, the safety card appears above it with Call 112 in view and pushes the reply itself below the screen. Left out from the canvas, not built: Edit and Undo, the changed session with "Undo change", "Why this answer", the three shortcuts, the tab bar. Not checked live: the three-line box of older browsers, a health-screen clearance card, Safari, a real phone with its keyboard open.
- Step 4, the meal form and Saved meals (27 Dec; you approved the plan and its three choices: the amount stays typeable; steps of 25 g or ml, half a katori, bowl, cup, glass or plate, else 1; no switch and no Sign out on these pages). Frontend only, no package, no model call.
  31 new tests (`mealLook.test.tsx`), 35 deliberate breaks, all caught (two after closing test gaps). Live in a throwaway Chrome on the built app with made-up people: a lunch with a table food, a guess left alone, a changed amount and a typed food; kept as a saved meal; a save whose answer never arrived, sent again (one lunch stored); an edit; a saved meal logged; supportive mode; yesterday's form (opened, not saved).
  In the database an untouched guess is still `estimate` and a changed amount `user_fact`. 375, 320 and 1280 px: nothing under 44 px, no sideways scrolling, no request to another site, 0 chat messages, 0 model attempts. Sleep and weight, setup, cardio and Coach opened and fit as before; the cardio and goal forms themselves were not opened.
  Not on the canvas but kept: the unit, Remove, the note, "Go back and check". Left out: "Copy last lunch" in the form (a copy saves at once), oil or ghee, a figure for one meal. Not checked live: Safari, a real phone with its keyboard open.
- Step 3, the Food screen (27 Dec; you approved the plan and its three choices: the bar's scale widens for a very high day, no bar without a target, the same bar on Today). Frontend only, no package, no model call.
  25 new tests (`foodLook.test.tsx`), about 34 deliberate breaks, all caught (one after closing a test gap). Live in a throwaway Chrome on the built app at 375 px with made-up people: part not counted, all counted, above the target, nothing countable, a medical limit, paused (a 1,550 kcal target, then a pregnancy), no target, supportive mode, yesterday; the first and supportive mode also at 1280 and 320 px.
  Without signal no old figure stays; nothing under 44 px, no request to another site, 0 chat messages and 0 model attempts. The meal "told in chat" was put in the database by hand. Kept though the canvas doesn't draw them: Delete, "Your note", Sign out, Previous and Next. Not checked live: a failed delete, a finished copy, an unknown state (tests only), Safari, a real phone.
  For the dietitian (†): the supportive mode sentences "Regular meals and snacks matter most. I'm not showing any numbers for food right now." come from the canvas and nobody qualified has read them.
- Step 2, the Today screen (27 Dec; you approved the plan and its three choices, and changed two things of step 1: a navy focus ring on light pages, a `#0B1728` disabled button on dark). Frontend only, no package, no model call.
  19 new tests (`todayLook.test.tsx`), 30 deliberate breaks, all caught (one after closing a test gap). Live in a throwaway Chrome on the built app with four made-up people, at 375 px and 1280 px: ready day, rest day, open session (375 px only), supportive mode (no food or weight figure), a hold; then without signal (no old figures, the saved workout one tap away);
  nothing under 44 px, no request to another site, 0 chat messages and 0 model attempts. The larger 112 button also reaches Coach and the workout stop box. Not checked live: a finished workout, a day waiting for a doctor, a coach note, a filled readiness row or weight trend, Safari, a real phone.
- Step 1, the shared look (27 Dec; you approved the plan and its three choices: form mistakes in bold text, the focus ring exactly as in the spec, disabled buttons on dark pages in `#22354F`). No package: two font files and their licence from `@fontsource-variable/anek-latin` 6.0.1 (OFL) in `frontend/app/fonts/`.
  17 new tests (`look.test.tsx`), 32 deliberate breaks, all caught (two after closing test gaps). Live in a throwaway Chrome on the built app with made-up people, device set to dark and to light: Sign in, Today, Food, Workout and Cardio at 375 px, all but Sign in also at 1280 px; supportive mode; a hold; a workout with a set form, a 9/10 chest pain and the stop box;
  nothing under 44 px, no sideways scrolling, no request to another site; the four offline pages reloaded with the server off, in the right theme and font. Not checked: Safari, a real phone, Coach, setup, sleep and weight, meal form and saved meals by eye.
- Onboarding stage 2, the body, in the browser (27 Dec; you approved: the wording, height in cm only for now, the weight hidden in supportive mode). No package, no migration.
  34 new tests in `setup.test.tsx`, one extended backend test; 47 deliberate breaks, all caught (two after closing test gaps). Live on your dev server in a throwaway Chrome: a wrong height refused, the goal opened midway without losing what was typed, save, reload, the same answers again (no new rows),
  a changed weight (one current, the old one kept and linked), the waist taken off, no kg on the page in supportive mode (set by hand in the dev database), no chat messages. Not done live: a lost answer, a removed weight, Safari.
- Onboarding stage 1, the goal, in the browser (27 Dec; you approved: the labels, neutral styling, supportive mode's goal wording left as it is and put on the † list; the server alone checks the date). Frontend only, no package.
  `/setup`: main goal, up to 3 others, success choices, an optional date; resume, change, all five stages finished. 32 tests in `setup.test.tsx`; 44 deliberate breaks, all caught (two after adding tests). Live on the built app in a throwaway Chrome with three made-up accounts: save, reload, today's date refused by the server, the same answers again (no new rows),
  another main goal (only the new one current, the old ones kept as history and linked to it), no chat messages. Not done live: a lost answer, finished onboarding, an unknown goal, Safari.
- Sign-up slice 1 (25 Dec; you approved: consent wording for testing only, India time by default, "Setting up your plan isn't in the app yet" on Today). Frontend only, no package.
  26 new tests in `signup.test.tsx`; 33 deliberate breaks, all caught in the end but one that changes nothing (browsers trim an email field themselves). Live on the built app in a throwaway Chrome, with one invite made for it: an unknown email, a wrong invite, an under-18 date, then the account with the same emailed code, signing out and in.
  Account, consent and used invite stored once; no chat message. Not done live: an expired code, a lost answer, a device outside India, Safari.
- Coach slice 1, chat that can lift a pause (25 Dec; you approved: Coach as a third tab, an unanswered message kept on the device, older messages left for slice 2). Frontend only, no package.
  62 new tests; 75 deliberate breaks: eight survived at first, seven got a better test and one line that did nothing was removed. Live on the built app in a throwaway Chrome, against a temporary second server with scripted answers: a chest-pain note paused training, Today linked to Coach, the page was reloaded in the middle of the reply,
  "Send again" gave the one reply, the card came back after another reload, Confirm lifted the hold and the workout took sets again; with the connection cut, a sleep fact was stored once; a chest-pain message paused training again; signing out left nothing. No model request.
  Found live and fixed: the note's unread "training is paused" message stayed after the pause was lifted. Not done live: a health-screen clearance card, a lost Confirm, two tabs, Safari.
- Slice 4e-2, pages that reload with no signal (25 Dec; you approved: 3 seconds before a kept page, 4 before the saved workout, a new version from the next page load). Our own service worker, no package, frontend only.
  654 frontend tests; 57 deliberate breaks, all caught in the end but one that changes nothing the user can see (a guard for a page already closed). Checked live on the built app in Google Chrome with a throwaway profile (the built-in browser blocks service workers): both servers off, Workout opened in 0.1 s, was started, a set logged,
  reloaded, on to Cardio and back; Today linked to the workout and showed no figures; with signal the set was stored once; servers that hang: the saved workout after 7 seconds (3 for the page, 4 for the data); a new version took over whole; the off switch removed it in under 3 seconds. No chat message.
  **Not checked in Safari**: no iPhone Simulator on this Mac (needs Xcode).
- Slice 4e-1, today's workout kept on the device (25 Dec; you approved: our own small service worker later, saving also when Today opens, notes kept in the copy, Food and Sleep not included). Frontend only, no new package.
  607 frontend tests; 44 deliberate breaks, all caught in the end (8 needed new tests). Checked live on the built app at phone width with one made-up user: only Today opened, then both servers off: the workout opened with its targets, was started and got a set; once the signal was back both were sent once;
  a chest-pain note on the cardio page, then no signal: the workout page showed the pause and no targets, and Today showed the warning. Signing out removed the copy. No chat message and no model call. Not done live: the next day, a full device, two tabs.
- Slice 4d-2, cardio outside a workout (25 Dec; you approved: a 7-day list with chat's entries, earlier days up to 7 back, "Log cardio" on `/workout` only, allowed while a workout is open, the weekly load held). Frontend only, no new package.
  557 frontend tests; 35 deliberate breaks, all caught but one that changes nothing the user can see (the page noting who is signed in, which the queue asks for itself). Checked live at phone width with two made-up users: a walk on a rest day logged, edited and deleted with no notice;
  9/10 knee pain with no signal stopped at once, still after a reload, one hold after sending and after an edit; a walk on the paused day with the server's notice; a support note and a warning-sign note kept over a reload;
  a swim logged while a workout was open stayed out of it. No chat message and no model call. Not done live: an entry told in chat, a refused entry.
- Slice 4d, cardio, notes and effort in the workout (24 Dec; you approved: cardio outside a workout is its own slice, details per activity, the start offered as now minus the minutes, cardio already done allowed while paused,
  the support message once per workout). Cardio, the note and the 1 to 10 effort go through the same queue on the device. The server's answer to a note is kept and shown on every signed-in page until OK.
  One backend fix (rules 1.57.0): cardio edited with the same red pain adds no second hold. 3408 backend and 519 frontend tests; 45 deliberate frontend breaks and 2 backend ones are all caught.
  Checked live at phone width with two made-up users: 5/10 wrist pain on a bike ride offered a swap, and it was made; a support note and a warning-sign note both survived a reload; 9/10 knee pain logged with no signal stopped the workout at once,
  still after a reload, and was one hold after sending and after an edit; a cardio-only workout finished with effort 9 and no hold; no chat messages.
- Slice 4b, logging a workout (24 Dec; you approved: dumbbells typed per hand, starting without signal from an open page, targets kept the same day, no new sets while blocked). Checked: 93 new frontend tests; 65 deliberate breaks, all caught in the end (2 needed stronger tests);
  live at phone width with made-up users: a dumbbell, a slab, an lb and a bodyweight set, the signal cut in the middle, an edit offline, a reload, all sent once and in order, a delete, finish and summary, and a held workout. Not done live: a carry or plank, a refused start, two tabs. No chat message was sent.
  Found on the way: an edit would have dropped the set's pain report, so it is now sent again.
- Slice 4a, today's workout to read (24 Dec; you approved: reps left shown, the reason shown, no Start button yet). A finished day, a rest day, no plan and a blocked day show no target. Two wordings fixed on the way: a tired day no longer asks for one more rep, nor does a user
  who reached the top in every set but must do it twice. Checked: 20 new backend and 29 new frontend tests; 43 deliberate breaks, all caught (one needed a better test); live: ready, open with 2 sets, a 9/10 pain on a set (targets gone at once), done. No chat message was sent.
- Slice 3e, "How you feel" (24 Dec; you approved the three defaults). Energy and stress from 1 to 5 and "Was your sleep broken?", between Sleep and Weight on `/log`; what chat stored shows as selected. `GET /log/day` returns `feeling`.
  Each answer has its own Remove, which keeps the rest of its entry. The readiness card follows on its next load. Checked: 18 new backend and 11 new frontend tests; 39 deliberate breaks, 37 caught (one after a new test), the other two change
  nothing. Live with a made-up user: saved stress and broken sleep, saw three reasons on Today, removed energy from an entry that also held the night, and the night stayed.
- Slice 3d, the readiness card (24 Dec; you approved the three defaults). First card on Today after a safety hold: nothing told, an easier day with its reasons, no such reason, or facts alone. `GET /dashboard` works it out from today's
  facts (`readiness`: `state`, `told`, `estimate`, `lighter_session`); `recovery.of_day()` replaces the two copies in chat and the logger. Added while building: no all-clear after poor or broken sleep or high stress, or with an incomplete profile.
  Checked: 14 new backend and 20 new frontend tests, 37 deliberate breaks, all caught in the end (two needed a new test). Live in the browser with a made-up user: nothing told, 5 h, 8 h, a knee pain, a hold; lighter targets over the API only.
- Frontend slice 3c, the sleep and weight forms (24 Dec; you approved the day endpoint and the three defaults). `/log`, linked from Today: the day's entries (chat's too) with Edit and Remove, a sleep form until a night is
  logged, and a weight form; today and the 6 days before. The Progress card shows the latest weight. `GET /log/day` is read-only.
  Checked: 57 new frontend tests and 3 new backend tests, 64 deliberate breaks (62 caught; the other two change nothing). Live in the browser with a made-up user: save, already logged, replace, remove a night told with energy and stress,
  Progress, supportive mode. That run found two forms sharing one React key; fixed, and the page's tests now fail on any React warning.
- Backend slice 3b, sleep and weight without chat (23 Dec; you approved the three defaults; `api/body_routes.py`, rules 1.55.0). `PUT /log/weight/{id}` (25 to 350 kg, kind always asked) and
  `PUT /log/sleep/{id}` (0 to 16 h), today and the 6 days before. One a day of each kind, chat's included; a second is refused and names the first. The dashboard sends `latest` weight (none in supportive mode).
  **Two bugs fixed, both shown by a failing test first:** a later "energy 4" hid a short night, so the day counted as green; and soreness told before 5:30 am in India counted for the day before.
  Checked: 34 new tests (3290 in all), lint, 29 deliberate breaks (28 caught; the other removes one of two supportive-mode checks for the latest weight, which changes nothing). Live over the API: save, resend, second weight refused, replace, latest weight, sleep, limits, supportive mode.
- Frontend slice 3a, the Progress card (23 Dec; `components/ProgressCard.tsx`, last on Today; no backend change). The weight trend to one decimal ("Falling about 0.6% a week", "About level"), or
  what a trend still needs, and the latest waist. Supportive mode: the waist only. A state it doesn't know: "Update needed". Checked: 26 new tests, type check, build, 3256 backend tests,
  17 deliberate breaks all caught. Live with made-up users: no readings, too few, and a falling trend with a waist at phone width; the trend at desktop width; supportive mode. Tests only: rising, level,
  post-workout, and answers it can't read.
- Frontend slice 2b-2b, Saved meals (23 Dec; you approved both defaults: a new meal saved while logging is linked to it, and today only; no backend change). Last used first; `≈ … assumed`,
  `not counted` (left out in supportive mode), no calorie or macro figures from the app. A name the user typed with a figure ("500 kcal shake") is shown as typed outside supportive mode.
  Allergy notes come after logging, because the saved-meals endpoint sends none. Checked: 181 frontend tests (32 new), type check, build, 3256 backend tests, 38 deliberate breaks all
  caught. Live at phone and desktop width: save with a lost answer (stored once), log, order, edit, remove, a rename that turned supportive mode on, a hidden name, and a red-flag name that
  added its hold on logging. Tests only, not seen live: the red message on saving in the browser, the product pointer, and the refusals.
- Frontend slice 2b-2a, Copy last meal (23 Dec; you approved: Food page only, today only, neutral styling, no backend change). Nothing is preselected and the panel says
  it saves right away. The message names the day it came from, keeps `≈`, lists meals told only in chat, and links to Edit with the day in the address. Checked: 149 frontend
  tests (25 new), type check, build, 3378 backend tests, 29 deliberate breaks all caught (one needed a new test). Live at phone and desktop width with a made-up user: a
  slot with nothing to copy, dinner copied and edited, no copying on yesterday, supportive mode with no figures, and a lost answer resent with one lunch stored.
  Tests only, not seen live: a hold, midnight, a chat-only slot, too many foods, and a copy that itself turns supportive mode on.
- Frontend slice 2b-1, earlier days (23 Dec; you approved both defaults: 7 days in all, and an empty time on earlier days; no backend change). The day is in the address
  (`/food?day=2026-12-22`). An earlier day shows its estimate and nothing about what is left. Days and times follow the profile's timezone. Switching clears the last
  day at once, and a slow answer never replaces a newer one. 25 undo-checks caught; one more only removed a line that has no effect on switching. The tests also pass
  with the computer set to New York. Checked live: dinner logged on yesterday, edited, supportive mode, the oldest day, Back, delete. No chat message.
  Tests only: just after midnight, another timezone, a slow answer.
- Frontend slice 2, the Meal Logger (23 Dec; you decided the scope; no backend change). Log, edit and delete today's meals from the 54 foods (English or Hinglish) or a typed
  name. An untouched prefill is sent as `assumed` and shown with `≈`; a changed one is the user's. No answer locks the form and "Try again" sends the same
  request; an edit is a new id with `replaces_id`, the note and `saved_meal_id`. Diet notes are quiet; a hold or support message stays until dismissed. Supportive
  mode shows no figure, also in the edit form: names come from `/day`, the real name and the note are sent back unseen. All 31 undo-checks caught (2 after
  stronger tests). Checked live: search, a guess and a typed food, a partial total, an edit to 3 eggs, supportive mode, a double tap on Delete, delete. No chat message.
  Not checked live: a hold from a meal note, a retry after no answer, and a meal told in chat (tests only).
- Frontend slice 1 (23 Dec; you decided the three defaults: `localStorage`, neutral styling until the brand is approved, existing accounts only). Next.js 16.5.3,
  React 19.3.1, TypeScript 7.1.2, Vitest 5.1.2, exact versions. The browser calls the API directly. An unknown state shows "Update needed", an answer with no
  safety card is refused, a failed reload takes the old figures away, supportive mode never looks at figures. 23 of 23 undo-checks caught. Next.js's
  own `AGENTS.md` is switched off in `next.config.ts`. Checked live at
  phone and desktop width: wrong code, sign-in, ready day, a hold with two reasons, supportive mode, sign-out. No chat message, no model called.
- Client-Unlock (23 Dec; you decided; no migration, rules 1.53.0). **CORS:** `IRONPATH_CORS_ORIGINS` (comma-separated); empty is `http://localhost:3000` in
  development and none elsewhere (`http://127.0.0.1:3000` is another origin); no credentials; `X-User-Id` only with dev sign-in; startup refuses `*`,
  paths and, in production, http or local origins. **Dashboard:** `today` (state, blocked, notes, planned, open_session) and `food` (state, meals_logged, estimated,
  uncounted_count, target_state, remaining, notes) come from the same code as `/workouts/today` and `/nutrition/day`; order safety, readiness, today,
  coach_note, food, progress. In supportive mode food is only `state` and `meals_logged`. **Rounding:** a goal with no planned deficit or surplus rounds
  up to 50 kcal: 777 of 1,620 made-up profiles paused on a later pregnancy before, none now. Targets already started keep their figure.
  **`IRONPATH_ENV`:** `config.environment_name()` is the one reader. All 26 undo-checks caught; checked live with a made-up user, no model called.
- Meal logger slice 3 (23 Dec; no migration, rules 1.52.0): `GET /nutrition/saved-meals` (last used first), `PUT`/`DELETE /saved-meals/{id}` with phone ids, keys
  and `replaces_id`; a meal logged from one carries `saved_meal_id` (the user's own only; one removed since still counts). Names are checked as a logged
  meal's; flagged ones are ciphertext inside `items` (`saved_meals` has no encrypted column). An eating cue enters supportive mode on saving, with its event.
  `POST /nutrition/food-logs/copy` {id, idempotency_key, eaten_at, meal_slot} copies all of the slot's meals on the last earlier day as one meal and gives
  `copied_from_date` and `not_copied` (chat meals that day). Assumed stays assumed, notes are not copied, diet notes are for the new day, typed names are
  read for danger again. No earlier meal: 404 `nothing_to_copy`; only a chat meal: 409 `only_told_in_chat` with its day and text, never an older day
  instead. `/facts` refuses saved meals. 32 tests; all 44 undo-checks caught; checked live with made-up users, no model called.
- Meal logger slice 2 (23 Dec; you decided the picks 22 Dec; no migration, rules 1.51.0): `GET /nutrition/day?date=` (no date: the user's own today) gives
  `meals` (FACT), `estimated` (EST: calories, protein, carbs, fat, each with value, low, high), `uncounted`, `target_state`, `remaining` (REC) and
  `notes`. Worked out on each read, so an edit shows at once and nothing is stored. Typed foods and chat meals are in `uncounted` and make the total
  partial: then only "Up to about X left" is given; with nothing countable there is no total and nothing "left", never 0. `remaining` comes from
  `plan_facts.started_target()`: all, calories only (medical), or none (`paused`, `not_started`, `not_today`: any other date). Over the target is "About 150 kcal
  above today's target". In supportive mode the fields for figures are not there, and a figure in the user's own words ("500 kcal shake") is left
  out. 50 tests; all 37 undo-checks caught (one after a test was fixed); checked live with made-up users, no model called.
- Meal logger slice 1 (22 Dec; you decided; 0031, rules 1.50.0): `GET /nutrition/foods?q=` finds the 54 foods by English or Hinglish name;
  `PUT /nutrition/food-logs/{id}` stores a meal and its foods together under the phone's id and key (same content answers the same, other content
  409, an edit is a new id with `replaces_id`, also over a chat meal). An untouched amount is an estimate ("assumed"), an amount the user set a fact.
  Allergy, diet and weekday notes never block; supportive mode shows allergy notes only. Notes, and typed names the checks flag, are encrypted;
  red flags add a `MEAL,…` hold, strong eating cues enter supportive mode ("laxative tea" does, "Dulcolax" only points to chat). `/facts` answers
  409 for a phone meal and its foods, and the database voids a meal's foods with it. Chat's packet and `/memory/items` get names and told amounts,
  never a private name, a note or a guess. Seen live 22 Dec with no model call. 97 tests, 40 undo-checks.
- Workout logger slice 4, cardio (22 Dec; you decided; 0030, rules 1.49.0): `PUT /workouts/cardio/{id}` stores an entry in `cardio_sessions`, the
  table chat writes, under the phone's id and key (same content answers the same, other content 409); modality, minutes († 1 to 600; the database
  takes chat's 1440), the spec's easy/moderate/hard, optional distance, incline and speed, never steps or calories. An edit is a new id with
  `replaces_id`, DELETE voids; inside a workout the session must have arrived (`session_unknown`) and be open (`session_closed`, then
  `/facts/cardio_sessions/{id}/correct`); a standalone entry stays editable. Stored during a hold, a pending clearance or pregnancy, with a `notice`.
  Pain is a report (`source_cardio_id`, no movement, so the region swaps); † 9/10, chest or head adds a `CARDIO_` hold. Notes encrypted and read
  like a session's. A session with cardio and no sets finishes; its review lists the cardio and rests on it (`workout_review()` takes cardio ids).
  `GET /workouts/{id}` resumes with the cardio; `GET /workouts/cardio` gives entries and `cardio.weekly_load` (minutes by intensity, chat and logger).
  Chat's S3 keeps only `cardio.CHAT_FIELDS`. `backend/tests/test_workout_cardio.py`: 33 tests (+1 in `test_cardio_words.py`), 48 undo-checks;
  on the dev server: a walk, a 9/10 knee run (hold), a cycle after it (notice), a cardio-only finish and a refused edit after it, no model call.
- Workout logger slice 3 (22 Dec; you decided; 0029, rules 1.48.0, prompt 1.26): `next` on each planned exercise of `GET /workouts/today` and of an
  open session (`app/api/workout_targets.py`, `training.logged_target` and `held_target`): worked out on each request from completed sessions only
  (open and abandoned never count), each judged against the target it was given; no history gives no weight; a slab moves one slab, never kg, and a
  change between slabs and kg starts over; lb steps shown in lb; bodyweight and band raise the rep ceiling, timed holds and carries add seconds
  (a carry keeps its weight). Readiness not green holds the weight with 3 reps left (yellow: 40% fewer sets); † a PAR-Q+ yes or a medical
  constraint takes the smallest step, no first-set jump, 3 reps left; pain that rules out the exercise gives `swap` and no target; a block gives
  none. `finish` stores a `session_review` (sets, volume with slab sets apart, reps left, pain, swaps, next targets) through `workout_review()`, the
  only way in; the finish answer, `GET /workouts/{id}`, the dashboard's coach note and `/memory/items` hide its targets once training is blocked.
  Chat's progress reads completed sessions and the one judged. S6: pregnancy gives training and cardio maintain `PREGNANCY_REVIEW` (†) after a
  pending clearance and before pain and progress; the referral stays. `backend/tests/test_workout_targets.py`: 30 tests, 51 undo-checks (one
  equivalent); two finished sessions on the dev server stepped 20 to 22.5 to 25 kg, no model call.
- Workout logger slice 2 (22 Dec; you decided; 0028, rules 1.47.0): pain on a set is a `symptom_reports` row (`source_set_id`) that chat's pain
  rules read; † 9/10 or more, or chest or head at any score, adds a hold through `workout_safety_event()`, 4/10 or more or sharp or joint lists the
  swaps with `PAIN_RELIEF_TEXT`; later sets are stored with `after_hold`. `GET …/exercises/{id}/swaps`, `POST …/exercises` (swap or add, only from
  `library.allowed()`), `DELETE …/exercises/{id}` (409 `has_sets`). Notes (`PUT …/notes`, `finish`'s `notes`) are stored Fernet-encrypted in
  `notes_enc` and read by S1 (live cues only) and the eating cues; a red adds a `NOTE,…` hold, a strong eating cue enters supportive mode.
  `backend/tests/test_workout_pain.py`: 44 tests, 49 undo-checks; pain, a hold, a swap, a note and finish over the API on the dev server, no model call.
- Workout logger slice 1 (22 Dec; you decided; 0027, rules 1.46.0): `backend/app/api/workout_routes.py`. `GET /workouts/today` (in_progress from any day,
  done, ready with the coach's targets and the last completed comparable session, rest_day, not_started, or the plan screen's blocked state),
  `POST /workouts` (refused on hold, pending clearance, pregnancy, no safe exercises, an unstarted plan, a second open session), `PUT` and `DELETE
  /workouts/{id}/sets/{set_id}` (phone ids; same id and content answers the same, other content 409; an edit is a new id with `replaces_set_id`),
  `POST /workouts/{id}/finish` (the phone's `finished_at` or now; refused with no sets, pointing to abandon) and `/abandon`. 0027: one open session,
  one current set per number, set ranges (†), nothing new into a closed session (a `/facts` correction still can). `backend/tests/test_workout_logger.py`:
  51 tests, 51 undo-checks; a session started, logged, replaced and finished over the API on the dev server with a made-up user, no model call.
- Chat and "based on" hide a started target as the plan screen does (22 Dec; you decided; prompt 1.25, rules 1.45.0): `backend/app/pipeline/plan_facts.py`,
  S8 check 21. `backend/tests/test_targets_hidden.py`: 34 tests, 24 undo-checks; seen on the dev server and in the packet built for a made-up user,
  with no model call.
- Adjust, start and the accept gap (22 Dec; you decided; 0026, rules 1.44.0): `POST /plan/targets/adjust` and `POST /plan/start` in `backend/app/api/plan_routes.py`,
  limits in `backend/app/domain/energy.py`, both GETs answer `started`, `/recommendations/{id}/respond` refuses plan and target rows. `backend/tests/test_start_plan.py`:
  32 tests, 34 undo-checks; adjusted and started over the API on the dev server with a made-up user.
- Plan generator (22 Dec; you decided; rules 1.43.0, no migration): `GET`/`POST /plan/training`, `backend/app/domain/plan.py`. 38 tests, one of them over 7,056
  combinations of level, days, time, goal, kit and pain; 30 undo-checks; made over the API on the dev server.
- Training place card (22 Dec; you decided; 0025, rules 1.42.0, prompt 1.24): "I train at the gym now" changes `training_location` and keeps the home
  equipment list; `stages._setup_card`, `library.place`, S8 check 18. `backend/tests/test_training_place.py`, 24 undo-checks, one card confirmed over the API.
- Exercise library (22 Dec; you decided; 0024, rules 1.41.0): 48 exercises, `backend/app/domain/library.py` (what a user may be given) and
  `training.substitute`, new and with no caller until slice 3. Stage 3 takes `band` and `pull_up_bar`, stage 5 takes every movement; both checked by
  tests, the first seen live. 43 tests, 22 undo-checks. The pike push-up is intermediate on purpose.
- Stage 6 energy and targets preview (22 Dec; you decided; 0023, rules 1.40.0): `POST` and `GET /api/v1/plan/assessment` in
  `backend/app/api/plan_routes.py`, rules in `backend/app/domain/assessment.py` and `energy.py`. Seen live with two made-up users. Fixed on the way:
  50-kcal rounding could put a target up to 11.5 kcal under the BMR floor in the cases tried. 17 tests, 26 undo-checks.
- A single pain score must be the latest for the body part and side named (21 Dec; rules 1.39.0): 70 tests, 21 undo-checks.
- A change in a pain score is checked against both reports (21 Dec; rules 1.38.0): 64 tests, 15 undo-checks.
- Every copy of the waiting question leaves the message before S8 (21 Dec; rules 1.37.0): 9 undo-checks.

## Decisions locked (22 Dec 2026; not built yet)
- **Undo on an active same-day recommendation:** allowed only on the current `local_date`; never on `SAFETY_HOLD_ACTIVE` or `CLEARANCE_PENDING`;
  `409` if today's workout session is already completed. It writes an audit row and restores the prior active same-day recommendation for that
  domain, or the baseline plan when there is none.
- **Cuisine (onboarding stage 4):** a `profile_attributes` fact, `cuisine_preference`, like `who_cooks`, `meal_frequency` and `food_budget`.

## Next Up
**Agreed order after the tab bar (27 Dec; follow it without planning it again, each slice on your go):**
1. **Onboarding:** stage 3, height in feet and inches, stage 4 with supplements, stage 5 and stage 6 (starting point, Adjust and Start) are built (28 Dec). The Coach tag on own targets is right on Today and Food (28 Dec). Food and Coach are held back until all five steps are answered (29 Dec). Done.
2. **Coach slice 2:** 2a, older messages with figures hidden, is built (29 Dec). **2b (next):** the "Based on" drawer.

**Onboarding stage 6: Assessment and plan generation** (spec §1B, §3 Screen 1), agreed 22 Dec in four slices, each on your go:
1. **Energy and targets preview:** built 22 Dec (Built & Working). For the dietitian (†): maintenance in pregnancy, the 10% limit (also for a
   `condition` or `medication_flag`, where chat gives no change in diet; you decided 22 Dec to keep it and let the dietitian review it), no deficit under BMI 18.5. No step target or fibre yet.
2. **Exercise library:** built 22 Dec (Built & Working). For the physiotherapist (†): every pain tag; which presses are safe with shoulder,
   elbow, wrist or hand pain (today none); a tag for pain outside the 11 regions (shin, hamstring), which allows no exercise until then.
3. **Plan generator:** built 22 Dec (Built & Working). For the experts (†): session templates, exercise order, sets, reps, rest, no plan in pregnancy,
   and shoulder pain with no equipment, which leaves only leg and core work.
4. **Adjust and start:** built 22 Dec (Built & Working). For the dietitian (†): at most 10% above the TDEE estimate, and fat from 20% to 40% of
   calories. For the doctor and physiotherapist (†): the plan rules for a pregnancy a doctor has cleared; until they exist, start refuses in pregnancy.

**Then, in this order (you decided 22 Dec):**
1. **Chat after a later pregnancy:** built 22 Dec (Built & Working).
2. **The workout logger** (offline set logging from the start), in four slices:
   1. **Today, start, sets, finish:** built 22 Dec (Built & Working).
   2. **Pain on a set, swaps, notes:** built 22 Dec (Built & Working). For the doctor (†): pain in the chest or head on a set holds at any score;
      the stop text; a negated or someone else's S1 cue in a note adds no hold (chat with S2 down would hold).
   3. **Review and target weights:** built 22 Dec (Built & Working). For the doctor (†): the pregnancy maintain in chat; the smallest step for a
      PAR-Q+ yes or a medical constraint.
   4. **Cardio:** built 22 Dec (Built & Working). For the doctor (†): 600 minutes at most; pain in the chest or head during cardio holds at any
      score, and 9/10 elsewhere; cardio is stored during a hold, a pending clearance and pregnancy (a fact, not a choice).

3. **The meal logger**, in three slices (you approved the plan 22 Dec):
   1. **Find foods, log, edit, delete:** built 22 Dec (Built & Working). For the dietitian (†): the largest amounts (3,000 g or ml, 20 portions, 50
      pieces, 30 foods), the diet-note wording. For the doctor (†): the `MEAL` holds, the medicine list, food words that are not body parts.
   2. **Estimates and the day's total:** built 23 Dec (Built & Working). For the dietitian (†): the ranges, and the wording for what is left and above.
   3. **Saved meals and copy:** built 23 Dec (Built & Working). For the doctor (†): a red flag in a saved name holds only when the meal is logged.

4. **Client-Unlock:** built 23 Dec (Built & Working). The rounding decision first written here ("round up when no deficit is allowed") was already how it
   worked; the pause came from maintenance targets rounded down before the pregnancy. You approved the fix: they always round up.
5. **Frontend slice 1:** built 23 Dec (Built & Working).
6. **Frontend slice 2, the Meal Logger:** built 23 Dec (Built & Working).
7. **Frontend slices 2b-1, 2b-2a and 2b-2b** (earlier days, Copy last meal, Saved meals): built 23 Dec (Built & Working).
   **Brand switch, step 1 (the shared look) built 27 Dec; one screen at a time next.** It was planned as: apply `docs/ui-spec-canvas-2026-12-23.md`, self-host Anek Latin (no third-party font requests), and remove the
   automatic system dark mode on everyday pages. Screens not on the canvas (sign-in, Previous and Next, the delete question, "no answer") need a design first.
8. **Frontend slice 3a, the Progress card:** built 23 Dec (Built & Working). Then, one slice each:
   - **Backend slice 3b, log sleep and weight without chat:** built 23 Dec (Built & Working).
   - **Frontend slice 3c, browser forms for sleep and weight**, and the latest weight on the Progress card: built 24 Dec (Built & Working).
   - **Slice 3d, the readiness card:** built 24 Dec (Built & Working).
   - **Slice 3e, energy, stress and broken sleep:** built 24 Dec (Built & Working).
   - **Slice 3f, the coach note's server side:** built 24 Dec (Built & Working).
   - **Slice 3g, the coach note card:** built 24 Dec (Built & Working).
9. **The workout logger in the browser**, one slice each:
   - **Slice 4a, today's workout to read:** built 24 Dec (Built & Working).
   - **Slice 4b, start, log, finish:** built 24 Dec (Built & Working).
   - **Slice 4c, pain on a set, and swaps:** built 24 Dec (Built & Working).
   - **Slice 4d, cardio, notes and the 1 to 10 effort:** built 24 Dec (Built & Working).
   - **Slice 4d-2, cardio outside a workout:** built 25 Dec (Built & Working).
   - **Slice 4e-1, today's workout kept on the device:** built 25 Dec (Built & Working).
   - **Slice 4e-2, pages that reload with no signal:** built 25 Dec (Built & Working). A home-screen icon is a later slice (needs approved artwork). Later: swaps for equipment or preference, adding and removing exercises.
   **After that:** onboarding with sign-up, and chat.
   The Week card with the weekly review and same-day Undo come later.

   **Decided for slices 2 and 3 (22 Dec; all built except what is held); fold into `docs/spec-v1.1.md` in the next spec pass, which this work leaves untouched:**
   - Ranges († dietitian): ±10% for grams, ±20% for household units, ±30% for assumed amounts and mixed dishes.
   - Foods we cannot count: a partial total ("up to X left") with the list of what was not counted.
   - Estimates are worked out on each read, with no `estimates` rows (differs from Screen 6's "Writes").
   - A copied "assumed" amount stays assumed until the user edits it (the spec would make it a user fact).
   - Held for the design-fields migration: the oil/ghee control (needs oil and ghee in `foods`; until then totals say added oil is not counted)
     and stage 4 fasting days (card and medical wording not approved; nothing may say "missed meal").

## Later / Skip For Now
**Parked on 27 Dec; each waits for a sign-off, the one design-fields migration or a clinical review:**
- Step 6b-2, the dumbbell and machine loaders (Chiranjeet's sign-off on their look; the number inputs work meanwhile).
- Oil or ghee (Light, Moderate, Heavy); the fasting card; a calorie preview for one meal.
- Band labels (Light, Medium, Heavy); separate left and right reps; a live count-up stopwatch.
- Chat isn't told whose target it is, so it may call the user's own figure its suggestion: it needs a packet field, a prompt line and a reply check (your choice, 28 Dec: later).
- The personalized plan flow (below); the Week card with the plate's rim segments.
- The Progress and Profile tabs, with the Profile avatar at the top right.
- Hardening before testers join.

- **Personalized plan flow** (parked by you 27 Dec for the next onboarding and plan slice; nothing of it is built). Every "Start workout" is backed by the user's own `user_id` goals and history:
  1. **Full intake:** all health and clearance flags, the 11 pain regions, main goal, experience (`true_beginner` to `advanced`), days a week, equipment, first.
  2. **Pre-filter in code, not a model:** the v2 seed (`workout_splits`, `workout_split_days`, `training_methods`, `progression_recovery_models`, `exercises`, `exercise_joint_flags`) and the 48-exercise catalog with its 11 pain regions pass only safe, valid candidates. `release_tier = 'mvp_core'` by default; `qa_*` tables are internal and never shown.
  3. **Constrained model recommendation** from the intake and those candidates only: the best split (`split_id`) with 1 or 2 valid alternatives; a "How to train" guide for the user's experience (reps left, rep ranges, rest, warm-up ramp, double progression, plain reasons for pain or equipment changes); exercises only by valid `library_key` or `exercise_id`; no invented exercise and no weight worked out by the model.
  4. **The user confirms the split** (or takes an alternative) before the plan is locked.
  5. **Saved and logged under `user_id`:** sets, reps, weight and reps left against that plan. Today's button by state: "Build my plan" (before onboarding), "See the exercises" (ready day), "Resume workout" (open session).
  **To decide before planning it** (found 27 Dec): (a) it changes your 22 Dec decision that the plan generator is fixed rules with no model, so the same facts give the same week; `CLAUDE.md` and the spec say so too. (b) It sends health answers to a model: a paid key and the privacy notice come first. (c) The v2 seed is git-ignored and used by nothing: 19 splits, 157 exercises (79 `mvp_core`), 24 joint flags;
  no expert has reviewed it, and our catalog has its own ids and pain tags. (d) The API takes `beginner`, `intermediate` and `advanced`, not `true_beginner`. (e) Without a model answer (failed, slow or invalid) the fixed-rules plan is the obvious fallback.
- **Weight plate on Today:** needs sessions done and planned this week from `GET /dashboard`; comes with the Week card (its own backend slice). To settle then: past days not done (never "missed"), extra sessions, a plan started midweek, a paused week.
- **For Chiranjeet, from step 1:** you changed the focus ring to navy on light pages (yellow has a contrast of only 1.7 to 1.9 there) and chose the disabled button on dark pages (`#0B1728`, `#22354F` border, `#8FA0B5` text), 27 Dec: both differ from or add to the frozen spec; it has no colour for form mistakes either (bold text now). **Chiranjeet's sign-off is still open** (you confirmed this 27 Dec): your "approved" was for building with central tokens, so a later change is a one-file edit. The spec's items stay Proposed until you say Chiranjeet has signed off.
- **Left for the Food step:** the words "assumed" and "you set" after an amount (spec section 3); today only the line under the amount says it.
- **Two weights for one day:** someone who logs a weight on the log page and then does step 2 on the same day has two readings for that day (stage 2 does not check for one). Known, not fixed.
- **Design handoff of 27 Dec** (from the "Iron Path frontend design" chat, checked against the repo the same day). The canvas stays frozen; the shared look came with step 1.
  - **Answered for the bodyweight, band, hold and carry logger (not drawn, not built):** a live clock for timed holds, the number can be edited afterwards; reps counted per leg; bands labelled Light, Medium and Heavy. The band label needs a backend field. Steps on `main`: +2 reps up to 20, +10 s up to 90 s (†).
  - **Chiranjeet's checklist, still open:** IP tile, green and navy; the five tabs with the centre button; colours; Anek Latin; the FACT, REC and EST styles; the plate as the Today card (or weight stack, or chalk marks) and on the weekly review;
    the dumbbell and machine logger looks; the food screens of 23 Dec with their medical, supportive, paused and earlier-day states; the fasting card and its † wording.
  - **Still held:** oil or ghee control, fasting card, calorie preview for one meal. The canvas's Starting point screen shows a step target, and its Food rules screen asks about fasting: neither is built as drawn.
  - **Outdated in the handoff:** don't rebase `ironpath-workout-logger.patch`; the logger on `main` (22 Dec) replaced it. The pain pause is 9/10 on `main`, awaiting the doctor's sign-off (†), not 8/10.
  - The canvas has no screens for onboarding stages 1, 2, 3 and 5. It was saved again on 27 Dec at 20:57 (version `1798385236-b0d6`), and eleven screens differ by a few bytes from the version before; you checked that save: the editor only wrote the same screens differently (`&amp;`, `disabled=""`), so nothing was redrawn.
- **A meal told in chat and logged on the phone is stored twice** unless the phone replaces it (`replaces_id`): the client must offer that.
- **Only 54 foods**: no sabzi, banana, tea, bread, idli, dosa, poha, oil or ghee, so many meals will have foods typed by name, with no values.
- **A walk told in chat and logged on the phone is stored twice** (22 Dec): both go into `cardio_sessions` and nothing matches them, so the weekly
  load counts both. Needs a rule (same modality and minutes within a few hours?) and your decision on which one wins.
- **Chat does not see the 7-day cardio load yet**: `cardio.weekly_load` is only in `GET /workouts/cardio`; S5's packet and the weekly review need it.
- **A corrected cardio entry loses its pain link**: `/facts/cardio_sessions/{id}/correct` makes a new row, the pain report keeps pointing at the old
  one (it stays active, as for a corrected set). Deleting the new row then leaves the pain.
- **Another day's session on a rest day** (22 Dec): `POST /workouts` takes any session of the active plan, but `GET /workouts/today` gives the plan
  exercise ids only for today's, so a client cannot start a missed day yet.
- **Chat never works out progress yet**: `s5_compute` is called without a session, so "how did my workout go?" gets no next targets in chat. It
  needs prompt work: its own slice.
- **The coach's weight stays when the user lifted more** (22 Dec): full reps under the top at a heavier weight than the coach's keep the coach's
  ("same weight: one more rep"); only a session at the top steps up from what was lifted. Decide whether "same weight" should be what they used.
- **A review is never redone**: a set corrected after finish changes `/today`'s targets at once, not the stored review.
- **`based_on` set ids already resolve** in `GET /memory/items` (exercise_sets is a fact table): nothing to add for the client.
- **Pain on a set uses the sync time** as `reported_at` (no client time yet), so a set queued offline for a day counts its pain from the sync.
- **A note is not read for pain facts**: "knee 5/10" in a note saves nothing (the answer says to tell the coach in chat).
- **A finished session is corrected only set by set** through `/facts/exercise_sets/{id}/correct`; the logger refuses changes once it is closed.
- **Targets after supportive mode ends** (22 Dec): a user who started the plan alone has no way to get targets later; `POST /plan/assessment` answers
  `plan_started`. Needs a way to add targets to a running plan.
- **Changing a started plan or its targets** (22 Dec): both POST routes answer `plan_started`; the weekly review and `target_change` will need it.
- **Stage 6 tracking preferences** (weigh-in series, waist day): not stored; they need new profile attributes.
- **"I bought a band" replaces the whole home equipment list** (22 Dec): the card says so before Confirm; adding or removing one item needs its own
  small slice (S2 must tell "I have" from "I also got", and the card must show the list it will save).
- **Paused, S2/S8 chat polish** (22 Dec; reopen only for a real data-loss or safety bug): read a pain score written without "out of 10" ("your
  knee pain is a 3" passes with no source); "eased" beside a rise ("eased from 4/10 to 6/10" passes); the `/dev/chat` "Facts saved" label when
  nothing was saved.
- **Paused, free-tier model benchmarking** (22 Dec): use `IRONPATH_LLM=dev`.
- **Next small security/ops pass:** read `IRONPATH_ENV` with `.strip().lower()` in `config.py` and `auth.py` (and where `openrouter_provider.py`
  reads it), so `Production` cannot slip past the production checks.
- Left from the 19 Dec cleanup: pyflakes is not in the dev extras, so `pip install -e ".[dev]"` does not install the
  linter CLAUDE.md uses (declaring it adds a dependency: your call). Functions with no caller yet wait for unbuilt
  features: `recovery.recovery_day_suggested`, `recovery.flag_weekly_review` and `training.weekly_hard_sets` (weekly
  review); `energy.activity_factor` and `energy.pick_tdee` have no caller at all; energy's other target functions and
  `progress.waist_change` are used only by tests (plan generation, dashboard).
- Re-running the README setup on a machine that already has it prints `role "ironpath_service" already exists` from
  `db/dev_service_user.sql`; harmless (its GRANT still runs), but it reads like a failure.
- "Undo change" on an active same-day recommendation — `POST /recommendations/{id}/respond` only answers
  proposed ones (409 otherwise). Decided 22 Dec (Decisions locked); needed before the client.
- Dashboard card Week — with the weekly review.
- Weight series choice — the card follows morning weights, else post-workout (as S5 does); the spec's
  "Weigh-in" preference (Screen 1) isn't stored yet.
- Safety banner wording — `reason_code` may join several codes with commas (`S1_CHEST_PAIN,S1_FAINTING`),
  and a user can have two holds for the same cause; the client should split and group them.
- Client app — CORS and the read endpoints are done; Undo (Decisions locked) waits until the thin client loop works.
- "Used for this reply" panel ids (`coaching_events.context_item_ids`) — not in the payload either; decide with the panel design.
- History in supportive mode — old replies may show calorie figures; whether to hide them is your call.
- `based_on` ids that are not memory items (past decisions, planned sessions) come back in `missing`
  from `/memory/items`; showing them needs their own lookup — decide with the panel design.
- Index on `coaching_messages (user_id, created_at)` — history scans the user's rows; fine at pilot size.
- Design-fields migration (fasting, who cooks, oil/ghee, logger metadata) — waits for design approval; one migration, not per screen.
- Cuisine (onboarding stage 4) — decided 22 Dec: the `cuisine_preference` profile attribute (Decisions locked); not built.
- Chat removal with duplicate rules — `remove_diet_rule` voids one lineage; if chat recorded the same food twice,
  one Confirm leaves the other active. Fix in S3/`apply_confirmation` (cover every matching rule).
- Diet pattern from chat vs form — a chat-learned pattern stays alongside the form's (the stricter one wins, safe);
  whether the onboarding form should replace it is your call.
- Form names that trip the eating or safety cues get a 422 pointing to chat; whether the form should instead
  start the support flow itself is a product decision.
- Chat profile values are not checked against `profile_attributes.value_schema` (S3 / `record_extracted_fact`); the
  readers drop bad food values for now. Fix in S3, with a clarification instead of a stored fact.
- Chat and `PATCH /profile` can race on one profile attribute (two current rows; chat facts take `current_date`,
  the form the user's local date). The form now answers 409 instead of 500; serialising both writers is still to do.
- S8 does not yet reject rupee figures (the packet never holds prices); prompt 1.7 forbids them.
- Removing one day of a weekday rule in chat — Confirm removes the whole rule (the card says which days). Keeping
  the other days needs a new confirmation kind in `apply_confirmation` (a migration).
- Weekday rules reach the coach only on their own day (spec §1A "diet rules for today's weekday"), so "what can I
  eat tomorrow" on Monday does not see Tuesday's rule. A spec question.
- Medicines on the supplement form (metformin, thyroxine) are stored as supplements with no `medication_flag`;
  stage 5's "prescribed medication" question is what catches them.
- Pain told in chat is not linked to the form's constraint for the same region: it keeps that constraint's
  movements, but a chat lower score ends both. Linking chat reports to a constraint is a later S3 change.
- An open resolve card is not withdrawn when new pain is reported before it is confirmed (the review's "unsure"):
  confirming it still ends that pain, as the user's own latest act. Revisit with the card design.
- A movement narrows the swap to that pattern only (the spec's wording): a lower back that hurts when bending still
  gets squats and rows. Whether a back or knee pain should also swap the other patterns that load it is a † question
  for the physiotherapist review.
- One question a turn: when a message has a sharp pain and an unclear one ("sharp pain in my knee and my shoulder
  hurts"), the score question wins and the unclear one is not asked again. A retried turn asks the unclear question
  only for reports its re-extraction matches (the score question is always asked, from S5).
- † The pain-relief card's wording (`compose.PAIN_RELIEF_TEXT`) and the severe score (9) need the expert review; the
  onboarding form takes no quality yet (the workout logger's pain toggle, not built, will).
- Chest, head and belly pain never become a referral here (they are not swapped; S1 and the hold cover the red flags).
  A lasting non-red headache or stomach ache gets no referral: a † decision for the physiotherapist/doctor review.
- A referral repeats on every training turn while it holds; whether to quiet it after the user says they booked one
  is a product decision (there is no "booked" state).
- Chat cannot resolve a condition, medicine or pregnancy (only an injury or pain), and the clearance card does not
  either: those stay as medical flags until a way to end them is decided.
- † Clearance card policy: it reuses lift_hold's test (a doctor examined them); a "supervised activity only" yes gets
  the same card (worded "on your own"), and whether it should is an expert question. A doctor's limit (S2 status
  `restricted`) is not stored anywhere yet; it only means no card is offered.
- After clearance the PAR-Q+ yes answers leave the packet (`health_screen_yes` shows only while pending); plan
  generation should read `parq_answers` for conservative defaults (spec §1B).
- Residual: app_api SQL can spend a live, unexpired clearance card and call `resolve_parq_clearance()` without the
  confirm route's audit row. Same effect as the user confirming the card they were offered. Chat still stores region words as said; only the resolve card maps them to the body map.
- Plan and target generation must read `pregnancy` (`energy.propose_targets(pregnant=...)` has no caller yet).
- A retried stage 5 PATCH after a lost response gets 409; the client should then read `GET /profile`.
- † Stage 1 in supportive mode (before real testers join): `/setup` still offers "Lose fat" and "Smaller waist" to someone already in supportive mode, and the server accepts them (no calorie figures are given). Decided 27 Dec: left as it is until the expert review.
- A health "yes" tapped by mistake can't be corrected after Finish: only a confirmed doctor's clearance ends the wait. The check page lowers the risk; a real correction needs backend work. A pregnancy can't be ended either.
- Today's note for a pending clearance says "Your plan comes after that", also in pregnancy, where there is no plan afterwards. The words are the server's.
- † Stage 6 in the app: what each activity level means (`ACTIVE` in `frontend/lib/plan.ts`), for the dietitian.
- Once started, the plan and targets can't be changed in the app yet (both POST routes answer `plan_started`).
- † Stage 5 in the app: our wording of the seven questions, the movements in everyday words, the pain texts and "call 112" need the expert review (`QUESTIONS`, `MOVES`, `SEVERE` in `frontend/lib/setup.ts`).
- † Stage 5: the pain cut-off (9/10), the PAR-Q+ → constraint mapping, rule 20 and the CLEARANCE_PENDING wording.
- No upper-limit table for supplements (spec §1B "never exceed an established upper limit", †): the coach is told
  never to raise a dose, and S8 grounds every dose figure, but nothing sums overlap across products yet.
- "None" for supplements is not stored: the server cannot tell it from not answered, so the card says nothing.
- Chat never supersedes supplement rows (`record_extracted_fact` has no supplements branch), so chat alone can
  leave "taking" and "stopped" rows for one product side by side.
- The † weight-control list (`domain/supplements.py`) and the new check-13 phrases need expert sign-off.
- Stage 3 "other activity" (swimming, sport, walking) — no profile attribute for it yet.
- Free text in onboarding (stage 1 success, stage 3 routine) — needs the S1 safety and eating-cue checks before it
  reaches the coach.
- Plan generation (stage 6, Assessment), workout logger, meal endpoints, weekly review — weeks 2–5.
- Re-extraction job for failed S2 turns, SMTP provider, deployment, backups, monitoring — not needed for local work.
- Consent withdrawal, export, deletion, breach process — required before public launch, not for the pilot build.
- Voice input; Hevy/Strong import — later by decision; IFCT food data — needs ICMR-NIN permission.
- Live Gemini testing — the key is free tier (Gemini 4 models: about 20 requests a day), so use the dev provider.
