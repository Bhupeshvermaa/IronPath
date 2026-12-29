# Iron Path

Adaptive AI fitness coach (v0.9 pilot backend). Built to the frozen **spec v1.1**: a copy is
in `docs/spec-v1.1.md` (stage contracts §1A, decision rules §1B, packet/prompt/validator §1C,
schema §2, screens §3, test scenarios §4, phasing §5). Read the relevant section before changing
a stage. The original Claude Doc is the source of truth; where the copy and the code differ on
prompt wording or provider details, the code is newer. README.md covers setup, layout and database
guarantees.

## Architecture in one breath
- Layer A: versioned prompts in `backend/app/llm/prompts.py` (prompt_version 1.26).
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
- **A reply never says a waiting card's change was made** (decided 21 Dec; prompt rule 22, S8 check 18
  `CARD_NOT_CONFIRMED`): "I've marked it as resolved", "your records are updated" and "your goal is now strength" are
  rejected while that kind of card (`PacketView.pending_cards`) is under the reply; a condition, a question or the user's
  own words ("glad to hear your knee pain is resolved") pass, and so do facts saved this turn. A new card kind needs its
  patterns in `_CARD_DID` / `_CARD_IS` and a row in `tests/test_card_claims.py`. The template points at the card.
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
- **A pain that was lost or could not be placed never raises the weights** (decided 21 Dec; `Recorded.pain_unclear` → S6): training
  is decided, active pains still give their swaps and referral, and an earned step up becomes maintain `PAIN_UNCLEAR` (a hold,
  clearance, lighter day and deload still come first). When anything was lost, the template says "I haven't changed your
  plan.", never "Got it" (`fallback_reply(unread=…)`).
- **A pain score is a number in the new message** (decided 21 Dec; `stages.with_told_scores`, right after S2): any other score S2
  gives becomes the message's one possible score when it tells of one pain, else it is dropped and the coach asks "How bad is the
  pain in your knee, from 0 to 10?" (`ASK_SCORE`, `PAIN_UNCLEAR`). "Doesn't hurt any more" is 0 with no number. † When S2 reports
  a pain and the message has a number that could be a 9 or 10, it is red whatever score S2 gives, also "it went from 9 to 4"
  (`severe_pain_told`). `safety.pain_scores` skips only numbers tied to something else (days, kg, reps, RPE); unclear ones
  count. † Word lists: a row in `tests/test_told_scores.py` for every change.
- **A 9 is red even when S2 reports no pain** (decided 21 Dec; `stages.unreported_nine_flags`, before the safety gate, also with S2
  down): a possible 9 or 10 that answers one of the coach's score questions, or that comes while a pain is active, is red. With
  an active pain, a number S2 gave to something else (energy 9, soreness 9) does not count (`nine_left_over`: one number per
  fact, inside its own words, and only when they say what it is; "it's a 9 now" as energy explains nothing). With no active
  pain nothing changes. A new score question must match `safety.SCORE_QUESTION` (`tests/test_unreported_nine.py` finds them).
  With S2 down, only a number plainly given as energy, stress or sleep quality is taken out (`safety.without_wellness_scores`:
  "energy 9", never "low energy 9" or soreness), and none when the message mentions a pain or a body part. † A row in
  `tests/test_energy_nine_down.py` for every change.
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
- **An active pain is never played down** (decided 21 Dec; prompt rule 8, S8 check 19 `PAIN_DISMISSED`): while S5 has an
  active pain (`PacketView.pain_active`), "nothing to worry about", "your knee pain is normal", "it will go away on its
  own" and "no need to see a doctor" are rejected, also before a referral is due. "See a physio if it gets worse" passes
  until then, and so do a missed session or muscle soreness; an unclear "it" counts as the pain. † Word lists: a row in
  `tests/test_pain_dismissed.py` for every change.
- **A stated duration counts toward "lasting"** (decided 19 Dec; 0019 `symptom_reports.onset_date`). S2 gives
  `duration_days` (never a date); S3 turns it into `onset_date` counted back from the day the report is about
  (`health.stated_onset`, `stages._local_day`), floored at the birth date, never dropped. The form's stage 5 takes an
  optional `onset_date` (birth date to today). A pain runs from the earliest of when it was told, its own onset, its
  constraint's, and an injury's told in the same message; an onset date counts from the start of the next local day,
  so "for a week" is not yet "more than 7 days".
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
- **The frontend shows, it never decides** (decided 23 Dec; `frontend/`): no figure or health rule is worked out there. A state it does not know shows
  "Update needed", never a session or a figure; reason codes never reach the screen (`SafetyBanner`: a new S1 code needs its words there); supportive mode is
  checked before any figure. Only `lib/api.ts` calls the API, from the browser. No third-party scripts (the token is in `localStorage`). The look is the
  entry below; the tab bar has its own entry. A test in `frontend/tests/` for every change.
