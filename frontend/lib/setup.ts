// The words for the onboarding answers of backend/app/api/routes.py (GoalStage, BodyStage, TrainingStage, FoodStage, HealthStage). The labels were approved on 27 and 28 Dec 2026.
import { amount, readNumber } from "./body";

export const GOALS: Record<string, string> = {
  fat_loss: "Lose fat",
  recomposition: "Lose fat and build muscle",
  muscle_gain: "Build muscle",
  strength: "Get stronger",
  endurance: "Improve endurance",
  general_fitness: "General fitness",
};
export const SUCCESS: Record<string, string> = {
  smaller_waist: "Smaller waist",
  stronger: "Getting stronger",
  more_energy: "More energy",
  better_fitness: "Better fitness",
  appearance: "How I look",
};
export const MOST_OTHERS = 3; // the server refuses more

export type Goal = { primary_goal: string; secondary_goals: string[]; success: string[]; target_date: string | null };
export type Profile = { onboarding_stage: number; onboarding_stages: number; goal: Goal | null; body: Body | null; training: Training | null; food: Food | null; health: Health | null };

export const WEIGHED: Record<string, string> = { morning_before_food: "Morning, before food", other: "Another time" };
export const SEX: Record<string, string> = { female: "Female", male: "Male", undisclosed: "Prefer not to say" };
/** Only against typing mistakes, before anything is sent: the server has the same limits, and decides. */
const LIMITS: Record<"height" | "weight" | "waist", [number, number]> = { height: [120, 230], weight: [30, 300], waist: [40, 200] };

/** What is saved; any part can be missing. weight_hidden: there is a weight, which supportive mode keeps off the screen. */
export type Body = { height_cm: number | null; weight_kg: number | null; weight_hidden?: boolean; weighed: string | null; sex_for_energy: string | null; waist_cm: number | null };
export type BodyAnswers = { height_cm: number; weight_kg: number; weighed: string; sex_for_energy: string; waist_cm: number | null };

/** False for an answer this version has no words for. */
export const isKnownBody = (b: Body) => (b.sex_for_energy === null || Object.hasOwn(SEX, b.sex_for_energy)) && (b.weighed === null || Object.hasOwn(WEIGHED, b.weighed));
/** When the weight was taken can be missing: the log page has kinds this step does not ask about. */
export const isWhole = (b: Body | null): b is Body => b !== null && b.height_cm !== null && b.sex_for_energy !== null && (b.weight_kg !== null || b.weight_hidden === true);

export type HeightUnit = "cm" | "ft";
export type HeightTyped = { unit: HeightUnit; height: string; feet: string; inches: string };
const INCHES = [48, 90]; // 4 ft 0 in to 7 ft 6 in: the whole inches inside LIMITS.height
const inchesToCm = (n: number) => Math.round(n * 25.4) / 10; // the server stores one decimal
/** Feet and inches only when they are exactly this height, never the nearest. */
export function exactFeet(cm: number): { feet: number; inches: number } | null {
  const n = Math.round(cm / 2.54);
  return inchesToCm(n) === cm ? { feet: Math.floor(n / 12), inches: n % 12 } : null;
}
/** Nothing stores the unit: a height with a decimal that is exactly whole inches opens as feet and inches. */
export function openHeight(cm: number | null): HeightTyped {
  const exact = cm === null ? null : exactFeet(cm);
  return { unit: exact && !Number.isInteger(cm) ? "ft" : "cm", height: cm === null ? "" : String(cm), feet: exact ? String(exact.feet) : "", inches: exact ? String(exact.inches) : "" };
}
/** The height in cm, or what is wrong with it. */
export function readHeight({ unit, height, feet, inches }: HeightTyped): number | string {
  if (unit === "cm") return readNumber(height, LIMITS.height, "cm", 1);
  const [ft, inch] = [feet.trim(), inches.trim()];
  if (/^\d+$/.test(ft) && inch === "") return "Type the inches too, or 0 if there are none.";
  if (!/^\d+$/.test(ft) || !/^\d+$/.test(inch)) return "Use whole feet and inches, like 5 and 4.";
  if (Number(inch) > 11) return "Use 0 to 11 inches.";
  const n = Number(ft) * 12 + Number(inch);
  return n < INCHES[0] || n > INCHES[1] ? "Use 4 ft 0 in to 7 ft 6 in." : inchesToCm(n);
}
/** The other unit's boxes: the same height when it is exact, else empty for feet, and in cm the number that was there. */
export function switchHeight(typed: HeightTyped, unit: HeightUnit): HeightTyped {
  const cm = readHeight(typed);
  if (typeof cm === "string") return { ...typed, unit };
  return unit === "cm" ? { ...typed, unit, height: String(cm) } : { ...openHeight(cm), unit, height: typed.height };
}
export function heightWords(cm: number): string {
  const exact = exactFeet(cm);
  return size(cm, "cm") + (exact ? ` (${exact.feet} ft ${exact.inches} in)` : "");
}

