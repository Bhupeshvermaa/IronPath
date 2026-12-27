// Stage 6 of setting up, the starting point: what the server sends, and the words for it. No figure is worked out here.
import type { Range } from "./types";

type Rated<T> = { value: T; ref: string };
export type Figures = { kcal: number; protein_g: number | null; carbs_g: number | null; fat_g: number | null };
export type Targets = Rated<Figures & { rationale: string; suggested: Figures | null }>; // suggested: the coach's own figures, when the user set others
export type Assessment = {
  state: string; estimates: { bmr: Rated<Range> | null; tdee: Rated<Range> | null };
  inputs: { occupation_activity: { value: string } | null; avg_steps: { value: number } | null };
  targets: Targets | null; notes: string[]; started_on: string | null;
};
export type PlanExercise = { exercise_id: string; name: string; sets: number; rep_low: number | null; rep_high: number | null; target_seconds: number | null; per_side: boolean };
export type PlanSession = { id: string; day_of_week: number; name: string; est_minutes: number; exercises: PlanExercise[] };
export type Training = {
  state: string; plan: Rated<{ rationale: string; sessions: PlanSession[] }> | null; left_out: { text: string }[]; notes: string[]; started_on: string | null;
};
export type Start = { assessment: Assessment; training: Training };

export const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
export const ASSESSMENT_STATES = ["not_started", "ready", "clearance_pending", "supportive", "outdated", "started"];
export const TRAINING_STATES = ["not_started", "ready", "outdated", "started", "on_hold", "clearance_pending", "pregnancy", "no_safe_exercises"];

/** How active the day is apart from training, as the server takes it. † The meanings are ours, for the dietitian to review. */
export const ACTIVE: Record<string, [string, string]> = {
  sedentary: ["Mostly sitting", "Like desk work, studying or driving"],
  light: ["On your feet part of the day", "Like teaching, or housework"],
  moderate: ["On your feet most of the day", "Like shop, kitchen or nursing work"],
  heavy: ["Hard physical work", "Like building work or farming"],
};
export const MOST_STEPS = 60_000;

/** What the server can miss, in the words of the steps. */
export const MISSING: Record<string, string> = {
  goal: "your goal", weight_kg: "your weight", height_cm: "your height", sex_for_energy: "the formula for energy needs", training_days: "your training days",
  parq_answers: "the health questions", occupation_activity: "how active your day is", experience_level: "your experience", session_minutes: "the length of a session", training_location: "where you train",
};
const list = new Intl.ListFormat("en-IN", { type: "conjunction" });
export function missingWords(missing: string[]): string {
  const known = missing.filter((m) => Object.hasOwn(MISSING, m)).map((m) => MISSING[m]);
  return `Your plan needs something we don't have${known.length ? `: ${list.format(known)}` : ""}. Tell the coach, then try again.`;
}

/** "8,000" or "8000"; NaN for anything else. */
const wholeNumber = (text: string) => (/^(\d+|\d{1,3}(,\d{2,3})*,\d{3})$/.test(text.trim()) ? Number(text.replaceAll(",", "")) : NaN);

export type PlanAnswers = { occupation_activity: string; avg_steps?: number };
/** What is sent, or what to say. Steps left out take back an earlier answer. */
export function readAnswers(active: string, steps: string): PlanAnswers | string {
  if (!active) return "Please answer: how active is your day?";
  const typed = steps.trim();
  if (!typed) return { occupation_activity: active };
  const n = wholeNumber(typed);
  if (!(n <= MOST_STEPS)) return "Steps: use a whole number up to 60,000, like 8,000. Or leave it empty.";
  return { occupation_activity: active, avg_steps: n };
}

/** The user's own figures as they are sent. Carbs are never sent: they are what is left. */
export type Chosen = { kcal: number; protein_g?: number; fat_g?: number };
export function readChosen(typed: { kcal: string; protein_g: string; fat_g: string }, macros: boolean): Chosen | string {
  const whole = (text: string, most: number) => { const n = wholeNumber(text); return n <= most ? n : null; };
  const kcal = whole(typed.kcal, 20_000), protein_g = whole(typed.protein_g, 2_000), fat_g = whole(typed.fat_g, 2_000); // the most the server reads; the real limits are in its refusal
  if (!kcal) return "Calories: use a whole number, like 1,800.";
  if (!macros) return { kcal };
  if (protein_g === null) return "Protein: use a whole number of grams, like 90.";
  if (fat_g === null) return "Fat: use a whole number of grams, like 50.";
  return { kcal, protein_g, fat_g };
}
/** The coach's own figures, to put them back. */
export const asChosen = ({ kcal, protein_g, fat_g }: Figures): Chosen => ({ kcal, ...(protein_g !== null && { protein_g }), ...(fat_g !== null && { fat_g }) });

/** "3 sets of 10 to 15 reps", "2 sets of 30 seconds on each side" */
export function setsWords(e: PlanExercise): string {
  const each = e.target_seconds !== null ? `${e.target_seconds} seconds` : `${e.rep_low === e.rep_high ? e.rep_low : `${e.rep_low} to ${e.rep_high}`} reps`;
  return `${e.sets} ${e.sets === 1 ? "set" : "sets"} of ${each}${e.per_side ? " on each side" : ""}`;
}

/** Both are current and on screen, so they can be started together; in supportive mode the week alone. */
export const canStart = ({ assessment: a, training: t }: Pick<Start, "assessment" | "training">) =>
  t.state === "ready" && t.plan !== null && (a.state === "supportive" || (a.state === "ready" && a.targets !== null));
