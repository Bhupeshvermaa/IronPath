---
paths:
  - "backend/**"
  - "db/**"
---
# Backend rules
Moved word for word from `CLAUDE.md` on 29 Dec 2026. The safety rules stay there and count here too. Written by Tab 2 only.

- **A reply never says a waiting card's change was made** (decided 21 Dec; prompt rule 22, S8 check 18
  `CARD_NOT_CONFIRMED`): "I've marked it as resolved", "your records are updated" and "your goal is now strength" are
  rejected while that kind of card (`PacketView.pending_cards`) is under the reply; a condition, a question or the user's
  own words ("glad to hear your knee pain is resolved") pass, and so do facts saved this turn. A new card kind needs its
  patterns in `_CARD_DID` / `_CARD_IS` and a row in `tests/test_card_claims.py`. The template points at the card.
- **A symptom report's type is corrected right after S2** (decided 21 Dec; `stages.with_known_kinds`,
  `health.symptom_kind`), before the safety gate and S3: another word made the CHECK drop the whole report. Known words
  map († `KIND_WORDS`), "joint pain" also gives the quality, and an unknown or missing one is pain. It may never end a
  pain: with a score under 4/10 an unknown word, and on a relax_or_reset an unknown or missing one, stays unsaved and the
  coach asks again. The log names the word only.
- **Facts come from the new message only** (decided 21 Dec; `stages.s2_extract`): when S2 quotes words that are in an
  earlier turn and not in this message, it is asked once more (at most `STALE_RETRY_S`, attempt stage `s2_retry`) with only
  the coach's last message, before the safety gate. Old facts are dropped; a table still lost after both
  (`Extraction._unread`) asks `UNREAD_QUESTION`, never the old words, and a lost pain with a 9 or 10 in the message is red
  (`unread_pain_flags`). A red or an eating concern from the first reading stays.
- **A pain that names no body part gets it from what is stored** (decided 21 Dec; `stages._place_pain`, in S3): the pain the
  coach's last message asked about, else the one active pain. Two or more are asked about ("Is that your knee or your left
  shoulder?"), none asks `WHERE_QUESTION`, and nothing is stored until the answer; S6 still speaks for the active pains.
  When the message names a body part S2 left out (`health.names_body_part`, † word list: a row in
  `tests/test_pain_region.py` for every change), it asks and never guesses. A 9 or 10 is red in every case. Keep the older
  turns in S2's first call: without them it lost short answers and body parts (tested 21 Dec).
- **A pain score is a number in the new message** (decided 21 Dec; `stages.with_told_scores`, right after S2): any other score S2
  gives becomes the message's one possible score when it tells of one pain, else it is dropped and the coach asks "How bad is the
  pain in your knee, from 0 to 10?" (`ASK_SCORE`, `PAIN_UNCLEAR`). "Doesn't hurt any more" is 0 with no number. † When S2 reports
  a pain and the message has a number that could be a 9 or 10, it is red whatever score S2 gives, also "it went from 9 to 4"
  (`severe_pain_told`). `safety.pain_scores` skips only numbers tied to something else (days, kg, reps, RPE); unclear ones
  count. † Word lists: a row in `tests/test_told_scores.py` for every change.
- **Energy, stress and sleep quality are stored from 1 to 5** (decided 21 Dec; `recovery.to_five`, in S3): told out of 10, or 6 to 10
  with no scale, they are halved and rounded up (†: 4/10 is 2, 7/10 is 4); 1 to 5 with no scale stays as told. Two scales are told
  apart by the words beside each number. Any other score is left out, the rest of the log is stored, and the coach asks "How is
  your energy, from 1 to 5?" (`WELLNESS_QUESTIONS`). The 9 check runs before this and sees the user's own number. † A row in
  `tests/test_wellness_scale.py` for every change.
- **The coach writes plain words, and S8 reads them** (decided 21 Dec; prompt STYLE and rule 3): "stop each set with about 3 reps left in you",
  "swap any exercise that hurts your knee", "you're not fully recovered today"; no RIR (unless the user said it), readiness colour,
  "substitution" or "pattern", and no exercise the user or an item did not name. S8 grounds every number of sets, reps, reps left or RIR
  (`validate.TRAINING_COUNT`), and "not fully recovered" (yellow, red) or "you look recovered" (green) must match the packet's readiness.
  Whole numbers reach the model as 4, not 4.0 (`packet._whole`). † Word lists: a row in `tests/test_plain_words.py` for every change.
