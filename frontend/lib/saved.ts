// Saved meals: what the server hides, and the exact request that stores one.
import { localAt } from "./day";
import { amountProblem, type DraftItem, sentItems } from "./meal";
import type { FoundFood, Limits, SavedItem, SavedMeal, SavedRequest } from "./types";

export const NAME_MAX = 80;

// What the server puts in place of a name that holds a figure, in supportive mode (backend/app/domain/meals.py: PRIVATE_FOOD,
// PRIVATE_MEAL). It never sends the real name, so a stand-in is never sent back: it would be stored over the real one, which
// is read for allergies and danger.
const HIDDEN_FOOD = "a food the user added";
const HIDDEN_MEAL = "a saved meal";
export const foodHidden = (i: SavedItem) => i.custom && (!i.name || i.name === HIDDEN_FOOD);
export const nameHidden = (m: Pick<SavedMeal, "name">) => m.name === HIDDEN_MEAL;
export const hiddenFoods = (m: SavedMeal) => m.items.filter(foodHidden).length;

/** Its foods to write on with, without the ones whose names are hidden. */
export const savedItems = (m: SavedMeal, foods: FoundFood[]): DraftItem[] => m.items.filter((i) => !foodHidden(i)).map((i) => {
  const food = foods.find((f) => f.id === i.food_id);
  return {
    key: crypto.randomUUID(), food_id: i.food_id, name: i.name ?? "", sent_name: i.name ?? "", quantity: i.quantity === null ? "" : String(i.quantity),
    unit: i.unit ?? "", assumed: i.amount_is === "assumed", portion: food?.portion ?? i.portion, weight_is: food?.weight_is ?? null,
  };
});

export function savedProblem(name: string, items: DraftItem[], limits: Limits): string | null {
  if (!name.trim()) return "Give this meal a name.";
  if (!items.length) return "Add at least one food.";
  if (items.length > limits.max_items) return `One meal can have at most ${limits.max_items} foods.`;
  return items.some((i) => amountProblem(i, limits)) ? "Check the amounts of the foods." : null;
}

/** Like mealRequest: a new id and key, and an edit names the saved meal it replaces. */
export const savedRequest = (name: string, items: DraftItem[], replaces_id: string | null): SavedRequest => ({
  id: crypto.randomUUID(),
  body: { idempotency_key: `saved-${crypto.randomUUID()}`, name: name.trim(), items: sentItems(items), ...(replaces_id ? { replaces_id } : {}) },
});

/** "Last used Mon 21 Dec", on the profile's calendar; with the year when it isn't this one. */
export function lastUsed(at: string | null | undefined, today: string, tz: string): string {
  if (!at) return "Not used yet";
  const { day } = localAt(new Date(at), tz);
  const part = (o: Intl.DateTimeFormatOptions) => new Date(`${day}T12:00:00Z`).toLocaleDateString("en-IN", { timeZone: "UTC", ...o });
  return `Last used ${part({ weekday: "short" })} ${Number(day.slice(8))} ${part({ month: "short" })}${day.slice(0, 4) === today.slice(0, 4) ? "" : ` ${day.slice(0, 4)}`}`;
}