/** The answers typed, or the first thing wrong with them. */
export function readBody({ height, weight, waist, weighed, sex }: { height: HeightTyped; weight: string; waist: string; weighed: string; sex: string }): BodyAnswers | string {
  const height_cm = readHeight(height);
  if (typeof height_cm === "string") return `Height: ${height_cm}`;
  const weight_kg = readNumber(weight, LIMITS.weight, "kg", 2);
  if (typeof weight_kg === "string") return `Weight: ${weight_kg}`;
  if (!Object.hasOwn(WEIGHED, weighed)) return "Choose when you weighed yourself.";
  if (!Object.hasOwn(SEX, sex)) return "Choose a formula, or \"Prefer not to say\".";
  const waist_cm = waist.trim() === "" ? null : readNumber(waist, LIMITS.waist, "cm", 2);
  if (typeof waist_cm === "string") return `Waist: ${waist_cm}`;
  return { height_cm, weight_kg, weighed, sex_for_energy: sex, waist_cm };
}
export const size = (n: number, unit: "cm" | "kg") => `${amount(n)} ${unit}`;

/** † What each level means is for the trainer to review: it decides how many sets a week someone gets. */
export const EXPERIENCE: Record<string, [name: string, means: string]> = {
  beginner: ["Beginner", "New to it, or coming back after a long break"],
  intermediate: ["Intermediate", "Training regularly, and sure of the main lifts"],
  advanced: ["Advanced", "Several years of regular training"],
};
export const PLACES: Record<string, string> = { gym: "Gym", home: "Home", both: "Both" };
/** Home equipment in the exercise library's words (EQUIPMENT in backend/app/domain/library.py; tests/setupTraining.test.tsx compares them). */
export const KIT: Record<string, string> = {
  dumbbells: "A pair of dumbbells",
  dumbbell: "One dumbbell",
  bench: "Bench",
  barbell: "Barbell with plates",
  rack: "Squat rack",
  box: "Low box or step",
  backpack: "Backpack to load",
  band: "Resistance band",
  pull_up_bar: "Pull-up bar",
};
/** Not offered for a home, but the coach may have been told of one: then it is shown, and can be taken off. */
export const MACHINES: Record<string, string> = {
  cable_machine: "Cable machine",
  leg_curl_machine: "Leg curl machine",
  calf_raise_machine: "Calf raise machine",
  leg_press_machine: "Leg press machine",
  chest_press_machine: "Chest press machine",
  shoulder_press_machine: "Shoulder press machine",
  row_machine: "Row machine",
};
export const DAYS = [1, 2, 3, 4, 5, 6, 7];
const MINUTES = [10, 180]; // the server has the same limits, and decides

/** What is saved. Any part can be missing: the coach may have been told where someone trains before this step. */
export type Training = { experience: string | null; training_days: number | null; session_minutes: number | null; training_location: string | null; equipment: string[] };
export type TrainingAnswers = { experience: string; training_days: number; session_minutes: number; training_location: string; equipment: string[] };