- **A meal in the browser is sent once and shown safely** (decided 23 Dec; `frontend/lib/meal.ts`). No answer: only the same request may go again; other content is a
  new id. An edit resends the note and `saved_meal_id` with `replaces_id`, or they are lost. An untouched amount stays `assumed`; a typed food gets no guess.
  Names, chat text and diet notes are shown as `GET /day` words them: `GET /food-logs` can hold a figure in supportive mode. "Keep it" stands where Delete was.
- **A whole meal typed at once gives the foods in it** (decided 28 Dec; `meals.named()`, `several` in `GET /nutrition/foods`, `FoodSearch`, `MealItems`). Only when the search finds nothing for the words as one food. Each food is tapped by the user, never added by itself; a number typed there ("2 roti") is not read, so the amount starts assumed.
  "Show all foods" opens the whole list. An amount box takes digits only (a comma stays and is asked about); a typed food shows no amount or − and + until it has a unit. Rows in `test_meal_logger.py` and `mealLook.test.tsx` for every change.
- **A meal's day is the profile's, never the device's** (decided 23 Dec; `frontend/lib/day.ts`). Today comes from the server; times are read and shown in the timezone of
  `GET /me`. The browser opens today and the 6 days before it (`DAYS_BACK`: the server refuses a meal over 7 × 24 hours old); any other day in the address is today.
  An earlier day starts with no time and shows nothing about what is left. Every link to the form carries its day, so a page open past midnight never moves a meal.
- **Copying a meal in the browser saves at once, and says so** (decided 23 Dec; `frontend/lib/useCopy.ts`, Food page, today only). The meal is never preselected; the time is
  the tap's. No answer: only the same request may go again. A page open past midnight sends nothing. The result and its safety message stay until dismissed, outside the
  day's data. A slot told only in chat is said by day, never replaced by an older day. The styling reference for the later brand switch is `docs/ui-spec-canvas-2026-12-23.md`.
- **A hidden name is never sent back** (decided 23 Dec; `frontend/lib/saved.ts`). In supportive mode `GET /saved-meals` replaces a name with a figure by "a food the user added" or
  "a saved meal" and never sends the real one. Such a food is left out of the form and said, and such a meal can't be edited: storing the stand-in would lose the name the allergy
  and danger checks read. If `meals.PRIVATE_FOOD` or `PRIVATE_MEAL` changes, change it there too. A new meal saved under a name while it is logged is linked to it (`saved_meal_id`), so a
  red-flag name adds its hold on logging; saving alone adds none, so nothing there may say training is paused. Saved meals are logged on today only.
- **The readiness card never gives an all-clear it can't back** (decided 24 Dec; `routes._readiness_card`, `frontend/components/ReadinessCard.tsx`). Worked out on each load. Nothing told is `check_in`, though the rules call it green.
  `told_only` shows facts and no verdict: training blocked or the profile incomplete (either way), or green with an active pain or something low the rules do not count († `recovery.low_but_not_counted`: sleep quality 2 or less,
  broken sleep, stress 4 or more). Never "you can train", never a colour. "Fewer sets" only while a session is left (`lighter_session`). A new reason code needs its words there. A row in `tests/test_body_log.py` for every change.
- **Sleep and weight in the browser** (decided 24 Dec; `frontend/app/log`, `GET /log/day`, `lib/useSend.ts`). The server lists a day's entries (chat's too) with the limits; no kg in supportive mode, so an edit starts
  empty. The kind is never preselected. "Already logged" asks; "Keep it" stands where Save was. No answer: only the same request may go again. An edit onto a taken kind is refused, never a replacement. Removing a night
  names what goes with it (`told_with`). A tab left open overnight loads the new day when it is looked at again. Page tests there fail on any React warning.