- **A score of five is the user's own** (decided 21 Dec; `validate.scores_of_five`, S8 checks 2 and 3): "2 out of 5", "2/5" and "2 of 5" are
  read as energy, stress or sleep quality, whichever the sentence names (none named: any of the three), and must be a stored score with its
  source noted. Never matched with sleep hours, pain or soreness. "3 of 5 sets" is no score. Scores in words are not read. † Word lists: a row
  in `tests/test_score_of_five.py` for every change.
- **A change in a pain score is read as one statement** (decided 21 Dec; `validate.pain_changes`, S8 check 2): "from 4/10 to 6/10" needs two
  reports of the same body part and kind in the packet, the first score told before the second, whatever is cited; then noting one of
  the two is enough. A fall is rejected once a later report is higher again; left and right are never mixed. The word itself ("eased from
  4/10 to 6/10") is not checked yet. † Word lists: a row in `tests/test_pain_change.py` for every change.
- **A pain score belongs to the body part named, and is the latest** (decided 21 Dec; `validate._score_violations`, S8 check 2): "your knee pain is
  3/10" needs a pain report for the knee, on the side named, whatever is cited. An older score needs its clause to be about the past ("was",
  "last time", "you reported"); when left and right differ the text must say which; soreness and pain are never swapped. Scores without "/10"
  or "out of 10" are not read. † Word lists: a row in `tests/test_pain_score_part.py` for every change.
- **No internal label in anything the user reads** (decided 21 Dec; S8 check 20 `LABEL_IN_TEXT`): ids in brackets of their own
  ("chest pain [f_1]") are taken out of every visible text and the claims' quotes before S8 (`validate.without_labels`, in
  `s7_compose`); an id anywhere else ("based on e_1") is rejected. The server's pending question is never changed. Reason codes
  and field names in a reply are not covered.
- **Active pain advice comes once a day and with every training or recovery message** (decided 21 Dec; `stages.pain_advice_due` →
  S6 `pain_advice_due`): due when the message stored a recovery or cardio fact (or a sleep, energy or stress question is asked), whatever
  S2 called it, or when a swap or a referral reason is in none of today's chat replies (the user's own day). During a hold or a
  pending clearance only the referral can be due; an eating signal goes first. With a pain active the template says "Got it.",
  never that the plan stays as it is.
- **The server asks its own question** (decided 21 Dec; `compose.with_server_question`, in `s7_compose` before S8): a waiting question is put in
  the draft in the server's words, whatever the model wrote there, and a copy standing as its own sentence leaves the message.
  The minutes question's example ("20 minutes") goes with it in any quotes or brackets, also after a lead-in, so S8 never reads it as an
  invented number; S8 itself allows nothing extra. A message that was only the question becomes "One quick question." A row in
  `tests/test_server_question.py` for every change.
  S8's `PENDING_CLARIFICATION_NOT_ASKED` stays as a safety net.
- **A walk is never lost** (decided 21 Dec; `domain/cardio.py`, in S3): the activity and effort words are put into the ones
  `cardio_sessions` takes. The user's own words win over S2's word, an unknown one or a treadmill alone is `other`, and an effort
  such as "brisk" is left out. Minutes are kept only when the user gave a time (not a distance, steps or a clock time), else the coach
  asks "How many minutes was your walk?" and a bare "30" is about the activity named there. † A row in `tests/test_cardio_words.py`
  for every change.
- **A fixed reply is the coach's last message too** (found 21 Dec; `orchestrator._recent_turns`): it is stored with the role `template` and
  handed on as `assistant`, else its question is forgotten and, with S2 down, a bare "9" answering a pain-score question was missed.
