# Iron Path UI spec (from design canvas 8hvwKV9hp9gYDSHLjxdaha, 23 Dec 2026)
Status: colours, type and value styles are Proposed until Chiranjeet signs off.
Phone frame 390×844. No shadows anywhere: depth comes from fills and borders.

## 1. Colour roles

### Light, for everyday screens (Today, Food, Progress, Coach)
| Role | Value |
|---|---|
| Background | #EDF2F2 (Limewash) |
| Surface (cards, sections, tab bar, inputs) | #FFFFFF |
| Inset surface (tiles inside a white card, stepper buttons) | #EDF2F2 |
| Elevated (the Today workout card) | dark card: #13233A, inner panel #0B1728, raised #22354F, rules #3B5373, text #FFFFFF, secondary #E3EAF1 |
| Disabled control | fill #F4F7F7, 2px border #D3DDE0, text #52637A |
| Border: control outline (buttons, chips) | 1.5px #B9C6CC |
| Border: focused or main input | 2px #13233A |
| Divider between sections | 1px #C9D4D8 |
| Hairline between rows, bar track | 1px #D3DDE0 |
| Body text | #13233A |
| Muted text | #52637A |
| Primary action | fill #2FBF8A, text #13233A |
| Link, active tab, "done" | #0A6B4B |
| Estimate range band | #7CCFB0 |
| Coach (REC) on light | tag border #8A5A00, tag text #7A4E00; coach card border 2px #D79A1E (Haldi #F2B233 is too light for text on white) |
| Focus ring (both themes) | outline 3px #F2B233, offset 2px |

### Dark, for training (loggers, cardio)
| Role | Value |
|---|---|
| Background | #13233A (Gym night) |
| Inset panel (weight section, minutes panel; darker, not lighter) | #0B1728 |
| Raised control or cell (set cells, stepper buttons, unselected tiles, inputs) | #22354F |
| Border: controls | 1.5px #8FA0B5 |
| Hairline (sticky footer top) | 1px #22354F |
| Body text | #FFFFFF |
| Muted text | #C3CFDD |
| Placeholder | #8FA0B5 |
| Primary action / selected tile | fill #2FBF8A, text #13233A |
| Selected segment (Easy/Moderate/Hard) | fill #FFFFFF, text #13233A |
| Coach (REC) on dark | tag border and text #F2B233; "over coach" #F2B233; "same" and "under" #FFFFFF |
| Pain button | border #FF9A8A, text #FFB4A8 |
| Equipment drawing | metal #A9B8CC #8FA0B5 #C3CFDD #DCE4EC; stack #5B6F89 #4A5E7A #33465F; plate face #2FBF8A, side #0A6B4B, rim #7FDDBB |

### Stop and pain screen
Sindoor #B3261E background (pain and stop only). Text #FFFFFF, divider #E9A19C, 112 button white with text #8C1A14.

## 2. Type, spacing, radii
Font: Anek Latin (Google Fonts, `wdth 75..125`, `wght 400..800`), with Anek Devanagari as fallback, then system-ui.
Base: 16px, line-height 1.35, weight 400.
Large numbers use `font-stretch` (width axis) 112–118%.

| Role | Size / weight / line-height / stretch |
|---|---|
| Logger big number (minutes) | 56 / 800 / 1 / 118% |
| Logger big number (weight) | 46 / 800 / 1 / 118% |
| Food day total | 34 / 700 / 1.1 / 112% |
| Exercise name (logger) | 32 / 700 / 1.05 / 115% |
| Tab page title ("Food") | 28 / 700 / 1.1 |
| Screen title (Log lunch, Log cardio, Coach) | 22 / 700 |
| Card title | 20–22 / 700 |
| Today date header | 19 / 600 |
| Section heading (h2) | 18 / 700 |
| Food item name | 17 / 700 |
| Body | 16 / 400 / 1.35 |
| Secondary line, notes | 15 / 400, muted |
| Meta, helper, tags, "you set" | 14 / 400 (tags 700) |
| Tab label | 13 / 600 |
| Buttons | 16–18 / 700; main action 18–19 / 700 |

Weights: 400 body, 600 labels and tabs, 700 headings, values and buttons, 800 big logger numbers.

