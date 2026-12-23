import { describe, expect, test } from "vitest";
import {
  amountProblem, amountText, dietNotes, type Draft, draftProblem, editDraft, fromTable, mealRequest, newDraft, typedFood, withQuantity, withUnit,
} from "../lib/meal";
import { EGG, found, PANEER, stored } from "./helpers";

const LIMITS = found().limits;
const draft = (over: Partial<Draft> = {}): Draft => ({ ...newDraft(new Date(2026, 11, 23, 13, 5)), slot: "lunch", ...over });
const sent = (d: Draft) => mealRequest(d).body;

describe("amounts", () => {
  test("an untouched prefill is assumed; a changed one is the user's, also when it is the same number again", () => {
    expect(sent(draft({ items: [fromTable(EGG)] })).items).toEqual([{ food_id: "egg", quantity: 1, unit: "portion", assumed: true }]);
    expect(sent(draft({ items: [withQuantity(fromTable(EGG), "3")] })).items).toEqual([{ food_id: "egg", quantity: 3, unit: "portion" }]);
    expect(withQuantity(withQuantity(fromTable(EGG), ""), "1").assumed).toBe(false);
  });
  test("a new unit brings the app's own amount again", () => {
    const grams = withUnit(withQuantity(fromTable(EGG), "3"), "g");
    expect([grams.quantity, grams.assumed]).toEqual(["50", true]);
    expect([withUnit(withQuantity(grams, "80"), "portion").quantity, withUnit(grams, "portion").assumed]).toEqual(["1", true]);
  });
  test("a typed food has no guessed amount, and keeps what was written when its unit changes", () => {
    expect(sent(draft({ items: [typedFood("Dosa")] })).items).toEqual([{ name: "Dosa" }]);
    const dosa = withUnit(withQuantity(typedFood("Dosa"), "2"), "piece");
    expect(sent(draft({ items: [dosa] })).items).toEqual([{ name: "Dosa", quantity: 2, unit: "piece" }]);
  });
  test.each([["", "Give an amount."], ["0", "Use a number"], ["-1", "Use a number"], ["1,5", "Use a number"], ["1.234", "Use a number"], ["1e3", "Use a number"], ["3001", "At most 3,000."]])(
    "paneer %j is refused", (q, said) => expect(amountProblem(withQuantity(fromTable(PANEER), q), LIMITS)).toContain(said));
  test("the largest amounts are the server's, by unit", () => {
    expect(amountProblem(withQuantity(fromTable(PANEER), "3000"), LIMITS)).toBeNull();
    expect(amountProblem(withQuantity(fromTable(EGG), "21"), LIMITS)).toBe("At most 20.");
    const bowls = (q: string) => amountProblem(withUnit(withQuantity(typedFood("Dal"), q), "bowl"), LIMITS);
    expect([bowls("50"), bowls("51")]).toEqual([null, "At most 50."]);
  });
  test("a typed food needs both a number and a unit, or neither", () => {
    expect(amountProblem(typedFood("Dal"), LIMITS)).toBeNull();
    expect(amountProblem(withQuantity(typedFood("Dal"), "2"), LIMITS)).toBe("Choose a unit.");
    expect(amountProblem(withUnit(typedFood("Dal"), "bowl"), LIMITS)).toBe("Give an amount.");
  });
  test.each([
    [{ quantity: 1, unit: "portion", portion: EGG.portion, quantity_provenance: "estimate" }, "≈ 1 large egg"],
    [{ quantity: 2, unit: "portion", portion: EGG.portion, quantity_provenance: "user_fact" }, "2 × large egg"],
    [{ quantity: 1200.5, unit: "g", portion: null, quantity_provenance: "user_fact" }, "1,200.5 g"],
    [{ quantity: 2, unit: "portion", portion: null, quantity_provenance: "new_word" }, "≈ 2 × portion"],
    [{ quantity: null, unit: null, portion: null, quantity_provenance: null }, null],
  ])("shown (%#)", (f, said) => expect(amountText(f)).toBe(said));
});