- **Energy, stress and broken sleep are logged on the same page, and the newest answer counts** (decided 24 Dec; `PUT /log/feeling/{id}`, `DELETE /log/feeling/{entry id}/{name}`, `FeelingForm`). A second answer is no duplicate and never asked about; only what
  the user changed is sent. Removing one clears it for its whole day, and only when it is still the newest (else 404 and the day is loaded again). An entry that holds more is replaced by a copy without it at the same `recorded_at`, so the copy never
  counts as newer than what was told since. Removing a night keeps a broken-sleep answer given apart from it. A row in `tests/test_body_log.py` for every change.
- **The Progress card shows the server's trend and nothing more** (decided 23 Dec; `frontend/components/ProgressCard.tsx`). `withheld` (supportive mode) is checked first: the waist only, and no card
  without one. Falling or rising is never called good or bad. A weight with no time of day (`unspecified`, as at sign-up) feeds no trend, so the card never says "no weight". Before a readiness card:
  `recovery.readiness()` gives green when nothing was told, so "nothing told" must be told apart from green.
- **The coach note is checked against today's facts and worded by the server** (decided 24 Dec; `routes._coach_note`, `domain/coach_note.py`). One note at most, the first that applies: a referral, a swap for an active pain, today's easier cardio, the last
  finished session (recounted on each load). The first two come from `active_pain` and `pain_referrals`, not from stored advice, so logger pain counts and `ref` is null. Never the model's wording, a reason code or any other stored type. While training is
  blocked: a referral or the session's facts only. No next targets when today is not green: they are today's lighter ones. A row in `tests/test_coach_note.py` for every change.
- **A next target's line is written by the server** (decided 24 Dec; `coach_note.target`, `next.text`, the note's `line`; `CoachNoteCard`). The browser shows it as sent and works out nothing: two dumbbells as the total and per hand, lb with kg,
  a slab never as kg, "on each side" for `plan.PER_SIDE`. The reasons go through `workout_targets.reason_words`: "the weight goes up" is only for exercises with a weight that grows. An unknown note `type` is "Update needed". A row in `tests/test_coach_note.py` and `frontend/tests/coach.test.tsx` for every change.
- **The workout page says what the server says** (decided 24 Dec; `frontend/app/workout`, `ExerciseList`, slice 4a). It shows `GET /workouts/today` in the server's sentences: `next.text`, `next.effort` (reps left; never for a timed exercise), `next.words`, `last_time.text` (completed sets only).
  While training is blocked an open session keeps its names and logged sets, no target. Nobody is asked for one more rep on a tired day or after reaching the top in every set (`reason_words`: wording only, the codes stay). A row in `frontend/tests/workout.test.tsx` for every change.
- **A workout change is saved on the device first, then sent in order** (decided 24 Dec; `frontend/lib/queue.ts`, `localStorage`, one entry per `user_id`, slice 4b). One request at a time, one tab at a time; what is stored under an id never changes: a retry sends the same content, an edit is a new id.
  It leaves the queue only when a page has loaded what the server stored, or the user removes it. A refusal holds back all after it and is shown (`Attention`); a 401 or signing out keeps everything, and only the same person's sign-in sends it. No answer is never a refusal. Any signed-in page sends (`Shell`, `useSync`).
- **Set forms start empty, and a blocked day takes no new set** (decided 24 Dec; `SetForm`, `WorkoutLogger`, `lib/sets.ts`). The coach's target is above the form, never in it. Two dumbbells are typed per hand and stored as the total; a stack's marking is asked. Editing, deleting, finishing and stopping still work while blocked. An edit resends the set's `pain`, or the server would void its report.
  Without signal an open page keeps its targets for the same day only (`useServer` `saved`), and says when it was last checked; a workout may start so, and its hold check comes when it is sent. An end time over 12 hours after the start is asked, never guessed. A row in `frontend/tests/queue.test.ts`, `sets.test.ts` or `logger.test.tsx` for every change.
- **A red pain stops the workout on the device at once** (decided 24 Dec; `StopBox`, `Op.stop`, slice 4c). `GET /workouts/today` sends the rules and the fixed texts in `pain_rules`; the app keeps none of its own and shows nothing without them. The set that tells it carries the server's words (never sent), so every signed-in page
  shows them until it is sent, also after a reload with no signal; then the server's hold does. No new set, swap or start meanwhile. It is never dropped unseen: a refused one asks first. Scores start at 1, because a 0 would end an older pain. The same pain sent again with an edit adds no second hold (`_record_pain`, rules 1.56.0).
