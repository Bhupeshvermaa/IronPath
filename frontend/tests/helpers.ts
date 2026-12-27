import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import type { Coach, CountedDay, CountedFood, Dashboard, DayFood, FoodSearch, LogItem, LogMeal, Progress, Lift, LoggedCardio, LoggedSet, Next, OpenExercise, OpenSession, PainRules, PlannedExercise, Readiness, Today, Workout } from "../lib/types";

export const SESSION = { token: "tok-1", expires_at: "2999-01-01T00:00:00Z" };
export const router = { replace: vi.fn(), push: vi.fn() };
export const query = { edit: null as string | null, day: null as string | null, saved: null as string | null };

export function fresh() {
  beforeEach(() => {
    localStorage.clear();
    router.replace.mockReset();
    router.push.mockReset();
    query.edit = query.day = query.saved = null;
  });
  afterEach(cleanup);
}

/** Answers each request in turn: [status, body], or "down" for no answer. Returns the fetch spy. */
export function api(...answers: ([number, unknown?] | "down")[]) {
  const spy = vi.fn(async (_url: string, _init: RequestInit) => {
    const next = answers.shift();
    if (!next) throw new Error("an unexpected request");
    if (next === "down") throw new TypeError("Failed to fetch");
    return new Response(next[0] === 204 ? null : JSON.stringify(next[1] ?? {}), { status: next[0] });
  });
  vi.stubGlobal("fetch", spy);
  return spy;
}

export const today = (over: Partial<Today> = {}): Today => ({
  state: "ready", blocked: null, notes: [], open_session: null,
  planned: { ref: "p", name: "Full body B", est_minutes: 38, exercise_count: 5 }, ...over,
});

const r = (value: number, low: number, high: number) => ({ value, low, high });
export const food = (over: Partial<CountedFood> = {}): CountedFood => ({
  state: "logged", meals_logged: 1, uncounted_count: 0, target_state: "all", notes: [],
  estimated: { partial: false, kcal: r(321, 288, 354), protein_g: r(21, 19, 24), carbs_g: r(4, 3, 4), fat_g: r(25, 22, 28) },
  remaining: {
    set_by: "coach", kcal: { target: 1850, text: "About 1,529 kcal left" }, protein_g: { target: 85, text: "About 64 g of protein left" },
    carbs_g: { target: 265, text: "About 261 g of carbs left" }, fat_g: { target: 50, text: "About 25 g of fat left" },
  },
  ...over,
});

export const weight = (over: Partial<Progress["weight"]> = {}): Progress["weight"] => ({
  state: "ok", series: "morning_fasted", trend: { value: -0.62, unit: "%/week", as_of: "2026-12-22" },
  readings: 9, readings_needed: 4, days_covered: 18, days_needed: 10, ...over,
});
export const WAIST = { value: 88, unit: "cm", as_of: "2026-12-19" };

/** told: only what was told, such as { sleep_hours: 7.5 }. */
export const ready = (told: Record<string, number | boolean> = {}, over: Partial<Readiness> = {}): Readiness => ({
  state: "ready", estimate: { value: { level: "green", reasons: [] } }, lighter_session: false, ...over,
  told: Object.fromEntries(["sleep_hours", "sleep_quality", "sleep_fragmented", "energy", "stress", "max_soreness"]
    .map((k) => [k, k in told ? { value: told[k], ref: "r" } : null])) as Readiness["told"],
});

export const coach = (over: Partial<NonNullable<Coach["note"]>> = {}): Coach => ({
  state: "ready", note: { type: "session", lines: ["You finished 12 sets on Tuesday, 22 December."], next: [], ...over },
});

export const board = (cards: Partial<Dashboard["cards"]> = {}): Dashboard => ({
  local_date: "2026-12-23", cards: { safety: null, readiness: ready({ sleep_hours: 7.5 }), today: today(), coach_note: { state: "empty", note: null }, food: food(), progress: { weight: weight(), waist: WAIST }, ...cards },
});