Spacing: 20px screen side padding. Header padding 14px 20px 10px (tab pages 18px 20px 12px). Gaps of 8, 10, 12 and 14px (14 between sections, 8 between buttons in a row). Card padding: meal cards 12px 14px, callout cards 14px 16px, full-width white sections 16px 20px.

Sizes: every touch target at least 44px. Inputs 48–52px. Main action button 52px (56px on cardio). Steppers 44px on light, 56px on dark. Tab bar 76px tall, white, 1px #C9D4D8 top border, five columns, 24px line icons. Active tab #0A6B4B, others #52637A. The centre Train button is 60×60, radius 18, #2FBF8A with a navy dumbbell and no label (aria-label "Train"). The tab bar is hidden on training screens.

Radii: 12 for buttons, inputs, chips and tiles (standard). 14 for meal cards and dark steppers. 16 for callout cards (Not counted, coach card, held cards, minutes panel). 10 for small tiles and set cells. 6 for tags. 4 for bars. 18 for the centre tab button. Circle for the avatar.

## 3. Value styles (provenance)
- **FACT** (the user logged it): a plain value, weight 700, no tag. In lists the amount sits on the right, with "you set" in 14px muted after it.
- **REC** (coach suggestion or target): a "Coach" tag. inline-block, border 1.5px solid, radius 6px, padding 1px 8px, 14px/700. Light: border #8A5A00, text #7A4E00. Dark: #F2B233 for both. It sits left of the value (Foundations, loggers) or right-aligned at the end of a row (the food log's "left" line). Coach cards on light: 2px #D79A1E border, radius 16.
- **EST** (estimate): "≈ " inside the underlined span, `border-bottom: 2px dotted #52637A`. An assumed amount in a food list uses `2px dotted #8A5A00`, followed by "assumed" in 14px #7A4E00.
  - Range line: "Likely {low} to {high} kcal", muted. Macro tiles show "{low} to {high} g" in 14px muted. Lows round down and highs round up.
  - Range bar: track 350×14, #D3DDE0, radius 4. Band from low to high in #7CCFB0. Value mark 4px #0A6B4B. Target tick 3×26 #13233A, shown only when a target is shown. Partial total: a 2px dashed #52637A extension, open on the left and 44px long, past the high end.

## 4. Details from the 23 Dec screens (not in docs/design-direction)

### Food log (light)
- Header: "Food" with the date in muted text under it, and a **Log a meal** button (44px, primary) on the right. The content in between scrolls.
- Order from the top: Eaten section, Not counted card, Meals.
- **Eaten** (full-width white section):
  - Label "Eaten today" (an earlier day: "Eaten that day").
  - The total, plus "so far" (700, muted) when part of it is uncounted.
  - The range bar and the range line.
  - Three macro tiles in a grid: #EDF2F2 fill, radius 10, padding 8px 10px; value 20/700 with EST underline, name 14, range 14 muted.
  - A 1px #C9D4D8 divider, then the "left" line: 18/700 text, Coach tag on the right, "Today's target: 1,750 kcal" in 15px muted under it, then one line for each macro.
  - Backend notes, each with a 16px info icon (stroke, muted), 15px muted.
- **Not counted** card: white, 1.5px #B9C6CC border, radius 16, title "Not counted (n)". Each row: name in 700, then "{Slot}. {backend why}" in 14px muted. An outlined 44px button on the right: "Add amounts" for a meal told in chat, "Edit" for a typed food.
- **Meals**: a row of two outlined 48px buttons, **Copy last dinner** and **Saved meals** (the copy button names the slot). Then one card per meal: white, radius 14, padding 12px 14px. Slot in 700 with the time in muted text on the right. A chat meal shows "Told the coach: "…"". Each food row has the name on the left and the amount on the right. Allergy and diet notes sit under the foods, after a 1px #D3DDE0 rule.
- **States** (wording from the backend):
  - Partial: "Up to about X kcal left" and "Up to about X g of protein left".
  - Nothing countable: no total and no "left" line; only the backend note and the Not counted card.
  - Above target: "About 150 kcal above today's target", in body colour, with no warning colour.
  - Medical: the kcal "left" line only, no macro lines; macros eaten are still shown, followed by the medical note.
  - Paused: totals, then "Your food targets are paused." and the review note.
  - An earlier day: totals, then "What's left of your target shows for today only."
  - Supportive: no Eaten section and no Not counted card. A white section reads "Regular meals and snacks matter most." / "I'm not showing any numbers for food right now." Meals show with allergy notes only.