- **"Dull" is stored only when the user says it** (decided 21 Dec; `health.says_dull`, in `with_known_kinds`): S2 can carry
  it over from an earlier turn, and with a low score it ends a sharp pain. It also stays when the coach's last message
  asked the soreness-or-pain question. "Sharp" and "joint" are never removed. † Word list: add a case to
  `tests/test_dull_said.py` for every change.
- **A stated duration counts toward "lasting"** (decided 19 Dec; 0019 `symptom_reports.onset_date`). S2 gives
  `duration_days` (never a date); S3 turns it into `onset_date` counted back from the day the report is about
  (`health.stated_onset`, `stages._local_day`), floored at the birth date, never dropped. The form's stage 5 takes an
  optional `onset_date` (birth date to today). A pain runs from the earliest of when it was told, its own onset, its
  constraint's, and an injury's told in the same message; an onset date counts from the start of the next local day,
  so "for a week" is not yet "more than 7 days".
- **The stage 6 preview and chat say the same** (decided 22 Dec; `domain/assessment.py`, `api/plan_routes.py`): `POST /plan/assessment` saves
  `occupation_activity` and `avg_steps` as profile facts, then stores BMR and TDEE (EST) and a `proposed` nutrition target (REC). GET runs
  `assess()` on today's facts again and shows no figures when they no longer match (`outdated`). Clearance pending: estimates only.
  Pregnancy: maintenance only (†). A PAR-Q+ yes, also once cleared, or a medical constraint: at most a † 10% deficit. BMI under † 18.5: no deficit.
  While a `MEDICAL_CONSTRAINTS` constraint is active the target holds calories only (0023), because prompt rule 17 gives no protein amount.
  Supportive mode: no figures, nothing worked out. Rounding never goes below the floor or past the largest deficit.
- **One exercise library, one filter** (decided 22 Dec; 0024, `domain/library.py`): 48 exercises; names and `library_key` from `data/seed/v2`
  where it has them, but instructions, equipment words and pain tags are ours. `EQUIPMENT` and `PAIN_TAGS` match 0024's CHECKs: change both.
  Choose exercises only through `library.allowed()` (and `training.substitute()`): a gym stores no equipment fact, so `available_kit()` gives it
  its kit. It fails closed: an unknown place, word or level unlocks nothing, and a pain region no tag covers ("shin") allows no exercise.
  † Tag when in doubt (a physiotherapist reviews every tag before the pilot). A pain told by movement takes out that pattern, else the
  region's tag does. Leg press is the weight stack only: a sled's own weight is unknown. A carry is `timed` with a weight and grows by
  time. Never change a row's id, or its `implement_count` once sets are logged. S6 does not read the library: it swaps patterns.
- **Where the user trains and what they have at home are two facts, one card each** (decided 22 Dec; 0025, `stages._setup_card`, kind
  `change_equipment`): the payload holds only `training_location` (gym, home, both) or only `equipment`, and `apply_confirmation` refuses anything
  else. A place is never stored as equipment (`library.place`); a gym leaves the home list saved. An unclear place is asked about, and no card
  comes when nothing would change. An equipment card replaces the whole list, and its text says so.
- **The plan generator is fixed rules** (decided 22 Dec; `domain/plan.py`, `GET`/`POST /plan/training`): no model, the same facts give the same week,
  saved as a `proposed` `workout_plans` row; weights stay blank. Exercises come only from `library.allowed()`; a movement with nothing left is
  left out and said, never filled. GET builds it again and shows no plan when the facts no longer give it (`outdated`). No plan during a hold, a
  pending clearance, pregnancy (†) or a pain or injury no tag covers. Pain is `active_pain` plus, until resolved, the movements the user named and
  the region of an injury with none named (†). Beginners get at most 4 days, others 6. † Templates, `ORDER` (every `library_key` once), sets,
  reps, rest and times are for expert sign-off.