describe("the request", () => {
  test("every save has its own id and key", () => {
    const d = draft({ items: [fromTable(EGG)] });
    const [a, b] = [mealRequest(d), mealRequest(d)];
    expect(new Set([a.id, b.id, a.body.idempotency_key, b.body.idempotency_key]).size).toBe(4);
  });
  test("a new meal: the time as written, on the day the form was opened; no empty fields", () => {
    const body = sent(draft({ items: [fromTable(EGG)], time: "09:15", note: "  " }));
    expect(new Date(body.eaten_at)).toEqual(new Date(2026, 11, 23, 9, 15));
    expect(Object.keys(body).sort()).toEqual(["eaten_at", "idempotency_key", "items", "meal_slot"]);
  });
  test("what stops a save", () => {
    const egg = fromTable(EGG);
    expect(draftProblem(draft({ slot: "", items: [egg] }), LIMITS)).toContain("which meal");
    expect(draftProblem(draft(), LIMITS)).toContain("at least one food");
    expect(draftProblem(draft({ items: [egg], time: "" }), LIMITS)).toContain("time");
    expect(draftProblem(draft({ items: Array(31).fill(egg) }), LIMITS)).toContain("at most 30");
    expect(draftProblem(draft({ items: [withQuantity(egg, "x")] }), LIMITS)).toContain("amounts");
    expect(draftProblem(draft({ items: [egg] }), LIMITS)).toBeNull();
  });
});

describe("an edit", () => {
  const { log, meal } = stored("m1", [
    { id: "i1", name: EGG.name, food_id: "egg", quantity: 1, unit: "portion", amount_is: "assumed" },
    { id: "i2", name: "500 kcal shake", shown: "a food the user added", quantity: 1, unit: "glass", amount_is: "yours" },
    { id: "i3", name: "Chutney" },
  ], { notes: " ate 900 kcal ", saved_meal_id: "s1", eaten_at: "2026-12-23T07:30:12.345678+00:00",
    diet_notes: [{ kind: "unchecked", food: "500 kcal shake", text: "We can't check every ingredient in 500 kcal shake, so check it for milk." }] });

  test("left alone, it sends back exactly what is stored, over the old meal", () => {
    const body = sent(editDraft(log, meal.foods, [EGG], false));
    expect(body).toMatchObject({ replaces_id: "m1", saved_meal_id: "s1", notes: " ate 900 kcal ", eaten_at: log.eaten_at, meal_slot: "lunch" });
    expect(body.items).toEqual([
      { food_id: "egg", quantity: 1, unit: "portion", assumed: true }, { name: "500 kcal shake", quantity: 1, unit: "glass" }, { name: "Chutney" },
    ]);
    expect(mealRequest(editDraft(log, meal.foods, [EGG], false)).id).not.toBe("m1");
  });
  test("a changed time keeps the meal's day", () => {
    const d = { ...editDraft(log, meal.foods, [EGG], false), time: "08:00" };
    const at = new Date(log.eaten_at);
    expect(new Date(sent(d).eaten_at)).toEqual(new Date(at.getFullYear(), at.getMonth(), at.getDate(), 8, 0));
  });
  test("supportive mode shows no figure the user typed, and loses neither the name nor the note", () => {
    const d = editDraft(log, meal.foods, [EGG], true);
    expect([d.items.map((i) => i.name), d.note]).toEqual([[EGG.name, "a food the user added", "Chutney"], ""]);
    expect(sent(d)).toMatchObject({ notes: " ate 900 kcal ", items: [{}, { name: "500 kcal shake" }, {}] });
    expect(sent({ ...d, kept_note: null }).notes).toBeUndefined();
    expect(dietNotes(log, meal.foods)).toEqual(["We can't check every ingredient in a food the user added, so check it for milk."]);
    expect(dietNotes(log, []).join()).not.toContain("500");
  });
  test("a meal type it doesn't know has to be chosen again", () => {
    expect(editDraft({ ...log, meal_slot: "brunch" }, meal.foods, [], false).slot).toBe("");
  });
});