### Log a meal (light)
- Header: back button (44px, radius 12, outlined), "Log lunch", and the time in muted text.
- **Copy last lunch** and **Saved meals** as two 44px outlined buttons.
- "Find a food" label, then a 52px input with a 2px #13233A border and the placeholder "roti, dal, paneer, chole…".
- Item rows on white: name 17/700 with a source line in 14px under it (muted; #7A4E00 when assumed). On the right: − and + buttons (44px, #EDF2F2 fill) around a 76px-wide amount in 700.
- Source lines: "You set this" / "assumed, change it if you know" (≈ amount) / "Your own food: not counted in totals". On a copied meal: "From 21 Dec: you set this" / "From 21 Dec: assumed…".
- Copied banner: white, 1.5px #0A6B4B border, radius 12. Title "Copied from your lunch on Monday, 21 December", then "Amounts we assumed then are still marked ≈ until you change them."
- Footer: **Save as a meal** (outlined) and **Log lunch** (primary, 52px).
- No calorie figure for a single meal.

### Saved meals (light)
- Header: back button and "Saved meals". Subtitle: "Most recently used first. Pick one to log it as lunch."
- Cards: white, radius 14, padding 14. Name 18/700, with "Last used Mon 21 Dec" or "Not used yet" in 14px muted on the right. Foods use the same amount styles as the food log.
- Actions: **Log this** (primary, 44px, fills the width left), **Edit** and **Remove** (outlined). No figures.

### Log cardio (dark, opened from the Train tab only)
- Header: back button (1.5px #8FA0B5), "Log cardio", and the start time as a muted text button.
- Activity grid: 4 columns, gap 8. Tiles are 74px tall, radius 12, with a 26px line icon over a 14/700 label. Unselected: #22354F. Selected: #2FBF8A fill with navy text.
- Minutes panel: #0B1728, radius 16, padding 14px 16px. − and + buttons 56px (radius 14, #22354F, 1.5px #8FA0B5) around the number and "minutes" in muted text. Quick picks: 3 buttons, 44px, radius 12, 1.5px #8FA0B5 border (#2FBF8A when selected).
- "How hard" in 700, then "(optional)" in muted 400. Three segments, 48px, radius 12, 2px #8FA0B5 border; selected is white fill with navy text; tapping it again clears it.
- Details toggle: green 700 text with a chevron. Fields: 14px muted label, then a 48px input (radius 10, #22354F, 1.5px #8FA0B5, 18/700). Only the fields that suit the activity show.
- **Something hurt?** (pain style) and **Add a note** (outlined), 48px each.
- Sticky footer with a 1px #22354F top border: "Save {activity}" (for example "Save run", "Save bike ride"), 56px, radius 14, 19/700.

## 5. Held (do not wire into the live app)
- **Oil or ghee control** (Log a meal): Backend/Spec addition required, because oil and ghee aren't in the food list. Drawn in a 2px dashed #8A5A00 box (radius 12, padding 10px 12px) with a "Held" tag (same style as the light Coach tag), three disabled buttons (Less / Usual / More) and "Not in the app yet: oil and ghee aren't in the food list." Until it's built, totals show the backend's oil note.
- **Fasting card** (Food log): card and medical wording not approved. Drawn in a 2px dashed #8A5A00 card (radius 16) tagged "Held: not in the app yet". It offers three choices: Water only / Fruit and milk / One meal. A fasting day shows "No food targets on a fasting day." and no timers or streaks; the card is hidden in supportive mode. † "Feeling faint or unwell? Stop the fast and eat something." needs a doctor or dietitian's sign-off. † Who is told to ask a doctor first (pregnancy, diabetes medication) needs a doctor's sign-off. Nothing may say "missed".
- **Calorie preview for a single meal**: removed. It would need a Backend/Spec addition.
