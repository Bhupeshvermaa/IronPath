// A meal being written, and the exact request that stores it. No calorie or macro figure is worked out here.
import { localAt, momentOf } from "./day";
import type { CopyRequest, Day, DayFood, Food, FoundFood, Limits, LogMeal, MealItem, MealRequest, Portion } from "./types";

export const SLOTS: [string, string][] = [
  ["breakfast", "Breakfast"], ["lunch", "Lunch"], ["dinner", "Dinner"], ["snack", "Snack"],
  ["pre_workout", "Pre-workout"], ["post_workout", "Post-workout"],
];
export const slotName = (slot: string | null) => SLOTS.find(([k]) => k === slot)?.[1] ?? "Meal";

/** The meal inside a sentence: "your lunch", "your pre-workout meal". */
export const slotWord = (slot: string | null) => {
  const name = slotName(slot).toLowerCase();
  return name.endsWith("workout") ? `${name} meal` : name;
};

export type DraftItem = {
  key: string;
  food_id: string | null; // null: a food the user typed
  name: string; // what the screen shows
  sent_name: string; // a typed food's stored name: in supportive mode the screen may show a stand-in for it
  quantity: string;
  unit: string; // "" when no amount is given (typed foods only)
  assumed: boolean; // still the amount the app filled in
  portion: Portion | null;
  weight_is: string | null;
};
export type Draft = {
  slot: string;
  day: string; // fixed when the form opens, so a meal begun before midnight stays on its day
  tz: string; // the profile's timezone: day and time are read on its clock
  time: string;
  eaten_at: string | null; // an edited meal's own moment, sent back unless the time is changed
  items: DraftItem[];
  note: string;
  kept_note: string | null; // supportive mode: the old note, kept without showing it
  replaces_id: string | null;
  saved_meal_id: string | null;
};

/** Today starts at the time it is now; on an earlier day the time is left empty, because the app can't know it. */
export const newDraft = (day: string, today: string, tz: string, now = new Date()): Draft => ({
  slot: "", day, tz, time: day === today ? localAt(now, tz).time : "", eaten_at: null, items: [], note: "", kept_note: null, replaces_id: null, saved_meal_id: null,
});

export const isSupportive = (day: Day): boolean => !("estimated" in day);

/** An edit starts from what is stored. shown: the same meal's foods from GET /day, whose names are safe to show. */
export function editDraft(meal: LogMeal, shown: DayFood[], foods: FoundFood[], supportive: boolean, tz: string): Draft {
  return {
    slot: SLOTS.some(([k]) => k === meal.meal_slot) ? meal.meal_slot! : "",
    ...localAt(new Date(meal.eaten_at), tz), tz, eaten_at: meal.eaten_at,
    items: meal.items.map((i) => {
      const food = foods.find((f) => f.id === i.food_id);
      return {
        key: i.id, food_id: i.food_id, name: shown.find((s) => s.ref === i.id)?.name ?? "A food you added", sent_name: i.name ?? "",
        quantity: i.quantity === null ? "" : String(i.quantity), unit: i.unit ?? "", assumed: i.amount_is === "assumed",
        portion: food?.portion ?? null, weight_is: food?.weight_is ?? null,
      };
    }),
    note: supportive ? "" : (meal.notes ?? ""), kept_note: supportive ? meal.notes : null,
    replaces_id: meal.id, saved_meal_id: meal.saved_meal_id,
  };
}

export const fromTable = (f: FoundFood): DraftItem => ({
  key: crypto.randomUUID(), food_id: f.id, name: f.name, sent_name: f.name, quantity: String(f.start_with.quantity), unit: f.start_with.unit,
  assumed: true, portion: f.portion, weight_is: f.weight_is,
});
/** A typed food starts with no amount: the app has nothing to base a guess on. */
export const typedFood = (name: string): DraftItem => ({
  key: crypto.randomUUID(), food_id: null, name, sent_name: name, quantity: "", unit: "", assumed: false, portion: null, weight_is: null,
});

/** An amount being typed: a few digits with a point. Letters never get in; a comma does, and is asked about, because leaving it out would make 1,5 into 15. */
export const isAmount = (text: string) => /^[\d.,]{0,7}$/.test(text);
export const withQuantity = (i: DraftItem, quantity: string): DraftItem => ({ ...i, quantity, assumed: false });
/** A table food's new unit brings the app's own amount again; a typed food keeps what was written. */
export function withUnit(i: DraftItem, unit: string): DraftItem {
  if (i.food_id === null) return { ...i, unit, quantity: unit ? i.quantity : "", assumed: false };
  return { ...i, unit, quantity: unit === "portion" ? "1" : String(i.portion?.grams ?? 100), assumed: true };
}

const most = (unit: string, l: Limits) => (unit === "g" || unit === "ml" ? l.max_grams : unit === "portion" ? l.max_portions : l.max_count);