- **Only the server says what may replace an exercise** (decided 24 Dec; `SwapPicker`, queue kind `swap`). Offered only where `next.decision` is `swap`, with reason `pain`; the list is asked for each time and needs a signal. The new exercise is logged once the server's copy is loaded. A swapped-in exercise with no plan target gets `next` only when
  pain rules it out (`workout_targets.ruled_out`). Pain on a set takes out its whole movement and a swap keeps the movement, so that exercise never has a swap: it is left out. A row in `sets.test.ts`, `queue.test.ts` or `logger.test.tsx` for every change.
- **Cardio in a workout is typed, never worked out** (decided 24 Dec; `CardioForm`, `CardioList`, `lib/cardio.ts`, slice 4d). Minutes, an optional easy, moderate or hard, and only the details that activity has; never steps or calories. The start offered is now minus the minutes, in the profile's timezone, and an edit keeps the
  exact start unless it is changed. Pain works as on a set, by body part only, and 9/10 stops the workout on the device at once. Cardio already done can be added while training is paused. An edit resends its pain and note. A row in `cardio.test.ts` or `notes.test.tsx` for every change.
- **What the server says to a note is kept until it is read** (decided 24 Dec; `Messages`, `Queue.said`, slice 4d). It comes only in the answer, so it is saved on the device and shown on every signed-in page, also after a reload, until OK. The support message shows once per workout, a red one every time. The app never judges a note itself, and
  never shows its words outside its form. An unread note is said when a refused change with one is removed. A row in `notes.test.tsx` for every change.
- **How hard a workout was is asked when it is finished** (decided 24 Dec; `session_rpe`, slice 4d): 1 to 10, optional, never preselected, not editable after. No safety rule reads it. In a note "shoulder day, 9/10 effort" pauses training, so the note's hint points to this field.
- **Cardio outside a workout has its own page and the same queue** (decided 25 Dec; `/workout/cardio`, `ALONE`, `usePageQueue`, slice 4d-2). It is linked from `/workout` in every state, never from Today itself; Today's card always links to `/workout`. The last 7 days by day, chat's entries too (marked, can be changed); an entry of a workout is read only.
  Starts up to 7 × 24 hours back, checked in the form so an old date never blocks the queue. A pause is said and cardio already done is still taken; `no_safe_exercises` is no pause for cardio. The stop message stays for today's entry only. A page forgets only the sent changes it shows itself, but counts none of the others as waiting.
  The support message is said for each entry, never counted as a workout's one time. `weekly_load` is not shown: a walk told in chat and logged here counts twice. A row in `cardioPage.test.tsx` for every change.
- **Today's workout is kept on the device in one copy** (decided 25 Dec; `lib/copy.ts`, `lib/workoutDay.ts`, `localStorage` key `ironpath.workout`, slice 4e-1). Today, `/workout` and `/workout/cardio` save it through `readDay()`; the last two show it through `useServer`'s `saved`, only when the server gives no answer, with the time it was checked. Same day only for the plan, targets and Start.
  A pause always wins: a red note, a `notice`, a refusal with a blocked code, a blocked dashboard or an unreadable answer drops the copy, and an answer asked for before that is never saved again (`heardOfPause`, the mark with `page: null`). A change leaves the queue only after the copy is saved. Signing in, signing out or an ended sign-in removes it; the queue stays.
  It holds the user's notes (an edit without its note would lose it), never a token. It is checked like an answer when read (`isWorkout`, `isWeek`, `isFinished`). After 4 seconds with no answer it is shown meanwhile ("No answer yet", `SLOW_MS`). A row in `savedDay.test.tsx` for every change.
- **A service worker of our own keeps four pages** (decided 25 Dec; `frontend/public/sw.js`, `lib/keepPages.ts`, slice 4e-2, no package): Today, Workout, Cardio and Sign in with their code, so they reload without signal. It must never touch or keep an API answer or any other page. Network first, the kept page after 3 seconds.
  A set is kept only whole (its `ironpath-pages-done` mark) and only when it is our page, never a Wi-Fi login page; a new version is shown from the next page load; two sets stay. It runs only in the built app; `npm run dev` removes it. Off switch: publish `sw-off.js` under the name `sw.js`. A page added to `PAGES` must hold no user data in its HTML.
  The built-in browser blocks service workers: check them in Chrome. A row in `sw.test.ts` for every change.