- **A plan or target and its recommendation always have the same status** (decided 22 Dec; 0026 checks it at commit, whatever wrote it).
  Only the routes in `plan_routes.py` change them; `/recommendations/{id}/respond` answers 409 for them, and for accepting chat's `plan_change` or
  `target_change`, which nothing applies yet. Their own rec types (`training_plan`, `nutrition_target`); S9 never replaces a linked row.
  `POST /plan/targets/adjust` takes the user's figures or refuses them with the range (`energy.adjust_targets`), never moves them: carbs are the rest,
  calories only under a medical constraint, at most † 10% above TDEE and † 40% fat. The coach's row becomes `modified` with the diff in `user_edit`;
  the new pair keeps the coach's figures (`payload.suggested`). Freshness compares `suggested` with today's `assess()`, then the edit with today's
  limits: an edit alone is never `outdated`. `POST /plan/start` locks the `users` row, checks everything again and makes plan, targets and both
  recommendations active, or nothing; refused in pregnancy (†); in supportive mode the plan starts alone. Once started, only a health change
  hides the figures (`assessment.still_fits`), never a new weight.
- **Chat and "based on" show a started target only as the plan screen does** (decided 22 Dec; `pipeline/plan_facts.py`, the one reader of these
  facts). `started_target()` says all, calories only or none; `build_packet` leaves the rest out (BMR and TDEE too) and sets `user.targets_hidden`,
  `/memory/items` withholds it. Prompt rule 15: the targets are paused, ask a doctor or dietitian, never "not set up". S8 check 21 `TARGET_HIDDEN`
  rejects any calorie or macro figure to eat, also one the user typed; a food's own values pass. No planned session in the packet in pregnancy.
  A row in `tests/test_targets_hidden.py` for every change.
- **The workout logger trusts the phone's ids, never its content twice** (decided 22 Dec; 0027, `api/workout_routes.py`, no model). The phone makes every
  id and key; the same id and content answers the same and writes nothing, other content is a 409. A set is never changed in place: a new id with
  `replaces_set_id` voids the old one in the same transaction. A session starts only when the plan screen shows the started plan (not on hold, pending
  clearance, pregnancy or no safe exercises), one at a time. A slab number is `stack_slab` with no `load_kg`; lb is stored as kg; bodyweight and
  timed sets have no load; a carry has weight and time. Finish takes the phone's `finished_at` (not before the start, not in the future, † 12 h at most)
  and needs one current set, else abandon. "Last time" reads completed sessions only.
- **Pain on a set is a pain report; the logger never decides more than chat would** (decided 22 Dec; 0028). The pain toggle always has a score and a
  picker region (`PAIN_RULES`, served by `GET /today` so the phone never keeps its own numbers); S3-like, it writes `symptom_reports` with
  `source_set_id` and the exercise's pattern as the provoking movement, so `active_pain`, swaps and referrals read it. † 9/10 or more
  (`safety.SEVERE_PAIN_FROM`) or chest or head at any score adds a hold (`SET_…`), only through `workout_safety_event()` (SECURITY DEFINER: it can
  only add a logger hold or enter supportive mode, each with a `log` coaching event; app_api has no INSERT on `movement_restrictions`). A removed or
  replaced set voids its report, never its hold. Sets are stored during a hold (`after_hold`); swaps and adds are refused, and only exercises
  `library.allowed()` gives may be added. Notes are Fernet-encrypted in `notes_enc` (plain `notes` is barred) and read by S1 (live red cues, and a
  possible 9 or 10 beside a pain or body part: `NOTE,…` hold) and the eating cues (a strong one enters supportive mode). A note is never a fact.
