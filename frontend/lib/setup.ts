// The words for the onboarding answers of backend/app/api/routes.py (GoalStage, BodyStage). The labels were approved on 27 Dec 2026.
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
export type Profile = { onboarding_stage: number; onboarding_stages: number; goal: Goal | null; body: Body | null };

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

/** False for an answer this version has no words for: saving the form would replace it unseen. */
export const isKnownGoal = (g: Goal) =>
  [g.primary_goal, ...g.secondary_goals].every((k) => Object.hasOwn(GOALS, k)) && g.success.every((k) => Object.hasOwn(SUCCESS, k));

/** Ticks or unticks one. The order ticked is kept, because the server reads it as the order of importance. */
export const toggled = (list: string[], k: string) => (list.includes(k) ? list.filter((x) => x !== k) : [...list, k]);

export const dateWords = (day: string) =>
  new Date(`${day}T12:00:00Z`).toLocaleDateString("en-IN", { timeZone: "UTC", day: "numeric", month: "long", year: "numeric" });