export const kitName = (k: string) => KIT[k] ?? MACHINES[k];
/** The equipment as the user would say it. The server adds "one dumbbell" to a pair by itself. other: words no exercise here uses, which the server refuses. */
export function readKit(equipment: string[]): { known: string[]; other: string[] } {
  const said = equipment.filter((k) => !(k === "dumbbell" && equipment.includes("dumbbells")));
  const isKnown = (k: string) => Object.hasOwn(KIT, k) || Object.hasOwn(MACHINES, k);
  return { known: said.filter(isKnown), other: said.filter((k) => !isKnown(k)) };
}
export const isKnownTraining = (t: Training) =>
  (t.experience === null || Object.hasOwn(EXPERIENCE, t.experience)) && (t.training_location === null || Object.hasOwn(PLACES, t.training_location));
/** Answered in this step, not only told to the coach. */
export const isTrainingDone = (p: Profile): p is Profile & { training: TrainingAnswers } =>
  p.onboarding_stage >= 3 && p.training !== null && [p.training.experience, p.training.training_days, p.training.session_minutes, p.training.training_location].every((a) => a !== null);

/** The answers, or the first thing wrong with them. none: "None of these" was ticked, so an empty list is an answer. */
export function readTraining({ experience, days, minutes, place, kit, none }: { experience: string; days: number | null; minutes: string; place: string; kit: string[]; none: boolean }): TrainingAnswers | string {
  if (!Object.hasOwn(EXPERIENCE, experience)) return "Choose how much strength training you have done.";
  if (days === null) return "Choose how many days a week you can train.";
  const n = Number(minutes.trim());
  if (!/^\d+$/.test(minutes.trim())) return "Minutes: Use a whole number, like 45.";
  if (n < MINUTES[0] || n > MINUTES[1]) return `Minutes: Use ${MINUTES[0]} to ${MINUTES[1]}.`;
  if (!Object.hasOwn(PLACES, place)) return "Choose where you will train.";
  if (place !== "gym" && !kit.length && !none) return "Tick what you have at home, or \"None of these\".";
  return { experience, training_days: days, session_minutes: n, training_location: place, equipment: place === "gym" ? [] : kit };
}

/** False for an answer this version has no words for: saving the form would replace it unseen. */
export const isKnownGoal = (g: Goal) =>
  [g.primary_goal, ...g.secondary_goals].every((k) => Object.hasOwn(GOALS, k)) && g.success.every((k) => Object.hasOwn(SUCCESS, k));

/** Ticks or unticks one. The order ticked is kept, because the server reads it as the order of importance. */
export const toggled = <T,>(list: T[], k: T): T[] => (list.includes(k) ? list.filter((x) => x !== k) : [...list, k]);

export const dateWords = (day: string) =>
  new Date(`${day}T12:00:00Z`).toLocaleDateString("en-IN", { timeZone: "UTC", day: "numeric", month: "long", year: "numeric" });

/** The diets of PATTERN_EXCLUDES in backend/app/domain/diet.py; tests/setupFood.test.tsx compares them. */
export const DIETS: Record<string, string> = {
  vegetarian: "Vegetarian",
  eggetarian: "Eggetarian",
  non_vegetarian: "Non-veg",
  pescatarian: "Fish, no meat",
  jain: "Jain",
  vegan: "Vegan",
};
/** Only these diets have something for a vegetarian day to leave out; the server refuses the others. */
export const VEG_DAYS_FOR = ["eggetarian", "non_vegetarian", "pescatarian"];
export const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]; // the server's 1 to 7
/** Each is a word the backend's allergy families know, so "milk" also covers paneer and curd (tests/setupFood.test.tsx checks). */
export const ALLERGENS: Record<string, string> = {
  milk: "Milk",
  peanuts: "Peanuts",
  "tree nuts": "Tree nuts",
  gluten: "Gluten",
  eggs: "Eggs",
  fish: "Fish",
  shellfish: "Shellfish",
  soy: "Soy",
  sesame: "Sesame",
};
export const COOKS: Record<string, string> = { self: "I do", family_or_cook: "Family or cook", mess_or_tiffin: "Mess or tiffin", order_in: "Mostly order in" };
export const BUDGETS: Record<string, string> = { low: "Low", medium: "Medium", high: "High" };
export const MEALS = [1, 2, 3, 4, 5, 6, 7, 8];
/** The chat itself, also before setup is done: for a link that sends the user there to tell something. */
export const ASK_COACH = "/coach?ask=1";
export const IN_CHAT = "Tell the coach about this in chat, so it can help properly. To save the rest here, take that word out first.";

