# Iron Path — proposed design direction (19 Dec 2026)

Status: partly approved on 19 Dec 2026 (see Confirmed); everything under Proposed still awaits Chiranjeet's approval. Canvas: https://claude.ai/artifact/8hvwKV9hp9gYDSHLjxdaha

## Confirmed by Chiranjeet
- The screens are for Iron Path itself.
- Meal photo logging is not in scope now; it will be added later.
- Slim AI and the other reference apps are inspiration only: no copying of UI or branding.
- Built specifically for India.
- Light everyday screens, dark while training.
- English is the only language, in the test version and in production; Hindi is dropped (19 Dec 2026). The coach still understands Hinglish messages and answers in English.
- First release is a test version for 5–10 users, so pricing and payment are not needed yet.
- The long bar on the Today workout card was rejected as underwhelming; a more creative card was asked for.
- Logger weight section: design C, "load it yourself", chosen on 19 Dec 2026 from four options. A 3D bar end; tapping a plate (20, 15, 10, 5, 2.5, 1.25) adds it to both sides, "Take one off" removes the lightest. Now in the Workout logger screen.
- Review points he asked to have worked through on 19 Dec 2026 (backend migration 0015):
  - Weights are stored as the total in kg. Each exercise says whether it uses one or two dumbbells, so the logger never asks; it shows the weight per hand as total / count.
  - The coach suggests only weights the equipment has: 2.5 kg per dumbbell, 5 kg (or 10 lb) per machine slab, 2.5 kg on a bar.
  - Leg curl, standing and machine calf raise, and dumbbell step-up are in the exercise library.
  - Vegetarian excludes eggs; eggetarian allows them.
- Oil or ghee control on the meal sheet, approved on 19 Dec 2026. Not in spec v1.1 yet, so it still needs a spec revision.
- Dumbbell logger: one or two dumbbells is set by the exercise format, never chosen per set (19 Dec 2026). The total is compared with the coach's. Not in spec v1.1 yet, so it still needs a spec revision.
- Machine logger: pin position on a weight stack; stacks marked in lb are shown with their kg value. Stacks marked only with slab numbers are handled too (19 Dec 2026): the app tracks the slab number and never guesses a weight. The coach moves up one slab at a time, and slab sets are not compared with kg sets. Not in spec v1.1 yet, so it still needs a spec revision.
- Fasting (19 Dec 2026): onboarding stage 4 asks "Do you fast?". Yes: the daily food log shows a fasting card on the days they chose. No: fasting never appears. Drawn on the canvas (Food rules, Food log); no backend yet. Not in spec v1.1 yet, so it still needs a spec revision.
- Barbell logger, decided by Claude on 19 Dec 2026 at his request:
  - Bar: 20 kg to start with, 15 kg as the other choice. The app remembers the bar last used for each exercise.
  - Plates: always in pairs, 20 down to 1.25 kg. The big number is the total, bar included, and the total is what is stored.
  - Coach line: compares totals. "Same as coach" and "under coach" in white, "over coach" in haldi. It only informs: it never blocks a set or criticises.
  - Progress: full reps under the coach's weight keep the target where it is. At or over it, the next target steps up from the lightest set lifted.
  - Not in spec v1.1 yet, so it still needs a spec revision.
- "Who cooks" in onboarding stage 4, approved on 19 Dec 2026: "Who cooks most of your meals?" with I do, Family or cook, Mess or tiffin, Mostly order in. Already on the Food rules screen. Not in spec v1.1 yet, so it still needs a spec revision.

## Proposed
- Kept from the earlier IP screens: IP tile, green, navy, five-tab bar with the centre dumbbell button.
- Tabs: Today, Food, Train, Progress, Coach. Profile moves to the top-right button.
- Dropped from the earlier screens, because spec v1.1 puts social features and gym operations out of scope: leaderboard and points, Member View switch, "Assigned by Coach Mike", gym announcements. Streak banner replaced by sessions done this week.
- Signature element: the weight plate. On Today it is seen face-on and each rim section is one session of the week (filled = done, dashed = still to do); Weekly review uses a small version. The logger uses the chosen "load it yourself" design (see Confirmed), with a line comparing the loaded weight to the coach's suggestion. Alternatives for the Today card on the canvas: B weight stack, C chalk marks.
- Value styles: logged = plain number; coach suggestion = haldi "Coach" tag; estimate = "≈" with dotted underline and a range.
- Colours: Limewash #EDF2F2, Gym night #13233A, Iron Path green #2FBF8A, Deep green #0A6B4B, Haldi #F2B233, Sindoor #B3261E (pain and stop only).
- Type: Anek Latin.
- India: English interface, Hinglish accepted in chat and meal entry, katori/roti units, oil or ghee control, eggetarian and Jain options, vegetarian weekdays, fasting days asked as "when, not why", who cooks, 112 on the safety screen.

## Open
- Today workout card: plate is in place; he said everything looked perfect after it was added, but did not name it as the pick.
- Dumbbell (low step-up) and machine (leg curl) loggers are drawn on the canvas in the same 3D style; awaiting his review.
- Bodyweight exercises have no logger version yet.
- Fasting card details, proposed and awaiting his review: three choices (water only, fruit and milk, one meal), no calorie targets and no "missed day" on a fasting day, no timers or streaks, hidden in supportive nutrition mode. The "feeling faint" wording and who should be told to ask a doctor before fasting (pregnancy, diabetes medication) need expert sign-off.
- Pricing and payment method, after the test version.
- Meal numbers on screens are sample values.
