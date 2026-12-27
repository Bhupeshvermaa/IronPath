import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import LogPage from "../app/food/log/page";
import FoodPage from "../app/food/page";
import SavedPage from "../app/food/saved/page";
import { lastUsed } from "../lib/saved";
import { saveSession } from "../lib/session";
import type { SavedItem, SavedMeal } from "../lib/types";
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

const DAY = "GET /nutrition/day", SAVED = "GET /nutrition/saved-meals", FOODS = "GET /nutrition/foods", PUT = "PUT /nutrition/saved-meals/", LOG = "PUT /nutrition/food-logs/", DEL = "DELETE /nutrition/saved-meals/";
const SUPPORTIVE = { date: "2026-12-23", meals: [] };
const FIGURES = /kcal|calorie|protein|carbs|\bfat\b/i;
const SAVE = /^(Log (?!a meal)|Save changes$|Try again$)/; // its words follow the meal chosen
const text = () => document.body.textContent ?? "";
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const button = (name: string | RegExp) => screen.queryByRole("button", { name }) as HTMLButtonElement | null;
const card = (name: string) => within(screen.getByRole("article", { name }));
const puts = (spy: ReturnType<typeof server>, path = "saved-meals") => spy.mock.calls.filter(([u, i]) => i.method === "PUT" && u.includes(path))
  .map(([u, i]) => ({ id: u.split("/").pop(), ...JSON.parse(i.body as string) }));
const refuse = (status: number, code: string) => [status, { detail: { code, message: "raw server text" } }];

const item = (over: Partial<SavedItem>): SavedItem => ({ food_id: null, name: "Poha", quantity: null, unit: null, portion: null, amount_is: null, custom: !over.food_id, ...over });
const paneer = item({ food_id: "pan", name: "Paneer", quantity: 100, unit: "g", amount_is: "assumed" });
const egg = item({ food_id: "egg", name: EGG.name, quantity: 2, unit: "portion", portion: EGG.portion, amount_is: "yours" });
const sabzi = item({ name: "Mixed veg sabzi", quantity: 1, unit: "bowl", amount_is: "yours" });
const LUNCH: SavedMeal = { id: "s1", name: "Usual lunch", items: [egg, paneer, sabzi, item({})], last_used_at: "2026-12-20T19:00:00+00:00" };
const GYM: SavedMeal = { id: "s2", name: "After the gym", items: [egg], last_used_at: null };
const HIDDEN: SavedMeal = { id: "s3", name: "Shake night", items: [item({ name: "a food the user added", quantity: 1, unit: "glass", amount_is: "yours" }), egg], last_used_at: null };
const effect = (level: string, over = {}) => ({ level, text: null, support: null, hint: null, ...over });
const ok = (over = {}) => ({ ...LUNCH, note_effect: null, ...over });