- **Chat in the browser lifts a pause, and nothing is recorded twice** (decided 25 Dec; `frontend/app/coach`, `lib/chat.ts`, `ConfirmCard`, Coach slice 1). Text and key stay on the device (`ironpath.chat`, this sign-in only) until the reply is read; "Send again" is always a tap and reuses the key. A `degraded` reply has answered its key: the words go back in the box and get a new one.
  The stream is opened again when cut or silent for 20 seconds (5 more times). Only the server ends a pause: no answer leaves it on screen, and a lost Confirm is never called saved. A red reply drops the saved workout before anything else is read. An unknown card kind can't be confirmed (`KINDS`: add a new one there). Replies are text, never HTML.
  Once a lift is confirmed and no hold is left, an unread "paused" message of a note goes too. A row in `chat.test.tsx` for every change.
- **An old chat message is checked again each time it is read** (decided 29 Dec; `domain/chat_history.py`, `pipeline/chat_read.py`, rules 1.59.0). `GET /coach/history` and a resent key (`_replay`) go through `readable()`: supportive mode hides messages with calories, macros, body weight or loss rates, the user's own too,
  and coach replies with diet wording; paused targets hide coach replies with a calorie or macro figure, calories-only those with a macro. The whole message is hidden, never one sentence, and nothing stored changes, so it returns when the mode ends. Red replies, support and relief texts always stay. The history answer never carries cards or recommendations.
  A body weight stored from a message hides it whatever its words. † Word lists: a row in `tests/test_chat_history.py` for every change.
- **Older messages stand above the present and are words only** (decided 29 Dec; `OlderMessages`). The last 20 come by themselves, grouped by the profile's day; an old warning is no alert and an old card has no button. The page opens at the present, so a pause is in view, and stays in place while more comes in above it, unless something was sent already.
  They are read again on every load of the page; when that fails none stays, because it can't be checked. A reply with `support` takes the earlier turns away at once. A turn is told apart by its key or `event_id`, never by its words. A row in `older.test.tsx` for every change.
- **Sign-up in the browser goes on from the sign-in page** (decided 25 Dec; `app/signin/page.tsx`, `SignUpForm`, slice 1). The emailed code is reused; an unknown email is shown first, so a typing mistake never makes an account. The server decides on age, invite and code; the page reads its refusal texts (`whyNoAccount`: change both together). Nothing of the form is kept on the device.
  A lost answer is neither success nor failure: the way on is a new code and signing in, never the same request again. India time unless the user picks the device's. The consent wording is for testing with made-up people only: real testers need a reviewed privacy notice, and all onboarding stages. A row in `signup.test.tsx` for every change.
- **Setting up the plan starts with the goal** (decided 27 Dec; `/setup`, `GoalForm`, `lib/setup.ts`, onboarding stage 1). Linked from Today's card while no plan is started. Nothing is preselected; a save sends the whole stage, so an answer left out is taken back. An answer this version has no words for shows "Update needed" and no form, or saving would replace it unseen.
  The server alone decides whether the date is after today, in the profile's timezone: the page sets no limit from the device's clock. No answer: the same save may go again (it writes nothing new). Once all five stages are answered the page has no form and points to the coach. A row in `setup.test.tsx` for every change.
- **Step 2 asks for the body and works nothing out** (decided 27 Dec; `BodyStageForm`, onboarding stage 2). Height, weight, when it was taken, the formula for energy needs, an optional waist; no BMI, no figure, no comment. The page's limits are the server's (`BodyStage`: change both together). A missing part is asked for again, never filled in.
  In supportive mode `GET` and `PATCH /profile` leave the weight out and send `weight_hidden`; the box then starts empty. Changing the goal keeps what was typed here. A row in `setup.test.tsx` for every change.
- **Height is typed in cm or in feet and inches, and saved in cm** (decided 28 Dec; `lib/setup.ts`: `readHeight`, `switchHeight`, `openHeight`). The unit is not stored: a height with a decimal that is exactly whole inches (162.6) opens as feet and inches, any other in cm. Changing the unit never changes the height: boxes are filled only when it is exact, never with the nearest inch.
  Whole inches only, 4 ft 0 in to 7 ft 6 in; empty inches are asked for, never read as 0. A row in `setupHeight.test.tsx` for every change.