export type DayRule = { pattern: string; weekdays: number[] };
/** dose_amount is for each time taken. product_name is the key: the server keeps one of each. */
export type Supplement = { product_name: string; compound: string; dose_amount: number; dose_unit: string; how_often: string };
/** What is saved. from_chat: what the coach was told, which this step can't take off. */
export type Food = {
  diet_pattern: string | null; allergies: string[]; excluded_foods: string[]; weekday_rules: DayRule[]; who_cooks: string | null; meals_per_day: number | null; food_budget: string | null; supplements: Supplement[];
  from_chat: { diet_patterns: string[]; weekday_rules: DayRule[]; allergies: string[]; excluded_foods: string[]; supplements: { product_name: string }[] };
};
export type FoodAnswers = {
  diet_pattern: string; has_allergies: boolean; allergies: string[]; excluded_foods: string[]; weekday_rules: DayRule[]; who_cooks?: string; meals_per_day?: number; food_budget?: string; supplements: Supplement[];
};
/** Saving the form would lose a day rule or a dose it has no words for, so then there is no form. */
export const isKnownFood = (f: Food) => (f.diet_pattern === null || Object.hasOwn(DIETS, f.diet_pattern)) && (f.who_cooks === null || Object.hasOwn(COOKS, f.who_cooks))
  && (f.food_budget === null || Object.hasOwn(BUDGETS, f.food_budget)) && f.weekday_rules.every((r) => r.pattern === "vegetarian")
  && f.supplements.every((s) => Object.hasOwn(UNITS, s.dose_unit) && Object.hasOwn(HOW_OFTEN, s.how_often))
  && [...f.from_chat.diet_patterns, ...f.from_chat.weekday_rules.map((r) => r.pattern)].every((p) => Object.hasOwn(DIETS, p));
/** Answered in this step: the diet comes from here alone, what the coach was told is in from_chat. */
export const isFoodDone = (p: Profile): p is Profile & { food: Food & { diet_pattern: string } } => p.food !== null && p.food.diet_pattern !== null;

export const dayWords = (days: number[]) => days.map((d) => WEEKDAYS[d - 1].slice(0, 3)).join(", ");
export function fromChat({ from_chat: c }: Food): string[] {
  return [
    ...c.diet_patterns.map((p) => `Diet: ${DIETS[p]}`), ...c.weekday_rules.map((r) => `${DIETS[r.pattern]} on ${dayWords(r.weekdays)}`),
    ...(c.allergies.length ? [`Allergies: ${c.allergies.join(", ")}`] : []), ...(c.excluded_foods.length ? [`You don't eat: ${c.excluded_foods.join(", ")}`] : []),
  ];
}

const FOOD_NAME = /^[a-z][a-z'-]*( [a-z'-]+){0,3}$/; // FoodName in routes.py
const MOST_FOODS = 20;
/** The list with one more food, or why it can't be added. */
export function addFood(foods: string[], typed: string): string[] | string {
  const food = typed.trim().toLowerCase().replace(/\s+/g, " ").replace(/\u2019/g, "'"); // a phone types a curly apostrophe
  if (!FOOD_NAME.test(food) || food.length < 2 || food.length > 40) return "Add one food at a time, in English letters, like kidney beans.";
  if (foods.includes(food)) return foods;
  return foods.length >= MOST_FOODS ? `You can add up to ${MOST_FOODS}. Tell the coach about the others in chat.` : [...foods, food];
}

/** One and many of the units the server takes; tests/setupSupplements.test.tsx compares them and HOW_OFTEN with SupplementIn in routes.py. */
export const UNITS: Record<string, [one: string, many: string]> = {
  g: ["g", "g"], mg: ["mg", "mg"], mcg: ["mcg", "mcg"], IU: ["IU", "IU"], ml: ["ml", "ml"],
  capsule: ["capsule", "capsules"], tablet: ["tablet", "tablets"], scoop: ["scoop", "scoops"], sachet: ["sachet", "sachets"], drop: ["drop", "drops"],
};
export const HOW_OFTEN: Record<string, string> = {
  daily: "Daily", twice_daily: "Twice a day", alternate_days: "Every other day", weekly: "Weekly", fortnightly: "Every two weeks", monthly: "Monthly", as_needed: "When needed",
};
export const MOST_SUPPLEMENTS = 15;
const MOST_DOSE = 100000;
const sameName = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

