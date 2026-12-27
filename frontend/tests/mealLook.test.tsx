// The meal form and Saved meals as drawn (docs/ui-spec-canvas-2026-12-23.md, section 4), with the parts the canvas leaves out: typing an amount, the unit, Remove and the note.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import LogPage from "../app/food/log/page";
import SavedPage from "../app/food/saved/page";
import { type DraftItem, stepped } from "../lib/meal";
import { saveSession } from "../lib/session";
import { counted, EGG, found, fresh, PANEER, query, router, server, SESSION, stored } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router, query } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(Object.entries(query).filter((q): q is [string, string] => q[1] !== null)) };
});
fresh();
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-23T07:40:00Z"), toFake: ["Date"] }); // 1:10 pm in India
  saveSession(SESSION);
});
afterEach(() => void vi.useRealTimers());

const DAL = { id: "dal", name: "Moong dal", weight_is: "cooked", portion: { label: "1 katori (150 ml)", grams: 150 }, start_with: { quantity: 1, unit: "portion" } };
const LIMITS = { max_grams: 3000, max_portions: 20, max_count: 50, max_items: 30 };
const SUPPORTIVE = { date: "2026-12-23", meals: [] };
const text = () => document.body.textContent ?? "";
const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
const press = (name: string | RegExp) => fireEvent.click(button(name));
const amount = (name: string) => screen.getByLabelText(`Amount of ${name}`) as HTMLInputElement;
const row = (name: string) => screen.getByLabelText(`Unit for ${name}`).closest("li")!;
const title = () => screen.getByRole("banner").textContent;
const old = stored("m1", [{ id: "i1", name: "Paneer", food_id: "pan", quantity: 120, unit: "g", amount_is: "yours" }, { id: "i2", name: "Sabzi" }], { eaten_at: "2026-12-23T03:00:00+00:00" });