- **The coach's next target comes from finished sessions, and today can only hold it** (decided 22 Dec; 0029, `api/workout_targets.py`). `next` is
  worked out on each request (REC, `based_on` the newest session's sets), never put in a set; no history gives no weight. `training.logged_target`
  judges each session against the target it was given; `held_target` holds for readiness not green and, †, takes the smallest step with 3 reps
  left for a PAR-Q+ yes or a medical constraint. A slab is never kg. Finish stores one `session_review` only through `workout_review()`; it
  replaces nothing, and its targets are hidden once training is blocked. Chat's progress reads completed sessions only (plus the one judged).
  † S6 gives training and cardio maintain `PREGNANCY_REVIEW` in pregnancy (prompt rule 20), after a pending clearance, before pain and progress.
- **Cardio in the logger is chat's table, and a fact** (decided 22 Dec; 0030, `api/cardio_routes.py`, no model, never a calorie figure). Phone ids
  and keys as for sets; † 600 minutes at most (the database takes chat's 1440); easy, moderate or hard only. An edit is a new id with `replaces_id`.
  Inside a workout the session must have arrived and be open, then only `/facts/.../correct`; a standalone entry stays editable. Stored during a
  hold, a pending clearance or pregnancy, with a `notice`. Pain is a report (`source_cardio_id`, region only); † 9/10, chest or head adds a `CARDIO_`
  hold through `workout_safety_event()`; the same pain sent again with an edit adds no second one (rules 1.57.0). A session with only cardio finishes and is reviewed. Chat's S3 stores only `cardio.CHAT_FIELDS`.
- **A meal on the phone is a fact, never blocked and never a figure** (decided 22 Dec; 0031, `api/nutrition_routes.py`, `domain/meals.py`, no model). Phone
  ids and keys as for sets; the whole meal is one call, an edit a new id with `replaces_id` (also over a chat meal). The database voids a meal's foods
  with it, and `/facts` answers 409 for a phone meal. An untouched amount is `estimate`, one the user set `user_fact`. Diet notes only inform, on the
  meal's own day; in supportive mode allergies only. Notes, and typed names `meals.private()` flags, are stored encrypted: `retrieve.meal_foods` is the one
  reader for chat and `/memory/items` and never selects them or gives a guessed amount. Red flags add a `MEAL,…` hold through `workout_safety_event()`;
  a name is read as "I take <name>", but a medicine's name alone only points to chat. † Word lists: a row in `tests/test_meal_logger.py` for every change.
- **The day's food total is worked out on each read, and never hides what it left out** (decided 22 Dec; `GET /nutrition/day`, `domain/nutrition_day.py`, no
  model, no `estimates` rows). Every figure has a low and a high: † ±10% grams, ±20% portions, ±30% assumed amounts and mixed dishes. A typed food or a chat
  meal is `uncounted`, never 0: the total is then partial and only "up to X left" is given. What is left is for today only and comes from
  `started_target()`: calories only under a medical constraint, none when paused. Above the target is said plainly, never as a fault. In supportive mode the
  fields for figures are absent, and a figure in the user's own words is left out. A row in `tests/test_nutrition_day.py` for every change.
- **A saved or copied meal is never more certain than its source** (decided 22 Dec; `api/saved_meal_routes.py`, `POST /food-logs/copy`, no model, no figure).
  Assumed amounts stay `estimate` until the user edits them. A copy takes all of the slot's meals on the last earlier day it was logged and names that day; a
  chat-only day is refused by name, never guessed at or skipped. Names are checked like a logged meal's; a flagged one is ciphertext inside
  `saved_meals.items` (`meals.saved_name`), and only `meals.saved_in_words` may show the row elsewhere. A saved meal cannot add a hold: its name is read
  again when it is logged. A row in `tests/test_saved_meals.py` for every change.
- **The dashboard says what the screens say** (decided 23 Dec): its `today` and `food` cards come from the functions behind `/workouts/today` and
  `/nutrition/day` (`workout_routes._today`, `nutrition_routes._day`), never their own queries. A row in `tests/test_client_unlock.py` for every change.
- **A maintenance target never rounds below the TDEE estimate** (decided 23 Dec; `energy.propose_targets`): goals with no planned deficit or surplus round
  up to 50 kcal, so a pregnancy told later does not pause them for rounding alone.
- **Sleep and weight are logged without chat as facts** (decided 23 Dec; `api/body_routes.py`, `PUT /log/weight/{id}` and `/log/sleep/{id}`, no model, no migration). The app's id is the only key; an edit
  is a new id with `replaces_id`; `DELETE /facts/...` removes. One weight a day of each kind and one night a day, chat's rows included: a second is a 409 `already_logged` with the first, never a silent
  replacement. The kind is the user's answer, never read from the clock. Never blocked; the answer is the entry alone, and in supportive mode a refusal leaves the earlier kg out and the dashboard sends no
  `latest` weight. An edited night keeps the energy and stress told with it, unless they were told again since. A row in `tests/test_body_log.py` for every change.
- **Today's readiness reads the newest value of each** (23 Dec, rules 1.55.0; `retrieve.today_recovery`): never one row, or "energy 4" told later hides a 4 h night. Soreness counts by the user's own day. `recovery.of_day()` is
  the one way chat, the logger and the dashboard get the level. The estimate chat stores is only a record of what it used: never show it as today's.
- **CORS and `IRONPATH_ENV`** (decided 23 Dec): origins come from `config.cors_origins()`, never a wildcard and never with credentials. Read the environment
  name only through `config.environment_name()`.
- **Energy, stress and broken sleep are logged on the same page, and the newest answer counts** (decided 24 Dec; `PUT /log/feeling/{id}`, `DELETE /log/feeling/{entry id}/{name}`, `FeelingForm`). A second answer is no duplicate and never asked about; only what
  the user changed is sent. Removing one clears it for its whole day, and only when it is still the newest (else 404 and the day is loaded again). An entry that holds more is replaced by a copy without it at the same `recorded_at`, so the copy never
  counts as newer than what was told since. Removing a night keeps a broken-sleep answer given apart from it. A row in `tests/test_body_log.py` for every change.
- **The coach note is checked against today's facts and worded by the server** (decided 24 Dec; `routes._coach_note`, `domain/coach_note.py`). One note at most, the first that applies: a referral, a swap for an active pain, today's easier cardio, the last
  finished session (recounted on each load). The first two come from `active_pain` and `pain_referrals`, not from stored advice, so logger pain counts and `ref` is null. Never the model's wording, a reason code or any other stored type. While training is
  blocked: a referral or the session's facts only. No next targets when today is not green: they are today's lighter ones. A row in `tests/test_coach_note.py` for every change.
- **An old chat message is checked again each time it is read** (decided 29 Dec; `domain/chat_history.py`, `pipeline/chat_read.py`, rules 1.59.0). `GET /coach/history` and a resent key (`_replay`) go through `readable()`: supportive mode hides messages with calories, macros, body weight or loss rates, the user's own too,
  and coach replies with diet wording; paused targets hide coach replies with a calorie or macro figure, calories-only those with a macro. The whole message is hidden, never one sentence, and nothing stored changes, so it returns when the mode ends. Red replies, support and relief texts always stay. The history answer never carries cards or recommendations.
  A body weight stored from a message hides it whatever its words. † Word lists: a row in `tests/test_chat_history.py` for every change.
- **The same weight told twice on one day is one weigh-in** (decided 21 Dec; `stages._same_weigh_in`, chat only): S3 keeps
  the current row and its id is the receipt. Two different named times (morning, evening) are two weigh-ins, and a
  repeat that first says when is stored, because the trend reads one series. Other facts told twice are stored twice.
- **Progress needs the coach's weight.** Full reps below the target load keep the target (`BELOW_TARGET_LOAD`);
  at or above it, the next load steps up from the lightest working set.
- **Diet rules have one stored shape** (`domain/diet.py`, enforced by a CHECK in 0015): vegetarian excludes
  eggs, eggetarian allows them. S3 asks again when it cannot read a rule; it never stores it as it came.
- **Food values come from the `foods` table, never from the model.** `db/load_foods.py` loads
  `db/foods/indian_protein_foods.json` (54 foods; `db/build_foods.py` rebuilds it from USDA downloads; do not
  edit its numbers by hand). `app/domain/foods.py` picks the foods the user named plus, for a nutrition
  question, high-protein ones; all must fit today's diet rules. They reach the packet as FOOD items (`n_`
  ids, resolved to `food:<uuid>`, never stored as evidence), and S8 wants "about" beside their values.
  None in supportive mode; no suggestions while a `condition`, `pregnancy` or `medication_flag` constraint is
  active (†).
- **Chat turns:** S0 stores the message before the per-user lock. A retry with the same key never
  records a fact twice: S3 reuses the facts an earlier run stored. Failures send an `error` status
  with `action: resend_same_key`.

Also read in `.claude/rules/frontend.md` when you change these:
- The readiness card never gives an all-clear it can't back
- A next target's line is written by the server
- A red pain stops the workout on the device at once
- A target is credited to whoever set it
- Food and Coach wait until setup is done, but Coach is never locked