// How much − and + change an amount (your choice, 27 Dec): 25 g or ml, half a katori or the like, else one piece.
const HALVES = /\b(katori|bowl|cup|glass|plate)\b/i;
const stepOf = (i: DraftItem) => (i.unit === "g" || i.unit === "ml" ? 25 : HALVES.test(i.unit === "portion" ? (i.portion?.label ?? "") : i.unit) ? 0.5 : 1);
/** The amount one tap on − or + gives, or null when there is none: nothing at or below zero, over the limit, or without a unit. */
export function stepped(i: DraftItem, by: 1 | -1, limits: Limits): string | null {
  const now = /^\d+(\.\d{1,2})?$/.test(i.quantity.trim()) ? Number(i.quantity) : 0;
  const to = Math.round((now + by * stepOf(i)) * 100) / 100;
  return i.unit && to > 0 && to <= most(i.unit, limits) ? String(to) : null;
}

/** What stops this amount from being saved, or null. */
export function amountProblem(i: DraftItem, limits: Limits): string | null {
  const q = i.quantity.trim();
  if (i.food_id === null && !q && !i.unit) return null;
  if (!q) return "Give an amount.";
  if (!/^\d+(\.\d{1,2})?$/.test(q) || Number(q) <= 0) return "Use a number, like 2 or 1.5.";
  if (!i.unit) return "Choose a unit.";
  if (Number(q) > most(i.unit, limits)) return `At most ${most(i.unit, limits).toLocaleString("en-IN")}.`;
  return null;
}

export function draftProblem(d: Draft, limits: Limits): string | null {
  if (!d.slot) return "Choose which meal this was.";
  if (!d.time) return "Give the time you ate.";
  if (!d.items.length) return "Add at least one food.";
  if (d.items.length > limits.max_items) return `One meal can have at most ${limits.max_items} foods.`;
  return d.items.some((i) => amountProblem(i, limits)) ? "Check the amounts below." : null;
}

/** The foods as the server takes them. An untouched amount stays a guess. */
export const sentItems = (items: DraftItem[]) => items.map((i): MealItem => ({
  ...(i.food_id === null ? { name: i.sent_name } : { food_id: i.food_id }),
  ...(i.quantity.trim() ? { quantity: Number(i.quantity), unit: i.unit } : {}),
  ...(i.assumed ? { assumed: true } : {}),
}));

/** The request with a new id and key. Sending the same one again never stores a second meal; other content needs a new one. */
export function mealRequest(d: Draft): MealRequest {
  const unmoved = d.eaten_at !== null && localAt(new Date(d.eaten_at), d.tz).time === d.time;
  const note = d.kept_note ?? (d.note.trim() ? d.note : null);
  return {
    id: crypto.randomUUID(),
    body: {
      idempotency_key: `meal-${crypto.randomUUID()}`,
      eaten_at: unmoved ? d.eaten_at! : momentOf(d.day, d.time, d.tz).toISOString(),
      meal_slot: d.slot,
      items: sentItems(d.items),
      ...(d.replaces_id ? { replaces_id: d.replaces_id } : {}),
      ...(d.saved_meal_id ? { saved_meal_id: d.saved_meal_id } : {}),
      ...(note !== null ? { notes: note } : {}),
    },
  };
}

/** Like mealRequest: its own id and key, so sending the same one again never copies twice. */
export const copyRequest = (meal_slot: string, now: Date): CopyRequest => ({
  id: crypto.randomUUID(), idempotency_key: `copy-${crypto.randomUUID()}`, eaten_at: now.toISOString(), meal_slot,
});

// ---------- showing what is stored ----------
/** "≈ 1 large egg", "2 × katori (150 ml)", "120 g", or null when no amount was given. ≈: an amount the app filled in. */
export function amountText(f: Pick<DayFood, "quantity" | "unit" | "portion" | "quantity_provenance">): string | null {
  if (f.quantity === null) return null;
  const q = f.quantity.toLocaleString("en-IN", { maximumFractionDigits: 2 });
  const label = f.portion?.label ?? "portion";
  const text = f.unit !== "portion" ? `${q} ${f.unit ?? ""}`.trim() : f.quantity === 1 && f.portion ? label : `${q} × ${label.replace(/^1 /, "")}`;
  return f.quantity_provenance === "user_fact" ? text : `≈ ${text}`;
}

/** Whose target it is, in words. A value this version doesn't know credits nobody. */
export function targetWords(setBy?: string): { coach: boolean; left: string; name: string } {
  if (setBy === "coach") return { coach: true, left: "Left of today's coach target", name: "coach target" };
  if (setBy === "user") return { coach: false, left: "Left of your own target for today", name: "your own target" };
  return { coach: false, left: "Left of today's target", name: "today's target" };
}
/** What today's target can be, as far as this version knows. Anything else shows no figure. */
export const TARGET_STATES = ["all", "calories_only", "paused", "not_started"];

/** A meal's diet and allergy notes, naming each food only as GET /day does: a typed name can hold a figure. */
export function dietNotes(meal: LogMeal | undefined, shown: DayFood[]): string[] {
  return (meal?.diet_notes ?? []).map((n) => {
    const item = meal!.items.find((i) => i.name === n.food);
    const name = shown.find((s) => s.ref === item?.id)?.name ?? "A food you added";
    return name === n.food ? n.text : n.text.replaceAll(n.food, name);
  });
}