async function list(meals: SavedMeal[] = [LUNCH, GYM], more: Record<string, unknown> = {}) {
  const spy = server({ [DAY]: counted(), [SAVED]: { saved_meals: meals }, ...more });
  render(<SavedPage />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  return spy;
}
async function edit(more: Record<string, unknown> = {}, meals = [LUNCH]) {
  query.edit = meals[0].id;
  const spy = server({ [DAY]: counted(), [SAVED]: { saved_meals: meals }, [FOODS]: found(EGG, PANEER), [PUT]: ok(), ...more });
  render(<SavedPage />);
  await screen.findByRole("heading", { name: "Edit saved meal" });
  await waitFor(() => expect(text()).not.toContain("Loading"));
  return spy;
}
async function log(more: Record<string, unknown> = {}, meals = [LUNCH]) {
  const spy = server({ [DAY]: counted(), [SAVED]: { saved_meals: meals }, [FOODS]: found(EGG, PANEER), [LOG]: { note_effect: null }, [PUT]: ok(), ...more });
  render(<LogPage />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  return spy;
}
const lunchSlot = () => fireEvent.click(screen.getByRole("radio", { name: "Lunch" }));
const nameIt = (name: string) => {
  press("Save as a meal");
  fireEvent.change(screen.getByLabelText("Name for this meal"), { target: { value: name } });
  press("Save to saved meals");
};

describe("the list", () => {
  test("keeps the server's order, says when each was last used, and marks how each amount is known", async () => {
    await list();
    expect(screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"))).toEqual(["Usual lunch", "After the gym"]);
    expect(card("Usual lunch").getAllByRole("listitem").map((l) => l.textContent)).toEqual([
      `${EGG.name}2 × large egg`, "Paneer≈ 100 g assumed", "Mixed veg sabzi1 bowl not counted", "Pohano amount given, not counted"]);
    expect(card("Usual lunch").getByText("Last used Mon 21 Dec")).toBeTruthy(); // half past midnight in India
    expect(card("After the gym").getByText("Not used yet")).toBeTruthy();
    expect(card("Usual lunch").getByRole("link", { name: "Log this" }).getAttribute("href")).toBe("/food/log?saved=s1");
    expect(card("Usual lunch").getByRole("link", { name: "Edit" }).getAttribute("href")).toBe("/food/saved?edit=s1");
    expect(text()).not.toMatch(FIGURES);
  });
  test("a year that isn't this one is named", () => {
    expect(lastUsed("2025-12-21T07:00:00Z", "2026-01-02", "Asia/Kolkata")).toBe("Last used Sun 21 Dec 2025");
  });
  test("empty, and an answer it can't read", async () => {
    await list([]);
    expect(text()).toContain("You have no saved meals yet.");
    expect(text()).not.toContain("Most recently used first");
    document.body.innerHTML = "";
    server({ [DAY]: counted(), [SAVED]: { saved_meals: [{ id: "x" }] } });
    render(<SavedPage />);
    await screen.findByText(/can't read the answer/);
  });
  test("the button is on today's Food page only", async () => {
    server({ [DAY]: (p: string) => counted([], p.includes("22") ? { date: "2026-12-22", target_state: "not_today", remaining: null } : {}), "GET /nutrition/food-logs": { meals: [] } });
    const { unmount } = render(<FoodPage />);
    expect((await screen.findByRole("link", { name: "Saved meals" })).getAttribute("href")).toBe("/food/saved");
    unmount();
    query.day = "2026-12-22";
    render(<FoodPage />);
    await screen.findByText("Yesterday");
    expect(screen.queryByRole("link", { name: "Saved meals" })).toBeNull();
  });
  test("removing asks first, with Keep it where Remove was, then loads the list again", async () => {
    let gone = false;
    const spy = await list([LUNCH], { [SAVED]: () => ({ saved_meals: gone ? [] : [LUNCH] }), [DEL]: () => { gone = true; return [204]; } });
    press("Remove");
    expect(screen.getAllByRole("button").slice(-2).map((b) => b.textContent)).toEqual(["Keep it", "Yes, remove"]);
    press("Keep it");
    expect(spy.mock.calls.some(([, i]) => i.method === "DELETE")).toBe(false);
    press("Remove");
    act(() => { const b = button("Yes, remove")!; b.click(); b.click(); });
    await screen.findByText(/no saved meals yet/);
    expect(spy.mock.calls.filter(([, i]) => i.method === "DELETE").map(([u]) => u.split("/").pop())).toEqual(["s1"]);
  });
  test("a remove that didn't go through says so; one already gone is fine", async () => {
    const answers: unknown[] = ["down", [404, { detail: "Not Found" }]];
    await list([LUNCH], { [DEL]: () => answers.shift() });
    press("Remove");
    press("Yes, remove");
    await screen.findByText(/couldn't remove this saved meal/);
    press("Remove");
    press("Yes, remove");
    await waitFor(() => expect(button("Yes, remove")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("supportive mode", () => {
  test("hidden names: no editing, no talk of counting, logging and removing stay", async () => {
    await list([HIDDEN, { ...GYM, name: "a saved meal" }, LUNCH], { [DAY]: SUPPORTIVE });
    for (const name of ["Shake night", "A saved meal"]) {
      expect(card(name).queryByRole("link", { name: "Edit" })).toBeNull();
      expect(card(name).getByRole("link", { name: "Log this" })).toBeTruthy();
      expect(card(name).getByRole("button", { name: "Remove" })).toBeTruthy();
      expect(card(name).getByText(/hidden right now/)).toBeTruthy();
    }
    expect(card("Usual lunch").getByRole("link", { name: "Edit" })).toBeTruthy();
    expect(text()).not.toMatch(/not counted|the user added/);
    expect(text()).not.toMatch(FIGURES);
  });
  test("an address that opens a hidden one for editing shows no form", async () => {
    await edit({}, [HIDDEN]);
    expect(text()).toContain("hidden right now, so it can't be edited");
    expect(button("Save changes")).toBeNull();
  });
  test("logging leaves the hidden food out, says so, and never sends the stand-in", async () => {
    query.saved = "s3";
    const spy = await log({ [DAY]: SUPPORTIVE }, [HIDDEN]);
    expect(text()).toContain("One food's name is hidden right now. Add it again if you ate it.");
    lunchSlot();
    press(SAVE);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
    expect(puts(spy, "food-logs")[0]).toMatchObject({ items: [{ food_id: "egg", quantity: 2, unit: "portion" }], saved_meal_id: "s3" });
    expect(puts(spy, "food-logs")[0].items).toHaveLength(1);
  });
  test("a meal whose own name is hidden is logged with every food", async () => {
    query.saved = "s2";
    await log({ [DAY]: SUPPORTIVE }, [{ ...GYM, name: "a saved meal" }]);
    expect(text()).not.toContain("hidden");
    expect(screen.getByLabelText(`Amount of ${EGG.name}`)).toBeTruthy();
  });
});

describe("logging one", () => {
  test("fills the form, chooses no slot, uses the time now, and sends its foods with where they came from", async () => {
    query.saved = "s1";
    query.day = "2026-12-21"; // saved meals are logged on today only
    const spy = await log();
    expect((screen.getAllByRole("radio") as HTMLInputElement[]).some((r) => r.checked)).toBe(false);
    expect((screen.getByLabelText("Time you ate") as HTMLInputElement).value).toBe("13:10");
    expect(text()).toContain("Today, 1:10 pm");
    expect(puts(spy, "food-logs")).toEqual([]);
    lunchSlot();
    press(SAVE);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
    expect(puts(spy, "food-logs")[0]).toMatchObject({ meal_slot: "lunch", saved_meal_id: "s1", items: [
      { food_id: "egg", quantity: 2, unit: "portion" }, { food_id: "pan", quantity: 100, unit: "g", assumed: true },
      { name: "Mixed veg sabzi", quantity: 1, unit: "bowl" }, { name: "Poha" }] });
    expect(puts(spy, "food-logs")[0].items[0].assumed).toBeUndefined();
  });
  test("one that is gone leads back to the list", async () => {
    query.saved = "nope";
    await log();
    expect(text()).toContain("This saved meal isn't in your list any more.");
    expect(screen.getByRole("link", { name: "Back to saved meals" })).toBeTruthy();
    expect(button(SAVE)).toBeNull();
  });
  test("a pointer to the coach that comes from the saved meal's own name is shown", async () => {
    query.saved = "s2";
    await log({ [LOG]: { note_effect: effect("none", { hint: "Tell the coach about this product." }) } }, [GYM]);
    lunchSlot();
    press(SAVE);
    await screen.findByText("Tell the coach about this product.");
    expect(router.push).not.toHaveBeenCalled();
  });
});

describe("saving what is being logged", () => {
  test("keeps the foods under a name, logs nothing, and links the new meal to it", async () => {
    query.saved = "s1";
    const spy = await log({ [PUT]: ok({ name: "Sunday lunch" }) });
    nameIt("  Sunday lunch ");
    const said = await screen.findByRole("region", { name: "Saved meal" });
    expect(said.textContent).toContain("Saved as “Sunday lunch”. This meal isn't logged yet.");
    expect(document.activeElement).toBe(said);
    expect(puts(spy, "food-logs")).toEqual([]);
    const [saved] = puts(spy);
    expect(Object.keys(saved).sort()).toEqual(["id", "idempotency_key", "items", "name"]);
    expect(saved).toMatchObject({ name: "Sunday lunch", items: [{}, { food_id: "pan", assumed: true }, {}, { name: "Poha" }] });
    press("OK");
    expect(button("Save as a meal")).toBeTruthy();
    lunchSlot();
    press(SAVE);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
    expect(puts(spy, "food-logs")[0].saved_meal_id).toBe(saved.id);
  });
  test("a meal being edited keeps its own link", async () => {
    query.edit = "m1";
    const old = stored("m1", [{ id: "i1", name: EGG.name, food_id: "egg", quantity: 1, unit: "portion", amount_is: "yours" }], { saved_meal_id: "s9" });
    const spy = await log({ [DAY]: counted([old.meal]), "GET /nutrition/food-logs": { meals: [old.log] } });
    nameIt("Eggs");
    await screen.findByRole("region", { name: "Saved meal" });
    press(SAVE);
    await waitFor(() => expect(router.push).toHaveBeenCalled());
    expect(puts(spy, "food-logs")[0]).toMatchObject({ saved_meal_id: "s9", replaces_id: "m1" });
  });
  test("a missing name, no foods or a bad amount sends nothing", async () => {
    const spy = await log();
    nameIt("Empty");
    expect(screen.getByRole("alert").textContent).toBe("Add at least one food.");
    fireEvent.change(screen.getByLabelText("Name for this meal"), { target: { value: "  " } });
    press("Save to saved meals");
    expect(screen.getByRole("alert").textContent).toBe("Give this meal a name.");
    expect(puts(spy)).toEqual([]);
  });
  test("no answer: the same request goes again, once for two taps", async () => {
    query.saved = "s1";
    const answers: unknown[] = ["down", [502, {}], ok()];
    const spy = await log({ [PUT]: () => answers.shift() });
    nameIt("Lunch");
    await screen.findByText(/may or may not be saved/);
    expect((screen.getByLabelText("Name for this meal") as HTMLInputElement).disabled).toBe(true);
    act(() => { const b = button("Try again")!; b.click(); b.click(); });
    await waitFor(() => expect(button("Try again")?.disabled).toBe(false));
    expect(puts(spy)).toHaveLength(2);
    press("Try again");
    await screen.findByRole("region", { name: "Saved meal" });
    const [a, b, c] = puts(spy);
    expect([b, c]).toEqual([a, a]);
  });
  test("a red flag: the server's words stay, nothing says training is paused, and logging the meal never drops them", async () => {
    query.saved = "s1";
    await log({ [PUT]: ok({ note_effect: effect("red", { text: "Get urgent medical help if it gets worse." }) }) });
    nameIt("Chest pain dal");
    const said = await screen.findByRole("region", { name: "Saved meal" });
    expect(within(said).getByRole("alert").textContent).toBe("Get urgent medical help if it gets worse.");
    expect(text()).not.toMatch(/paused|Go to Today/);
    lunchSlot();
    press(SAVE);
    await screen.findByText("Your meal is saved.");
    expect(text()).toContain("Get urgent medical help if it gets worse.");
    press("OK"); // no hold came of it, so not to Today
    expect(router.push).toHaveBeenCalledWith("/food");
  });
  test("support: the message stays, and a name the server hides is not shown", async () => {
    query.saved = "s1";
    await log({ [PUT]: ok({ name: "a saved meal", note_effect: effect("support", { text: "Thank you for telling me.", support: "A helpline." }) }) });
    nameIt("500 kcal fix");
    const said = await screen.findByRole("region", { name: "Saved meal" });
    expect(said.textContent).toContain("Saved. This meal isn't logged yet.Thank you for telling me.A helpline.");
    expect(text()).not.toMatch(/kcal|a saved meal/);
  });
});

describe("editing", () => {
  test("changes name and foods as a new one over the old one; an untouched guess stays a guess", async () => {
    const spy = await edit();
    expect(screen.queryByLabelText("Time you ate")).toBeNull();
    expect(text()).not.toMatch(FIGURES);
    fireEvent.change(screen.getByLabelText("Name for this meal"), { target: { value: "Big lunch" } });
    fireEvent.change(screen.getByLabelText(`Amount of ${EGG.name}`), { target: { value: "3" } });
    press("Remove Poha");
    press("Save changes");
    await screen.findByText("Your changes are saved.");
    const [sent] = puts(spy);
    expect(sent).toMatchObject({ name: "Big lunch", replaces_id: "s1", items: [
      { food_id: "egg", quantity: 3, unit: "portion" }, { food_id: "pan", quantity: 100, unit: "g", assumed: true }, { name: "Mixed veg sabzi", quantity: 1, unit: "bowl" }] });
    expect(sent.items).toHaveLength(3);
    expect(sent.id).not.toBe("s1");
    press("OK");
    expect(router.push).toHaveBeenCalledWith("/food/saved");
  });
  test("a message about its name stays until dismissed", async () => {
    await edit({ [PUT]: ok({ note_effect: effect("none", { hint: "Tell the coach about this product." }) }) });
    press("Save changes");
    await screen.findByText("Tell the coach about this product.");
    expect(router.push).not.toHaveBeenCalled();
  });
  test("a bad amount is marked and nothing is sent", async () => {
    const spy = await edit();
    fireEvent.change(screen.getByLabelText("Amount of Paneer"), { target: { value: "lots" } });
    press("Save changes");
    expect(text()).toContain("Use a number, like 2 or 1.5.");
    expect(puts(spy)).toEqual([]);
  });
  test.each([
    [refuse(409, "replaces_gone"), "already changed or removed"],
    [refuse(422, "replaces_unknown"), "already changed or removed"],
    [refuse(409, "id_conflict"), "already in your saved meals"],
    [refuse(422, "food_unknown"), "no longer in our list"],
    [refuse(422, "no_portion"), "its weight in grams"],
    [refuse(503, "notes_unavailable"), "can't be saved right now"],
    [[422, { detail: [{ loc: ["body"] }] }], "check the name, foods and amounts"],
  ])("refused: %j", async (answer, said) => {
    const answers: unknown[] = [answer, ok()];
    const spy = await edit({ [PUT]: () => answers.shift() });
    press("Save changes");
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain(said));
    expect(text()).not.toMatch(/raw server text/);
    press("Save changes");
    await screen.findByText("Your changes are saved.");
    const [a, b] = puts(spy);
    expect(a.id).not.toBe(b.id);
  });
  test("no answer locks the form and resends the same", async () => {
    const answers: unknown[] = ["down", ok()];
    const spy = await edit({ [PUT]: () => answers.shift() });
    press("Save changes");
    await screen.findByText(/may or may not be saved/);
    expect(screen.getByLabelText("Name for this meal").closest("fieldset")!.disabled).toBe(true);
    press("Try again");
    await screen.findByText("Your changes are saved.");
    const [a, b] = puts(spy);
    expect(b).toEqual(a);
  });
  test("an ended sign-in goes to sign in", async () => {
    await edit({ [PUT]: [401, { detail: "expired" }] });
    press("Save changes");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
  });
  test("one that is gone leads back to the list", async () => {
    query.edit = "nope";
    server({ [DAY]: counted(), [SAVED]: { saved_meals: [LUNCH] }, [FOODS]: found() });
    render(<SavedPage />);
    await screen.findByText(/isn't in your list any more/);
  });
});