// ---------- today's workout ----------
export const next = (over: Partial<Next> = {}): Next => ({
  decision: "progress", text: "17.5 kg, 3 sets of 8 to 12 reps", words: ["You reached the top of the range, so the weight goes up a step."],
  effort: "Stop each set with about 2 reps left in you.", ...over,
});
export const lift = (name: string, over: Partial<Lift> = {}): Lift =>
  ({ name, load_type: "external", load_mode: "dumbbell", implement_count: 1, per_side: false, ...over });
export const logged = (id: string, over: Partial<LoggedSet> = {}): LoggedSet => ({
  id, set_index: 1, is_warmup: false, load: 16, load_unit: "kg", stack_slab: null, load_kg: 16, reps: 12, duration_seconds: null, rir: null, ...over });
export const planned = (name: string, over: Partial<PlannedExercise> = {}): PlannedExercise => ({
  ...lift(name), plan_exercise_id: name, rest_seconds: 90, next: next(), last_time: { text: "Last time, Monday 21 December: 16 kg for 12, 12 and 12 reps." }, ...over,
});
export const opened = (name: string, sets: number, over: Partial<OpenExercise> = {}): OpenExercise => {
  const p = planned(name);
  return { id: name, exercise: lift(name), target: { rest_seconds: 90 }, next: p.next, last_time: p.last_time, sets: Array.from({ length: sets }, (_, i) => logged(`${name}-${i + 1}`, { set_index: i + 1 })), ...over };
};
export const session = (...exercises: OpenExercise[]): OpenSession => ({ id: "s1", started_at: new Date(Date.now() - 600_000).toISOString(), exercises });
export const walked = (id: string, over: Partial<LoggedCardio> = {}): LoggedCardio => ({
  id, modality: "walk", started_at: new Date(Date.now() - 1_200_000).toISOString(), duration_min: 20, distance_km: null, incline_pct: null, speed_kmh: null, intensity: null, notes: null, pain: null, ...over,
});
export const RULES: PainRules = {
  flag_from: 4, flag_qualities: ["sharp", "joint"], severe_from: 9, red_regions: ["chest", "head"], regions: ["neck", "shoulder", "low_back", "knee", "chest", "head"],
  sided: ["shoulder", "knee"], stop_text: "Stop this workout now, says the server.", relief_text: "While it settles, says the server.", emergency_number: "112",
};
export const workout = (over: Partial<Workout> = {}): Workout => ({
  local_date: "2026-12-23", state: "ready", blocked: null, notes: [], open_session: null, today_sessions: [], pain_rules: RULES,
  planned: { plan_session_id: "ps", name: "Full body B", est_minutes: 38, exercises: [planned("Goblet squat"), planned("Plank", {
    next: next({ text: "2 sets of 20 seconds", words: [], effort: null }), last_time: null, rest_seconds: 60 })] }, ...over,
});

// ---------- meals ----------
export const EGG = { id: "egg", name: "Egg, whole, boiled", weight_is: "cooked", portion: { label: "1 large egg", grams: 50 }, start_with: { quantity: 1, unit: "portion" } };
export const PANEER = { id: "pan", name: "Paneer", weight_is: "as sold", portion: null, start_with: { quantity: 100, unit: "g" } };
export const found = (...foods: FoodSearch["foods"]): FoodSearch => ({
  foods, custom_units: ["g", "ml", "piece", "bowl"], limits: { max_grams: 3000, max_portions: 20, max_count: 50, max_items: 30 },
});

type Item = Partial<LogItem> & Pick<LogItem, "id" | "name"> & { shown?: string; portion?: DayFood["portion"] };
/** One stored meal as both endpoints give it. shown: the name GET /day puts in place of a typed one. */
export function stored(id: string, items: Item[], over: Partial<LogMeal> & { text?: string | null } = {}) {
  const { text = null, ...rest } = over;
  const full = items.map(({ shown: _s, portion: _p, ...i }) => ({ food_id: null, quantity: null, unit: null, amount_is: null, custom: !i.food_id, ...i }));
  const log: LogMeal = { id, eaten_at: "2026-12-23T07:30:00+00:00", meal_slot: "lunch", items: full, saved_meal_id: null, notes: null, diet_notes: [], ...rest };
  const meal = {
    ref: id, eaten_at: log.eaten_at, meal_slot: log.meal_slot, text,
    foods: full.map((i, n) => ({
      ref: i.id, name: items[n].shown ?? i.name!, quantity: i.quantity, unit: i.unit, portion: items[n].portion ?? null,
      quantity_provenance: i.amount_is === "yours" ? "user_fact" : i.amount_is && "estimate",
    })),
  };
  return { log, meal };
}
export const counted = (meals: CountedDay["meals"] = [], over: Partial<CountedDay> = {}): CountedDay => {
  const f = food();
  return { date: "2026-12-23", meals, estimated: f.estimated, uncounted: [], target_state: "all", remaining: f.remaining, notes: [], ...over };
};