/** The dose as it was typed, never rounded and never commented on. */
export function supplementWords(s: Supplement): string {
  const dose = s.dose_amount.toLocaleString("en-IN", { maximumFractionDigits: 6 }); // as many as can be typed
  return `${s.product_name}${sameName(s.product_name, s.compound) ? "" : ` (${s.compound})`}: ${dose} ${UNITS[s.dose_unit][s.dose_amount <= 1 ? 0 : 1]}, ${HOW_OFTEN[s.how_often].toLowerCase()}`;
}
/** Names told in chat that have no line in the list. */
export const toldSupplements = (f: Food, taken: Supplement[]) =>
  [...new Set(f.from_chat.supplements.map((s) => s.product_name))].filter((name) => !taken.some((s) => sameName(s.product_name, name)));

/** What is typed. was: the product being changed, null for a new one. */
export type Draft = { was: string | null; what: string; name: string; dose: string; unit: string; often: string };
export const EMPTY: Draft = { was: null, what: "", name: "", dose: "", unit: "", often: "" };
/** The server keeps the kind in lower case, so one with no label name opens with its name as typed. */
export function openDraft(s: Supplement): Draft {
  const own = !sameName(s.product_name, s.compound);
  return { was: s.product_name, what: own ? s.compound : s.product_name, name: own ? s.product_name : "", dose: String(s.dose_amount), unit: s.dose_unit, often: s.how_often };
}

