// The words for the onboarding answers of backend/app/api/routes.py (GoalStage, BodyStage, TrainingStage). The labels were approved on 27 and 28 Dec 2026.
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
export type Profile = { onboarding_stage: number; onboarding_stages: number; goal: Goal | null; body: Body | null; training: Training | null };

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

/** The answers typed, or the first thing wrong with them. */
export function readBody({ height, weight, waist, weighed, sex }: { height: string; weight: string; waist: string; weighed: string; sex: string }): BodyAnswers | string {
  const height_cm = readNumber(height, LIMITS.height, "cm", 1);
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
export const toggled = (list: string[], k: string) => (list.includes(k) ? list.filter((x) => x !== k) : [...list, k]);

export const dateWords = (day: string) =>
  new Date(`${day}T12:00:00Z`).toLocaleDateString("en-IN", { timeZone: "UTC", day: "numeric", month: "long", year: "numeric" });