/** Answers by path, for pages that ask several things at once. A function answers each call in turn. Returns the fetch spy. */
export function server(given: Record<string, unknown>) {
  const answers: Record<string, unknown> = { "GET /me": { user_id: "u1", timezone: "Asia/Kolkata" }, "GET /workouts/cardio": { entries: [] }, ...given };
  const spy = vi.fn(async (url: string, init: RequestInit) => {
    const path = decodeURIComponent(url.split("/api/v1")[1]);
    const key = Object.keys(answers).filter((k) => `${init.method} ${path}`.startsWith(k)).sort((a, b) => b.length - a.length)[0];
    if (!key) throw new Error(`an unexpected request: ${init.method} ${path}`);
    let got = answers[key];
    if (typeof got === "function") got = await got(path);
    if (got === "down") throw new TypeError("Failed to fetch");
    const [status, body] = Array.isArray(got) ? got : [200, got];
    return new Response(status === 204 ? null : JSON.stringify(body), { status });
  });
  vi.stubGlobal("fetch", spy);
  return spy;
}

/** The starting point as the dev server sent it for a made-up person, 28 Dec 2026. */
export const assessment = (over: object = {}) => ({
  state: "ready", started_on: null, notes: [], based_on: [], inputs: { occupation_activity: { value: "sedentary", kind: "FACT", ref: "o" }, avg_steps: null },
  estimates: { bmr: { value: { value: 1444, low: 1299, high: 1588, unit: "kcal/day", method: "mifflin_st_jeor" }, kind: "EST", ref: "b" }, tdee: { value: { value: 1841, low: 1565, high: 2117, unit: "kcal/day", method: "tdee_formula" }, kind: "EST", ref: "t" } },
  targets: { value: { kcal: 1850, protein_g: 85, fat_g: 50, carbs_g: 265, floor_applied: false, status: "proposed", suggested: null, rationale: "Based on your estimated daily energy use of about 1841 kcal (between 1565 and 2117) and your goal. Protein is 1.4 g per kg of 60 kg." }, kind: "REC", ref: "targets-1" },
  ...over,
});
export const NO_FIGURES = { estimates: { bmr: null, tdee: null }, targets: null };
const inWeek = (name: string, over: object = {}) => ({ exercise_id: name, name, sets: 3, rep_low: 10, rep_high: 15, target_seconds: null, per_side: false, target_rir: 3, rest_seconds: 60, load_kg: null, substitutes: [], ...over });
export const training = (over: object = {}) => ({
  state: "ready", started_on: null, left_out: [], notes: [], based_on: [],
  plan: { kind: "REC", ref: "plan-1", value: { status: "proposed", split_type: "full_body", weekly_sets: {}, rationale: "Full body, 3 days a week, up to 38 minutes a session. Built from your goal, experience, time, equipment and any pain you told us about.",
    sessions: [
      { id: "s1", day_of_week: 1, name: "Full body A", est_minutes: 35, exercises: [inWeek("Goblet squat"), inWeek("Side plank", { sets: 2, rep_low: null, rep_high: null, target_seconds: 30, per_side: true })] },
      { id: "s2", day_of_week: 3, name: "Full body B", est_minutes: 38, exercises: [inWeek("Dead bug", { sets: 1, rep_low: 8, rep_high: 8, per_side: true })] },
      { id: "s3", day_of_week: 7, name: "Full body C", est_minutes: 31, exercises: [inWeek("Leg press (weight stack)")] },
    ] } },
  ...over,
});
/** A state with no week in it. */
export const noWeek = (state: string, over: object = {}) => training({ state, plan: null, ...over });