async function open(more: Record<string, unknown> = {}) {
  const spy = server({ "GET /nutrition/foods": found(EGG, PANEER, DAL), "GET /nutrition/day": counted(), "PUT /nutrition/food-logs": { note_effect: null },
    "GET /nutrition/saved-meals": { saved_meals: [] }, "GET /nutrition/food-logs": { meals: [old.log] }, ...more });
  render(<LogPage />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  return spy;
}
async function pick(name: string) {
  fireEvent.change(screen.getByLabelText("Find a food"), { target: { value: name } });
  fireEvent.click(await screen.findByRole("button", { name }));
}
const typeFood = async (name: string) => {
  fireEvent.change(screen.getByLabelText("Find a food"), { target: { value: name } });
  fireEvent.click(await screen.findByRole("button", { name: `Add “${name}” as typed` }));
};
const choose = (slot: string) => fireEvent.click(screen.getByRole("radio", { name: slot }));
const sent = (spy: ReturnType<typeof server>) => spy.mock.calls.filter(([, i]) => i.method === "PUT").map(([, i]) => JSON.parse(i.body as string));

describe("the header", () => {
  test("a back button, a title that follows the meal, and the moment; no switch and no sign out", async () => {
    await open();
    expect(title()).toBe("Log a mealToday, 1:10 pm");
    choose("Lunch");
    expect(title()).toBe("Log lunchToday, 1:10 pm");
    choose("Pre-workout");
    expect(title()).toBe("Log pre-workout mealToday, 1:10 pm");
    fireEvent.change(screen.getByLabelText("Time you ate"), { target: { value: "09:05" } });
    expect(title()).toContain("Today, 9:05 am");
    fireEvent.change(screen.getByLabelText("Time you ate"), { target: { value: "" } });
    expect(title()).toBe("Log pre-workout mealToday");
    expect(screen.getByRole("link", { name: "Back" }).getAttribute("href")).toBe("/food");
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });
  test("an earlier day is named, and back leads to it", async () => {
    query.day = "2026-12-20";
    await open({ "GET /nutrition/day": counted() });
    expect(title()).toBe("Log a meal20 Dec");
    expect(screen.getByRole("link", { name: "Back" }).getAttribute("href")).toBe("/food?day=2026-12-20");
  });
  test("a form left open past midnight never calls its day today", async () => {
    await open();
    vi.setSystemTime(new Date("2026-12-23T18:40:00Z")); // 00:10 on the 24th in India
    choose("Dinner");
    expect(title()).toBe("Log dinnerYesterday, 1:10 pm");
    expect(screen.getByRole("link", { name: "Back" }).getAttribute("href")).toBe("/food?day=2026-12-23");
  });
  test("editing says so; a saved meal leads back to the saved meals", async () => {
    query.edit = "m1";
    await open({ "GET /nutrition/day": counted([old.meal]) });
    expect(title()).toBe("Edit lunchToday, 8:30 am");
    expect(button("Save changes")).toBeTruthy();
    document.body.innerHTML = "";
    [query.edit, query.saved] = [null, "gone"];
    await open();
    expect(screen.getByRole("link", { name: "Back" }).getAttribute("href")).toBe("/food/saved");
  });
  test("a page that can't load still has the way back and Try again", async () => {
    await open({ "GET /nutrition/day": "down" });
    expect(screen.getByRole("link", { name: "Back" }).getAttribute("href")).toBe("/food");
    expect(button("Try again")).toBeTruthy();
  });
});

describe("a food's row", () => {
  test("a guess: ≈ and what to do; one tap makes it the user's own", async () => {
    const spy = await open();
    await pick("Paneer");
    expect(row("Paneer").textContent).toContain("assumed, change it if you know");
    expect(row("Paneer").textContent).toContain("≈");
    expect(within(row("Paneer")).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Less Paneer", "More Paneer", "Remove Paneer"]);
    press("More Paneer");
    expect(amount("Paneer").value).toBe("125");
    expect(row("Paneer").textContent).toContain("You set this");
    expect(row("Paneer").textContent).not.toMatch(/≈|assumed/);
    choose("Lunch");
    press("Log lunch");
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
    expect(sent(spy)[0].items).toEqual([{ food_id: "pan", quantity: 125, unit: "g" }]);
  });
  test("any amount can still be typed, and − stops above zero", async () => {
    await open();
    await pick("Paneer");
    fireEvent.change(amount("Paneer"), { target: { value: "37" } });
    press("Less Paneer");
    expect(amount("Paneer").value).toBe("12");
    expect(button("Less Paneer").disabled).toBe(true);
    press("Remove Paneer");
    expect(screen.queryByRole("list", { name: "Foods in this meal" })).toBeNull();
  });
  test("a katori goes by half, an egg by one, and a new unit is a guess again", async () => {
    await open();
    await pick("Moong dal");
    press("More Moong dal");
    expect(amount("Moong dal").value).toBe("1.5");
    fireEvent.change(screen.getByLabelText("Unit for Moong dal"), { target: { value: "g" } });
    expect([amount("Moong dal").value, row("Moong dal").textContent!.includes("assumed")]).toEqual(["150", true]);
    await pick(EGG.name);
    press(`More ${EGG.name}`);
    expect(amount(EGG.name).value).toBe("2");
  });
  test("the user's own food: not counted, no guess, and no step before it has a unit", async () => {
    await open();
    await typeFood("Sabzi");
    expect(row("Sabzi").textContent).toContain("Your own food: not counted in totals");
    expect(row("Sabzi").textContent).toContain("The amount is optional. Choose a unit to add one.");
    expect(within(row("Sabzi")).getAllByRole("button").map((b) => b.textContent)).toEqual(["Remove"]); // nothing that can't be used yet
    expect(screen.queryByLabelText("Amount of Sabzi")).toBeNull();
    const unit = (value: string) => fireEvent.change(screen.getByLabelText("Unit for Sabzi"), { target: { value } });
    unit("bowl");
    press("More Sabzi");
    expect(amount("Sabzi").value).toBe("0.5");
    unit("");
    expect(screen.queryByLabelText("Amount of Sabzi")).toBeNull();
    unit("bowl");
    expect(amount("Sabzi").value).toBe(""); // taken back, not hidden
  });
  test("an amount takes digits only; a comma stays, to be asked about", async () => {
    await open();
    await pick("Paneer");
    for (const [typed, kept] of [["i have to", "100"], ["15 g", "100"], ["12345678", "100"], ["1.5", "1.5"], ["1,5", "1,5"], ["", ""]]) {
      fireEvent.change(amount("Paneer"), { target: { value: typed } });
      expect(amount("Paneer").value).toBe(kept);
    }
    fireEvent.change(amount("Paneer"), { target: { value: "1,5" } });
    choose("Lunch");
    press("Log lunch");
    expect(row("Paneer").textContent).toContain("Use a number, like 2 or 1.5.");
  });

  const it = (over: Partial<DraftItem>): DraftItem => ({ key: "k", food_id: "f", name: "x", sent_name: "x", quantity: "1", unit: "portion", assumed: true, portion: null, weight_is: null, ...over });
  test.each<[string, Partial<DraftItem>, string | null, string | null]>([
    ["grams", { unit: "g", quantity: "100" }, "75", "125"], ["ml", { unit: "ml", quantity: "25" }, null, "50"], ["the most there can be", { unit: "g", quantity: "2990" }, "2965", null],
    ["a glass", { portion: { label: "1 glass (250 ml)", grams: 250 } }, "0.5", "1.5"], ["a roti", { portion: { label: "1 medium roti, 7 inch", grams: 40 } }, null, "2"],
    ["a typed plate", { food_id: null, unit: "plate", quantity: "0.5" }, null, "1"], ["pieces", { food_id: null, unit: "piece", quantity: "2" }, "1", "3"],
    ["no unit", { food_id: null, unit: "", quantity: "2" }, null, null], ["no number", { unit: "g", quantity: "lots" }, null, "25"], ["decimals", { unit: "cup", quantity: "0.7" }, "0.2", "1.2"],
  ])("steps: %s", (_, over, less, more) => {
    expect([stepped(it(over), -1, LIMITS), stepped(it(over), 1, LIMITS)]).toEqual([less, more]);
  });
});

describe("finding foods", () => {
  const find = (value: string) => fireEvent.change(screen.getByLabelText("Find a food"), { target: { value } });
  const offered = () => within(screen.getByRole("list", { name: "Foods found" })).getAllByRole("button").map((b) => b.textContent);
  const basket = () => within(screen.getByRole("list", { name: "Foods in this meal" })).getAllByRole("listitem").length;
  const MEAL = "2 anda and moong dal";
  const both = { "GET /nutrition/foods": (p: string) => (p.endsWith("q=") ? found(EGG, PANEER, DAL) : { ...found(EGG, DAL), several: true }) };
  test("a whole meal typed at once: each food is tapped in turn, and the search ends with the last", async () => {
    const spy = await open(both);
    find(MEAL);
    expect(await screen.findByText("Tap each food you ate.")).toBeTruthy();
    expect(offered()).toEqual([EGG.name, "Moong dal"]);
    press(EGG.name);
    expect(offered()).toEqual(["Moong dal"]);
    expect(screen.getByRole("status").textContent).toBe(`Added: ${EGG.name}.`);
    expect(screen.getByRole("heading", { name: "In this meal (1)" })).toBeTruthy();
    press("Moong dal");
    expect((screen.getByLabelText("Find a food") as HTMLInputElement).value).toBe("");
    expect(screen.queryByRole("list", { name: "Foods found" })).toBeNull();
    expect(screen.getByRole("heading", { name: "In this meal (2)" })).toBeTruthy();
    press(`More ${EGG.name}`);
    choose("Lunch");
    press("Log lunch");
    await waitFor(() => expect(router.push).toHaveBeenCalled());
    expect(sent(spy)[0].items).toEqual([{ food_id: "egg", quantity: 2, unit: "portion" }, { food_id: "dal", quantity: 1, unit: "portion", assumed: true }]);
  });
  test("it can still be added as typed, which ends the search", async () => {
    await open(both);
    await typeFood(MEAL);
    expect(row(MEAL).textContent).toContain("Your own food");
    expect((screen.getByLabelText("Find a food") as HTMLInputElement).value).toBe("");
  });
  test("other words offer every food again", async () => {
    await open(both);
    find(MEAL);
    await screen.findByText("Tap each food you ate.");
    press(EGG.name);
    find("2 anda with moong dal");
    await waitFor(() => expect(offered()).toEqual([EGG.name, "Moong dal"]));
    expect(screen.getByRole("status").textContent).toBe("Tap each food you ate."); // nothing of these is added yet
    expect(screen.queryByRole("button", { name: "Show all foods" })).toBeNull();
  });
  test("the whole list opens on a tap, stays open for more, and closes", async () => {
    await open();
    expect(screen.queryByRole("list", { name: "Foods found" })).toBeNull();
    press("Show all foods");
    await waitFor(() => expect(offered()).toEqual([EGG.name, "Paneer", "Moong dal"]));
    press("Paneer");
    press("Paneer");
    expect([offered().length, basket()]).toEqual([3, 2]);
    expect(screen.getByRole("status").textContent).toBe("Added: Paneer.");
    expect(screen.queryByRole("button", { name: /as typed/ })).toBeNull();
    press("Close the list");
    expect(screen.queryByRole("list", { name: "Foods found" })).toBeNull();
    expect(button("Show all foods").getAttribute("aria-expanded")).toBe("false");
  });
  test("typing closes the whole list, and one food found ends the search as before", async () => {
    await open();
    press("Show all foods");
    await waitFor(() => expect(offered()).toHaveLength(3));
    await pick("Paneer");
    expect(screen.queryByRole("list", { name: "Foods found" })).toBeNull();
    expect(button("Show all foods")).toBeTruthy();
  });
});

describe("the rest of the form", () => {
  test("Saved meals is offered only before anything is written, for a new meal today", async () => {
    await open();
    const link = () => screen.queryByRole("link", { name: "Saved meals" });
    expect(link()!.getAttribute("href")).toBe("/food/saved");
    fireEvent.change(screen.getByLabelText("Note (optional)"), { target: { value: "at work" } });
    expect(link()).toBeNull();
    fireEvent.change(screen.getByLabelText("Note (optional)"), { target: { value: "" } });
    await pick("Paneer");
    expect(link()).toBeNull();
    expect(screen.queryByRole("button", { name: /Copy/ })).toBeNull(); // copying saves at once, so it stays on the Food page
  });
  test.each([["an earlier day", { day: "2026-12-22" }], ["an edit", { edit: "m1" }]])("no Saved meals on %s", async (_, asked) => {
    Object.assign(query, asked);
    await open({ "GET /nutrition/day": counted([old.meal]) });
    expect(screen.getByLabelText("Find a food")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Saved meals" })).toBeNull();
    expect(text()).not.toContain("total for today updates");
  });
  test("an edit left with no foods still offers no Saved meals", async () => {
    query.edit = "m1";
    await open({ "GET /nutrition/day": counted([old.meal]) });
    press("Remove Paneer");
    press("Remove Sabzi");
    expect(screen.queryByRole("link", { name: "Saved meals" })).toBeNull();
  });
  test("no answer: the way to check stands under Try again, and nothing else can be started", async () => {
    await open({ "PUT /nutrition/food-logs": "down" });
    await pick("Paneer");
    choose("Lunch");
    press("Log lunch");
    expect((await screen.findByRole("link", { name: "Go back and check" })).getAttribute("href")).toBe("/food");
    expect(button("Try again").disabled).toBe(false);
    expect(button("Save as a meal").disabled).toBe(true);
  });
  test("two buttons at the foot; the second names the meal", async () => {
    await open();
    expect(text()).toContain("Your own foods and oil or ghee aren't counted, so the day's total may be higher.");
    expect(text()).toContain("The Food tab's total for today updates when you log this.");
    expect(screen.getAllByRole("button").slice(-2).map((b) => b.textContent)).toEqual(["Save as a meal", "Log meal"]);
    choose("Dinner");
    press("Save as a meal");
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Show all foods", "Save to saved meals", "Not now", "Log dinner"]);
    press("Not now");
    expect(button("Save as a meal")).toBeTruthy();
  });
  test("nothing from the held list, and no figure for one meal", async () => {
    await open();
    await pick("Paneer");
    expect(text()).not.toMatch(/kcal|calorie|protein|Held|Usual/i);
    expect(screen.queryByRole("button", { name: /^(Less|More)$/ })).toBeNull();
  });
  test("supportive mode: nothing about totals or counting, also while searching", async () => {
    await open({ "GET /nutrition/day": SUPPORTIVE });
    fireEvent.change(screen.getByLabelText("Find a food"), { target: { value: "Sabzi" } });
    await screen.findByRole("button", { name: "Add “Sabzi” as typed" });
    expect(text()).not.toMatch(/total|counted/i);
    press("Add “Sabzi” as typed");
    expect(row("Sabzi").textContent).toContain("Your own food");
    expect(text()).not.toMatch(/total|counted/i);
  });
  test("the footer never hides a field, and the shared form styles are left alone", () => {
    const css = readFileSync("components/MealRows.module.css", "utf8");
    expect(css).toMatch(/\.foot \{ position: sticky; bottom: 0;/);
    expect(css).toMatch(/scroll-margin-bottom: 120px/);
    for (const f of ["CardioForm", "SetForm", "BodyForms", "GoalForm"]) expect(readFileSync(`components/${f}.tsx`, "utf8")).not.toContain("MealRows");
  });
});

describe("saved meals", () => {
  const LUNCH = { id: "s1", name: "Usual lunch", last_used_at: null, items: [{ food_id: null, name: "Sabzi", quantity: 1, unit: "bowl", portion: null, amount_is: "yours", custom: true }] };
  async function show(edit: string | null, day: unknown = counted()) {
    query.edit = edit;
    server({ "GET /nutrition/day": day, "GET /nutrition/saved-meals": { saved_meals: [LUNCH] }, "GET /nutrition/foods": found(EGG) });
    render(<SavedPage />);
    await waitFor(() => expect(text()).not.toContain("Loading"));
  }
  test("the list: back to Food, and three ways on for each", async () => {
    await show(null);
    expect(title()).toBe("Saved meals");
    expect(screen.getByRole("link", { name: "Back" }).getAttribute("href")).toBe("/food");
    expect(text()).toContain("Most recently used first. Pick one to log it today.");
    const card = within(screen.getByRole("article", { name: "Usual lunch" }));
    expect([...card.getAllByRole("link"), ...card.getAllByRole("button")].map((b) => b.textContent)).toEqual(["Log this", "Edit", "Remove"]);
    expect(screen.queryByRole("navigation")).toBeNull();
  });
  test("editing one has the same rows and leads back to the list", async () => {
    await show("s1");
    expect(title()).toBe("Edit saved meal");
    expect(screen.getByRole("link", { name: "Back" }).getAttribute("href")).toBe("/food/saved");
    expect(row("Sabzi").textContent).toContain("Your own food: not counted in totals");
    press("More Sabzi");
    expect(amount("Sabzi").value).toBe("1.5");
  });
  test("editing one in supportive mode says nothing about totals", async () => {
    await show("s1", SUPPORTIVE);
    fireEvent.change(screen.getByLabelText("Find a food"), { target: { value: "dosa" } });
    expect(row("Sabzi").textContent).toContain("Your own food");
    expect(text()).not.toMatch(/total|counted/i);
  });
});