- **Step 3 asks how someone trains and judges nothing** (decided 28 Dec; `TrainingStageForm`, onboarding stage 3). An empty list at home means "no equipment" to the server, so "None of these" must be ticked. The equipment words are fixed in `lib/setup.ts` (`KIT`, `MACHINES`); a test compares them with `library.EQUIPMENT`: change both together.
  The server adds `dumbbell` to a pair by itself: the form shows the pair only. A word no exercise uses (a kettlebell told in chat) is named and left out, because the server refuses it. Nothing is said about 7 days: the plan explains it. † What each experience level means is for the trainer to review. A row in `setupTraining.test.tsx` for every change.
- **Step 4 never loses an allergy or a rule it doesn't show** (decided 28 Dec; `FoodStageForm`, onboarding stage 4). The save is whole: what is left out of a list is taken off, and a day rule other than vegetarian shows "Update needed". A word typed but not added stops the save. What chat told (`from_chat`) is read-only and never fills in an answer:
  `has_allergies: false` from the server also means "not asked yet" until a diet is saved. `say_it_in_chat` gives a link to the coach. The diets, allergy tiles and who cooks are compared with the backend by tests: change both together. Who cooks, meals and budget can be changed, not cleared. Not here: fasting, cuisine. A row in `setupFood.test.tsx` for every change.
- **A supplement is kept as the label says it, and never commented on** (decided 28 Dec; `SupplementFields`, `addSupplement` in `lib/setup.ts`, step 4). The dose is for each time taken, never rounded; "60,000" is read, "1,5" is asked about. The label name is optional: left empty, what it is becomes the name, and the name is the server's key (one of each).
  The server keeps what it is in lower case, so a change opens with the name as typed. One not finished stops the save. Units and "how often" are compared with `SupplementIn` by a test: change both together. Names told in chat are read-only, and never listed in supportive mode (one could be a diet pill). "None" is never said: the server can't tell it from not answered. A row in `setupSupplements.test.tsx` for every change.
- **Step 5 is read back before it is sent, because it closes all five steps** (decided 28 Dec; `HealthStageForm`, `InjuryFields`, onboarding stage 5). Every health question is asked for by name; what a yes means is said once, at the top, to everyone, and nothing reacts to an answer. Nothing of it is kept on the device. Pregnancy is asked unless step 2 says Male.
  Pain of 9 or 10 can't be added: the text sends the user to the coach. An empty movement list is said as the server reads it: the whole area is left out, except for pain under 4/10, which changes nothing. "Already finished" loads what was stored. What comes next is the server's starting point (the entry below), never worked out from the answers typed, and never promises a plan after a doctor's OK (in pregnancy there is none).
  † The questions are our own words, not the PAR-Q+ text. Questions, body parts, movements and limits are compared with the backend by tests: change both together. No photo or analytics consent is asked until those features exist. A row in `setupHealth.test.tsx` for every change.