const LABEL_NAME = /^[A-Za-z0-9][A-Za-z0-9 '&+.,()/-]{1,59}$/; // SupplementText in routes.py
const oneSpace = (typed: string) => typed.trim().replace(/\s+/g, " ").replace(/\u2019/g, "'");
/** The list with the supplement typed added or changed, or the first thing wrong with it. */
export function addSupplement(taken: Supplement[], d: Draft): Supplement[] | string {
  const [what, name, dose] = [oneSpace(d.what), oneSpace(d.name), d.dose.trim()];
  if (!what) return "Say what it is, like whey protein.";
  if (!LABEL_NAME.test(what)) return "What it is: use 2 to 60 English letters and numbers, like vitamin D3.";
  if (name && !LABEL_NAME.test(name)) return "Name on the label: use 2 to 60 English letters and numbers, or leave it empty.";
  // "60,000" and "1,00,000" are as printed on a label; "1,5" could be 1.5 or 15, so it is asked about.
  if (!/^(\d+|\d{1,3}(,\d{2,3})*,\d{3})(\.\d{1,6})?$/.test(dose)) return "Dose: use a number, like 5, 2.5 or 60,000.";
  const amount = Number(dose.replaceAll(",", ""));
  if (amount <= 0 || amount > MOST_DOSE) return "Dose: use a number above 0, up to 1,00,000.";
  if (!Object.hasOwn(UNITS, d.unit)) return "Choose the unit of the dose.";
  if (!Object.hasOwn(HOW_OFTEN, d.often)) return "Choose how often you take it.";
  const made = { product_name: name || what, compound: what.toLowerCase(), dose_amount: amount, dose_unit: d.unit, how_often: d.often };
  if (taken.some((s) => s.product_name !== d.was && sameName(s.product_name, made.product_name))) return `${made.product_name} is in your list already. Change it there, or give this one its own label name.`;
  return d.was === null ? [...taken, made] : taken.map((s) => (s.product_name === d.was ? made : s));
}

/** The answers, or the first thing wrong with them. A word typed but not added is asked about: it may be an allergy. */
export function readFood(f: {
  diet: string; vegDays: number[]; has: boolean | null; allergies: string[]; allergy: string; excluded: string[]; other: string;
  cooks: string | null; meals: number | null; budget: string | null; supplements: Supplement[]; draft: Draft | null;
}): FoodAnswers | string {
  const vegDays = VEG_DAYS_FOR.includes(f.diet) ? [...f.vegDays].sort() : [];
  if (!Object.hasOwn(DIETS, f.diet)) return "Choose how you usually eat.";
  if (vegDays.length === 7) return "Vegetarian every day is a diet: choose Vegetarian at the top.";
  if (f.has === null) return "Answer whether you have any food allergies.";
  for (const typed of [f.has ? f.allergy : "", f.other]) if (typed.trim()) return `You typed "${typed.trim()}" but didn't add it. Add it, or clear the box.`;
  if (f.has && !f.allergies.length) return "Choose or add your allergies, or answer No.";
  if (f.draft) return "You started a supplement but didn't finish it. Finish it, or tap Cancel under it.";
  return {
    diet_pattern: f.diet, has_allergies: f.has, allergies: f.has ? f.allergies : [], excluded_foods: f.excluded,
    weekday_rules: vegDays.length ? [{ pattern: "vegetarian", weekdays: vegDays }] : [],
    ...(f.cooks !== null && { who_cooks: f.cooks }), ...(f.meals !== null && { meals_per_day: f.meals }), ...(f.budget !== null && { food_budget: f.budget }),
    supplements: f.supplements,
  };
}

/** † Our own plain words, for the expert review: not the PAR-Q+ text. [what is asked, how the check page names a yes]. The keys are the server's
 *  (PARQ_QUESTIONS in backend/app/domain/health.py; tests/setupHealth.test.tsx compares them, and REGIONS and MOVES). */
export const QUESTIONS: Record<string, [asks: string, short: string]> = {
  heart_condition_or_high_bp: ["Has a doctor ever said you have a heart condition or high blood pressure?", "heart condition or high blood pressure"],
  chest_pain: ["Do you get chest pain, at rest, in daily life or when you are active?", "chest pain"],
  dizziness_or_fainting: ["In the last 12 months, have you fainted, or lost your balance because you were dizzy?", "dizziness or fainting"],
  other_chronic_condition: ["Has a doctor said you have another long-term condition, like diabetes, asthma or a thyroid problem?", "another long-term condition"],
  prescribed_medication: ["Do you take prescribed medicine for a long-term condition?", "prescribed medicine"],
  bone_joint_problem: ["Do you have a bone, joint or muscle problem that exercise could make worse?", "a bone, joint or muscle problem"],
  supervised_activity_only: ["Has a doctor told you to exercise only under medical supervision?", "exercise only under medical supervision"],
};
export const PREGNANT: Record<string, string> = { no: "No", yes: "Yes", unsaid: "Prefer not to say" };
export const REGIONS: Record<string, string> = {
  neck: "Neck", shoulder: "Shoulder", elbow: "Elbow", wrist: "Wrist", hand: "Hand", upper_back: "Upper back", low_back: "Lower back", hip: "Hip", knee: "Knee", ankle: "Ankle", foot: "Foot",
};
/** † The exercise library's movement patterns, in everyday words. */
export const MOVES: Record<string, string> = {
  squat: "Squatting", lunge: "Lunges or step-ups", hinge: "Bending forward or lifting from the floor", horizontal_push: "Push-ups or bench press", vertical_push: "Pressing overhead",
  horizontal_pull: "Rows", vertical_pull: "Pull-ups or pulldowns", carry: "Carrying weights", core: "Core work, like planks", conditioning: "Running or jumping",
  isolation_upper: "Arm exercises, like curls", isolation_lower: "Leg machines, like leg curls",
};
export const STRESS = [1, 2, 3, 4, 5];
export const MOST_INJURIES = 10;
export const SEVERE_FROM = 9; // the server refuses these too (SEVERE_PAIN_FROM)
export const PAIN_CHANGES_FROM = 4; // PAIN_FLAG_FROM: a milder pain changes the plan only by the movements ticked
const SLEEP: [number, number] = [2, 14];
export const isSevere = (score: number | null) => score !== null && score >= SEVERE_FROM;
/** Pain of 0 is no pain, so it is only offered for an injury. */
export const scoresOf = (kind: string) => Array.from({ length: 11 }, (_, i) => i).filter((n) => n > 0 || kind === "injury");
export const SEVERE = "Pain this bad needs a doctor to look at it before you train. Tell the coach about it first. What you answered in this step is not kept when you leave the page. When you fill it in again, leave this pain out: the coach will know about it.";

export type Injury = { region: string; kind: string; provoking_movements: string[]; intensity: number; onset_date?: string };
export type HealthAnswers = { parq: Record<string, boolean>; has_injuries: boolean; injuries: Injury[]; pregnant?: boolean; sleep_typical_hours?: number; stress_typical?: number };
/** Only what the page needs of what is stored: whether a doctor's OK is still waited for. */
export type Health = { needs_doctor_clearance: boolean };

/** "knee pain": what the server keeps one of. */
export const injuryKey = (i: Pick<Injury, "region" | "kind">) => `${REGIONS[i.region].toLowerCase()} ${i.kind}`;
export function injuryWords(i: Injury): string {
  const key = injuryKey(i);
  const moves = i.provoking_movements.map((m) => MOVES[m].toLowerCase());
  return `${key.charAt(0).toUpperCase()}${key.slice(1)}: ${i.intensity}/10${moves.length ? `, brought on by: ${moves.join("; ")}` : ""}`;
}
/** What is typed. was: the one being changed (injuryKey), null for a new one. */
export type InjuryDraft = { was: string | null; region: string; kind: string; score: number | null; moves: string[]; since: string };
export const EMPTY_INJURY: InjuryDraft = { was: null, region: "", kind: "", score: null, moves: [], since: "" };
export const openInjury = (i: Injury): InjuryDraft => ({ was: injuryKey(i), region: i.region, kind: i.kind, score: i.intensity, moves: i.provoking_movements, since: i.onset_date ?? "" });

/** The list with the one typed added or changed, or the first thing wrong with it. The server decides about the date, in the profile's timezone. */
export function addInjury(list: Injury[], d: InjuryDraft): Injury[] | string {
  if (!Object.hasOwn(REGIONS, d.region)) return "Choose where it is.";
  if (!d.kind) return "Choose whether it is pain or an injury.";
  if (d.score === null) return "Choose how bad the pain is now.";
  if (isSevere(d.score)) return SEVERE;
  const made = { region: d.region, kind: d.kind, provoking_movements: Object.keys(MOVES).filter((m) => d.moves.includes(m)), intensity: d.score, ...(d.since && { onset_date: d.since }) };
  if (list.some((i) => injuryKey(i) !== d.was && injuryKey(i) === injuryKey(made))) return `${injuryKey(made).replace(/^./, (c) => c.toUpperCase())} is in your list already. Change it there.`;
  return d.was === null ? [...list, made] : list.map((i) => (injuryKey(i) === d.was ? made : i));
}

/** The answers, or the first question without one. pregnant: null when it isn't asked. */
export function readHealth(h: {
  parq: Record<string, boolean>; pregnant: string | null; has: boolean | null; injuries: Injury[]; draft: InjuryDraft | null; sleep: string; stress: number | null;
}): HealthAnswers | string {
  for (const [k, [asks]] of Object.entries(QUESTIONS)) if (h.parq[k] === undefined) return `Please answer: ${asks}`;
  if (h.pregnant === "") return "Please answer: Are you pregnant?";
  if (h.has === null) return "Please answer: Any injuries or pain now?";
  if (h.has && h.draft) return "You started an injury or pain but didn't finish it. Finish it, or tap Cancel under it.";
  if (h.has && !h.injuries.length) return "Add your injury or pain, or answer No.";
  const sleep = h.sleep.trim() === "" ? null : readNumber(h.sleep, SLEEP, "hours", 2);
  if (typeof sleep === "string") return `Sleep: ${sleep}`;
  return {
    parq: h.parq, has_injuries: h.has, injuries: h.has ? h.injuries : [],
    ...(h.pregnant === "yes" || h.pregnant === "no" ? { pregnant: h.pregnant === "yes" } : {}),
    ...(sleep !== null && { sleep_typical_hours: sleep }), ...(h.stress !== null && { stress_typical: h.stress }),
  };
}