- **The starting point shows and starts only what the server says is current** (decided 28 Dec; `StartingPoint`, `ActivityForm`, `PlanWeek`, `lib/plan.ts`, onboarding stage 6, slice 6a). In `/setup` once all five steps are done. It asks how active the day is and, optional, the usual steps (the user's own answer, never a target); left empty takes an earlier answer back.
  Supportive mode is checked before any figure: no question, no figure, the week can start alone. Out of date: no figures, only the questions again. A pause or pregnancy shows no week and no Start. Start sends the ids on screen, and after every send both answers are loaded again; a lost answer may be sent again. An error stands beside the button it belongs to (`at`).
  While a doctor's OK is awaited our own words stand there, because the server's note promises a plan and in pregnancy there is none. Figures are the server's, exact with "≈"; only the bars are placed here. Not drawn from the canvas: the step target and "after 3 weeks of your own logs". † What each activity level means (`ACTIVE`) is for the dietitian.
  `ACTIVE`, `MISSING` and the states are compared with the backend by a test. A row in `startingPoint.test.tsx` for every change.
- **The user's own targets are taken as typed or refused, by the server** (decided 28 Dec; `AdjustForm`, `POST /plan/targets/adjust`, slice 6b). Offered only where the plan can be started, never in supportive mode. The range comes only with a refusal and is shown in the server's words (`ApiError.range`); what was typed stays. Carbs have no box and are never worked out here. Under a medical constraint there is only the calories box.
  Start is hidden while the form is open. Own figures (`suggested` is set) have no Coach tag and say what the coach suggested; "Use the coach's figures" sends those back. A changed activity answer replaces them, and its form says so. Any other refusal closes the form and shows what is current. A row in `adjust.test.tsx` for every change.
- **A target is credited to whoever set it** (decided 28 Dec; `remaining.set_by` in `/nutrition/day` and the dashboard, `targetWords()` in `lib/meal.ts`). `user` while the target's `payload.chosen` holds their figures, `coach` otherwise, also once the coach's figures are put back. Today and Food then say "your own target", with no Coach tag, also to a screen reader.
  A missing or unknown value credits nobody ("today's target"). Chat isn't told yet. Rows in `test_client_unlock.py`, `cards.test.tsx` and `foodLook.test.tsx` for every change.
- **Food and Coach wait until setup is done, but Coach is never locked** (decided 29 Dec; `routes.setup_done`, `SetupFirst`, `needed` in `app/coach/page.tsx`). Done is all five steps answered; the plan need not be started. `GET /me` and `/dashboard` say so, and only a plain `false` holds anything back. The API takes everything: this guides, it protects nothing.
  Coach opens by itself for a hold or any pause (a hold before setup comes only as the safety card, with no `blocked`), a card, a message without a reply, no answer, or `?ask`; else one tap on the health button does. Once open it stays until the page is left. A new link in setup that sends someone to the coach uses `ASK_COACH`. A row in `setupFirst.test.tsx` for every change.
- **One look, from the spec** (27 Dec; `frontend/app/globals.css`, `Provenance.tsx`, step 1 of the brand switch; still Proposed until Chiranjeet signs off). Every colour is a token there, copied from `docs/ui-spec-canvas-2026-12-23.md`; a missing size or colour is asked for, never invented. No shadows. Everyday pages are always light; pages under `app/workout/`
  are always dark (`.night`, in `app/workout/layout.tsx`), whatever the device says. Sindoor (`--stop`) is for a stop or a hold only: a form mistake is bold text. A target has the "Coach" tag, an estimate a dotted line with its ≈, a logged amount bold. Anek Latin is served from `app/fonts/` (the second file is only the ≈); its settings in `app/layout.tsx`
  must be literals, and every page names both files, so `sw.js` keeps them. A row in `look.test.tsx` for every change.
- **The Today screen shows only what the server sends** (decided 27 Dec; `app/page.tsx`, `TodayCard` with `raised`, step 2 of the brand switch). No weight plate, "3/4 this week", "9 instead of 15 sets" or "Undo change" until `GET /dashboard` has them: an empty plate would read as 0 done. Every known state is the same dark card (`.dark`), an unknown one the plain "Update needed" card;
  green is only for what can be done now. The button says "See the exercises", because "Start workout" is on `/workout`. The focus ring is navy on light and yellow on dark and on Sindoor; a disabled button on dark is `#0B1728` (both your change to the spec). A row in `todayLook.test.tsx` for every change.
- **The Food screen's total, bar and words** (decided 27 Dec; `Eaten.tsx`, `RangeBar.tsx`, `NotCounted.tsx`, `MealList`, step 3 of the brand switch). The bar only places the server's figures, on a scale of 135% of the target or wider, so a high day is never cut off; no target shown means no bar. Today uses the same bar (`FoodCard`, which is for Today only). Supportive mode is checked first: two sentences,
  no figure, no Not counted card. It stays "Copy last meal": no meal is chosen for the user. "you set", "assumed" and "not counted" are drawn from `data-how` by CSS, because `copy.test.tsx` reads each row's exact text. A row in `foodLook.test.tsx` for every change.
- **The meal form and Saved meals** (decided 27 Dec; `Back.tsx`, `MealItems`, `MealRows.module.css`, step 4 of the brand switch). Pages opened from another one take `Shell`'s `back`: no tab bar and no Sign out, but the stop box and messages stay. − and + go by `stepped()` in `lib/meal.ts`: 25 for g and ml, 0.5 for a katori, bowl, cup, glass or plate, else 1, never to zero (Remove does that);
  a tap makes the amount the user's own. Typing still works. In supportive mode nothing there speaks of totals or counting. Copying is not offered in the form, because a copy saves at once. `MealForm.module.css` is shared with the workout, body and goal forms: style the food rows in `MealRows.module.css`. A row in `mealLook.test.tsx` for every change.
- **The Coach screen's look** (decided 27 Dec; `app/coach/page.module.css`, `ConfirmCard.module.css`, step 5 of the brand switch). The box to write in is sticky at the foot; `scroll-margin-bottom` keeps what is brought into view above it at its tallest, so raise it when the box grows. A mistake is bold with a "!" mark (`Wrong`), never red. A safety reply stays on Sindoor until the page is left, also after the hold is lifted.
  Never return a scroll call from an effect: in the newest Chrome `scrollIntoView()` gives a promise, and React then breaks the page. Edit, Undo, "Why this answer" and shortcuts are on the canvas but not built: draw none of them. A row in `coachLook.test.tsx` for every change.
- **The training pages' look** (decided 27 Dec; `Training.module.css`, `CardioForm`, `WorkoutLogger`, `SyncMark`, `ActivityIcon`, `Wrong`, step 6a of the brand switch). Styles for `/workout` and `/workout/cardio` go in `Training.module.css`; `MealForm.module.css` and `card.module.css` are the light pages'. The cardio form presets nothing (the canvas draws Run, 30 and Moderate): − and + go by 5
  from 1 to 600, and what is typed is saved as typed. A mistake in the closed details opens them. The save button names the activity, an edit says "Save change". The workout's footer sticks, and gives way to any open form, fieldset or `role="group"`, so it never covers "Save set": a new form there must be one of these. A radio covers its whole tile, unseen: keep its focus ring on the label.
  White (`--segment`) is only for how hard something was. Dumbbell and pin controls come after Chiranjeet's sign-off on their look, with these plain inputs kept as the fallback. A row in `trainingLook.test.tsx` for every change.
- **The tab bar has only pages that exist** (decided 27 Dec; `TabBar`, `Shell`). Today, Food, Train and Coach, on Today, Food and Coach alone. Every other signed-in page takes `Shell`'s `back` and has no bar; Sign out is on Today only. A Progress tab comes with its page, never before. The bar is fixed and 76 px high (`--tab-bar`): `.tabs` ends the page above it,
  `scroll-padding-bottom` stops what is brought into view above it, and Coach's box stands on it. Anything new that sticks to the foot of a page with the bar needs `bottom: var(--tab-bar)`. A row in `tabBar.test.tsx` for every change.
- **A barbell is loaded by tapping plates** (decided 27 Dec; `PlateLoader`, `lib/plates.ts`, design C, step 6b-1 of the brand switch). Nothing counts until a plate or "Just the bar" is tapped, and the coach's weight is never filled in. The total goes into the same `typed.weight` as a typed number, so `readSet` checks and saves both alike.
  Plates stay on after a save, reps don't. An edit, or an exercise last logged in lb, opens as a number; "Use plates" takes a number only when this bar makes it exactly (`platesFor`), never the nearest. At most 7 plates and 80 kg a side: for more, the weight is typed. The bar is remembered per user and exercise, only when a set is saved.
  The line beside the coach compares totals in kg and only informs: none when training is blocked, on a swap, for a warm-up, in lb, or when the sets' weights differ (`coachKg`). Only a barbell has it so far. A row in `plateLoader.test.tsx` for every change.
- **English only** (interface and replies, decided 19 Dec 2026; Hindi is dropped): users may write Hinglish, but S8 check 14 rejects a
  Hinglish or Hindi-script reply, because the other wording checks read English only.
- **`load_kg` is the total weight in kg** in plans, sets and the engine: bar plus plates, both dumbbells
  together, or the pinned stack. How many dumbbells is part of the exercise (`exercises.implement_count`, 1 or
  2), never asked per set; per hand = `load_kg / implement_count`. `exercise_sets.load_unit` is how the equipment is
  marked (kg, lb or slab). A stack with slab numbers only stores `stack_slab` and no `load_kg`: its weight is
  unknown and never guessed, progress is one slab, and slab sets are never compared with kg sets. `training.next_load()` proposes only weights on the equipment's steps (`LOAD_STEPS`).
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
- **No text may offer a food the user is allergic to** (S8 check 15, `app/domain/allergens.py`, every visible
  field). An allergy or intolerance covers its family ("milk" also means paneer and lassi); a food merely avoided
  covers only its own name. "Avoid paneer" passes, "swap rice for paneer" does not. † Word lists: add a case to
  `tests/test_allergens.py` for every change. It cannot see hidden ingredients (cashew in a korma), and foods that
  break a diet pattern (eggs for a vegetarian) are checked only in recommendation payloads.
- **Chat turns:** S0 stores the message before the per-user lock. A retry with the same key never
  records a fact twice: S3 reuses the facts an earlier run stored. Failures send an `error` status
  with `action: resend_same_key`.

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
