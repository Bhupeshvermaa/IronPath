import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import LogPage from "../app/food/log/page";
import FoodPage from "../app/food/page";
import { readSession, saveSession } from "../lib/session";
import type { Day } from "../lib/types";
import { counted, EGG, food, found, fresh, PANEER, router, query, server, SESSION, stored } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router, query } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(query.edit ? { edit: query.edit } : {}) };
});
fresh();
const text = () => document.body.textContent ?? "";
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const everything = () => document.body.innerHTML + [...document.querySelectorAll("input,textarea")].map((e) => (e as HTMLInputElement).value).join();
const puts = (spy: ReturnType<typeof server>) =>
  spy.mock.calls.filter(([, i]) => i.method === "PUT").map(([url, i]) => ({ id: url.split("/").at(-1), body: JSON.parse(i.body as string) }));

const DAY = "GET /nutrition/day", LOGS = "GET /nutrition/food-logs", FOODS = "GET /nutrition/foods", PUT = "PUT /nutrition/food-logs", DELETE = "DELETE /nutrition/food-logs";
const lunch = stored("m1", [
  { id: "i1", name: EGG.name, food_id: "egg", quantity: 1, unit: "portion", amount_is: "assumed", portion: EGG.portion },
  { id: "i2", name: "Paneer", food_id: "pan", quantity: 120, unit: "g", amount_is: "yours" },
], { notes: "at work", diet_notes: [{ kind: "allergy", food: "Paneer", text: "Paneer may not suit you: you told us milk is an allergy or intolerance." }] });
const chat = stored("m2", [], { text: "dosa at a wedding", meal_slot: "dinner" });

describe("Food", () => {
  async function open(day: unknown, meals = [lunch], more: Record<string, unknown> = {}) {
    saveSession(SESSION);
    const spy = server({ [DAY]: day, [LOGS]: { meals: meals.map((m) => m.log) }, ...more });
    render(<FoodPage />);
    await screen.findByRole("link", { name: "Log a meal" });
    return spy;
  }

  test("meals as facts, totals as estimates, guesses marked, notes quiet", async () => {
    await open(counted([lunch.meal]));
    const meal = within(screen.getByRole("article", { name: "Lunch" }));
    expect(meal.getAllByRole("listitem").map((l) => l.textContent)).toEqual([`${EGG.name}≈ 1 large egg`, "Paneer120 g"]);
    expect(meal.getByText(/Paneer may not suit you/)).toBeTruthy();
    expect(meal.queryByRole("alert")).toBeNull();
    expect(text()).toContain("Your note: at work");
    expect(text()).toContain("≈ 321 kcal (288 to 354)");
    expect(text()).toContain("About 1,529 kcal left (coach target 1,850 kcal)");
    expect(meal.getByRole("link", { name: "Edit" }).getAttribute("href")).toBe("/food/log?edit=m1");
    expect(screen.queryByRole("link", { name: "Open food" })).toBeNull();
  });
  test("nothing logged", async () => {
    await open(counted([], { estimated: null, notes: ["Nothing is logged for this day yet."] }), []);
    expect(text()).toContain("No meals logged");
    expect(screen.queryByRole("article")).toBeNull();
  });
  test("partial: what isn't counted is listed with why", async () => {
    const f = food();
    await open(counted([lunch.meal, chat.meal], { estimated: { ...f.estimated!, partial: true }, uncounted: [{ ref: "m2", name: "dosa at a wedding", why: "Told in chat, with no amounts to count." }],
      remaining: { kcal: { target: 1850, text: "Up to about 1,562 kcal left" } } }), [lunch, chat]);
    expect(screen.getByRole("list", { name: "Not counted" }).textContent).toBe("dosa at a weddingTold in chat, with no amounts to count.");
    expect(text()).toContain("Up to about 1,562 kcal left");
    expect(screen.getByRole("link", { name: "List its foods" }).getAttribute("href")).toBe("/food/log?edit=m2");
  });
  test("nothing countable is never 0", async () => {
    await open(counted([chat.meal], { estimated: null, remaining: null, uncounted: [{ ref: "m2", name: "dosa", why: "Told in chat." }] }), [chat]);
    expect(text()).toContain("1 meal logged");
    expect(text()).not.toMatch(/kcal|\b0\b/);
  });
  test.each([
    ["calories_only", { kcal: { target: 1850, text: "About 1,529 kcal left" } }, "About 1,529 kcal left"],
    ["paused", null, "Your targets are paused."], ["not_started", null, "No food target started yet."],
  ])("%s", async (target_state, remaining, said) => {
    await open(counted([lunch.meal], { target_state, remaining, notes: ["Your targets are paused."] }));
    expect(text()).toContain(said);
    expect(text()).not.toMatch(/g of (protein|carbs|fat) left/);
    if (!remaining) expect(text()).not.toContain("coach target");
  });
  test("a state it doesn't know shows no figure, and still shows the meals", async () => {
    await open(counted([lunch.meal], { target_state: "fasting" }));
    expect(text()).toContain("Update needed");
    expect(text()).not.toContain("kcal");
    expect(screen.getByRole("article", { name: "Lunch" })).toBeTruthy();
  });
  test("supportive mode: no figure and no figure word, also not from the other endpoint", async () => {
    const m = stored("m1", [{ id: "i1", name: "500 kcal shake", shown: "a food the user added" }], { notes: "that was 500 calories",
      diet_notes: [{ kind: "unchecked", food: "500 kcal shake", text: "We can't check every ingredient in 500 kcal shake, so check it for milk." }] });
    await open({ date: "2026-12-23", meals: [m.meal] } satisfies Day, [m]);
    expect(text()).toContain("a food the user added");
    expect(text()).toContain("so check it for milk");
    expect(text()).toContain("You added a note.");
    expect(everything()).not.toMatch(/500|kcal|calori|protein|carbs|target|counted/i);
  });
  test("an answer with only some of its figures is not taken for supportive mode", async () => {
    saveSession(SESSION);
    server({ [DAY]: { date: "2026-12-23", meals: [], notes: [] }, [LOGS]: { meals: [] } });
    render(<FoodPage />);
    expect((await screen.findByRole("alert")).textContent).toContain("can't read the answer");
  });
  test("deleting asks once, then loads the day again", async () => {
    let gone = false;
    const spy = await open(() => (gone ? counted([], { estimated: null }) : counted([lunch.meal])), [lunch], { [DELETE]: () => { gone = true; return [204]; } });
    const first = screen.getByRole("button", { name: "Delete" });
    fireEvent.click(first);
    fireEvent.click(first);                                       // a double tap
    expect(within(screen.getByRole("group")).getAllByRole("button").map((b) => b.textContent)).toEqual(["Keep it", "Yes, delete"]);
    press("Keep it");
    press("Delete");
    expect(spy.mock.calls.some(([, i]) => i.method === "DELETE")).toBe(false);
    press("Yes, delete");
    await waitFor(() => expect(screen.queryByRole("article")).toBeNull());
    expect(spy.mock.calls.filter(([, i]) => i.method === "DELETE").map(([u]) => u.split("/").at(-1))).toEqual(["m1"]);
    expect(text()).toContain("No meals logged");
  });
  test("a delete that didn't go through says so and keeps the meal; one already gone is fine", async () => {
    const answers: unknown[] = ["down", [404, { detail: "Not Found" }]];
    const spy = await open(counted([lunch.meal]), [lunch], { [DELETE]: () => answers.shift() });
    const loads = () => spy.mock.calls.filter(([u]) => u.endsWith("/nutrition/day")).length;
    press("Delete");
    press("Yes, delete");
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't delete");
    press("Delete");
    expect(loads()).toBe(1);
    press("Yes, delete");
    await waitFor(() => expect(loads()).toBe(2));
    await waitFor(() => expect(screen.queryByRole("group")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Log a meal", () => {
  const search = (path: string) => {
    const q = path.split("q=")[1];
    return found(...(q === "" ? [EGG, PANEER] : q === "anda" ? [EGG] : q.startsWith("pan") ? [PANEER] : []));
  };
  async function open(more: Record<string, unknown> = {}, edit: string | null = null) {
    saveSession(SESSION);
    query.edit = edit;
    const spy = server({ [FOODS]: search, [PUT]: { note_effect: null }, ...more });
    render(<LogPage />);
    await screen.findByLabelText("Add a food");
    return spy;
  }
  async function pick(q: string, name: string) {
    type("Add a food", q);
    fireEvent.click(await screen.findByRole("button", { name }));
  }
  const save = () => press(/Save meal|Try again/);
  const eggLunch = async () => {
    await pick("anda", EGG.name);
    fireEvent.click(screen.getByLabelText("Lunch"));
  };

  test("a Hinglish search, a guess left alone, a gram-only food changed, then back to Food", async () => {
    const spy = await open();
    expect((screen.getAllByRole("radio") as HTMLInputElement[]).some((r) => r.checked)).toBe(false);
    await eggLunch();
    expect(text()).toContain("≈ Our guess.");
    expect((screen.getByLabelText(`Unit for ${EGG.name}`) as HTMLSelectElement).selectedOptions[0].text).toBe("× large egg");
    await pick("paneer", "Paneer");
    expect([...(screen.getByLabelText("Unit for Paneer") as HTMLSelectElement).options].map((o) => o.value)).toEqual(["g"]);
    type("Amount of Paneer", "150");
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
    const [{ id, body }] = puts(spy);
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(body).toMatchObject({ meal_slot: "lunch", items: [{ food_id: "egg", quantity: 1, unit: "portion", assumed: true }, { food_id: "pan", quantity: 150, unit: "g" }] });
    expect(body.items[1]).not.toHaveProperty("assumed");
  });
  test("a food we don't have can be typed, with no amount", async () => {
    const spy = await open();
    type("Add a food", " Amma's   dosa ");
    await screen.findByText("Not in our food list.");
    press("Add “Amma's dosa” as typed");
    fireEvent.click(screen.getByLabelText("Snack"));
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalled());
    expect(puts(spy)[0].body.items).toEqual([{ name: "Amma's dosa" }]);
  });
  test("a failed search still lets a food be typed", async () => {
    await open({ [FOODS]: (path: string) => (path.endsWith("q=") ? found() : "down") });
    type("Add a food", "dosa");
    await screen.findByText("We couldn't search just now.");
    expect(screen.getByRole("button", { name: "Add “dosa” as typed" })).toBeTruthy();
  });
  test("a slow old search never replaces a newer one", async () => {
    let slow: (v: unknown) => void = () => {};
    await open({ [FOODS]: (path: string) => (path.endsWith("q=anda") ? new Promise((done) => { slow = done; }) : search(path)) });
    type("Add a food", "anda");
    await act(async () => void (await new Promise((r) => setTimeout(r, 260))));
    type("Add a food", "paneer");
    await screen.findByRole("button", { name: "Paneer" });
    await act(async () => slow(found(EGG)));
    expect(screen.queryByRole("button", { name: EGG.name })).toBeNull();
    expect(screen.getByRole("button", { name: "Paneer" })).toBeTruthy();
  });
  test("an unfinished meal is not sent, and says what is missing", async () => {
    const spy = await open();
    save();
    expect(screen.getByRole("alert").textContent).toContain("which meal");
    await eggLunch();
    type(`Amount of ${EGG.name}`, "99");
    save();
    expect(text()).toContain("At most 20.");
    expect(puts(spy)).toEqual([]);
  });
  test("no answer locks the form, and trying again sends the very same request", async () => {
    const answers: unknown[] = ["down", [502, {}], { note_effect: null }];
    const spy = await open({ [PUT]: () => answers.shift() });
    await eggLunch();
    save();
    await screen.findByRole("button", { name: "Try again" });
    expect(text()).toContain("can't be saved twice");
    expect(screen.getByLabelText("Add a food").closest("fieldset")!.disabled).toBe(true);
    save();
    await waitFor(() => expect(puts(spy)).toHaveLength(2));
    await waitFor(() => expect(screen.getByRole("button", { name: "Try again" })).toHaveProperty("disabled", false));
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
    const [a, b, c] = puts(spy);
    expect([b, c]).toEqual([a, a]);
  });
  test("two taps send one request", async () => {
    let done: (v: unknown) => void = () => {};
    const spy = await open({ [PUT]: () => new Promise((r) => { done = r; }) });
    await eggLunch();
    const form = document.querySelector("form")!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    await act(async () => done({ note_effect: null }));
    expect(puts(spy)).toHaveLength(1);
  });
  test("a refusal says why in plain words, unlocks, and the next try is a new request", async () => {
    const answers: unknown[] = [[422, { detail: { code: "bad_time", message: "eaten_at is in the future." } }], [422, { detail: [{ loc: ["body"] }] }], { note_effect: null }];
    const spy = await open({ [PUT]: () => answers.shift() });
    await eggLunch();
    save();
    await waitFor(() => expect(text()).toContain("That time hasn't come yet"));
    expect(text()).not.toMatch(/eaten_at|bad_time/);
    save();
    await waitFor(() => expect(text()).toContain("Please check the foods and amounts."));
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalled());
    expect(new Set(puts(spy).map((p) => p.id)).size).toBe(3);
  });
  test("an ended sign-in goes to sign in", async () => {
    await open({ [PUT]: [401, { detail: "session expired or signed out" }] });
    await eggLunch();
    save();
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
  });
  test("a safety message stays until it is dismissed, and leads to Today", async () => {
    await open({ [PUT]: { note_effect: { level: "red", text: "Get urgent medical help.", support: null, hint: "h" } } });
    await eggLunch();
    save();
    expect((await screen.findByRole("alert")).textContent).toBe("Get urgent medical help.");
    expect(router.push).not.toHaveBeenCalled();
    press("Go to Today");
    expect(router.push).toHaveBeenCalledWith("/");
  });
  test("a support message stays too; an ordinary note says nothing", async () => {
    const answers: unknown[] = [{ note_effect: { level: "none", text: null, support: null, hint: "Notes are not read." } }, { note_effect: { level: "support", text: "Thank you for telling us.", support: "A helpline.", hint: "h" } }];
    await open({ [PUT]: () => answers.shift() });
    await eggLunch();
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalledTimes(1));
    save();
    await screen.findByText("A helpline.");
    expect(text()).toContain("Thank you for telling us.");
    expect(router.push).toHaveBeenCalledTimes(1);
    press("OK");
    expect(router.push).toHaveBeenLastCalledWith("/food");
  });
  test("what is being written survives a look at another tab", async () => {
    let away = false;                                              // the connection goes while the user is elsewhere
    await open({ [FOODS]: (path: string) => (away ? "down" : search(path)) });
    await eggLunch();
    away = true;
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    expect(screen.getByLabelText(`Amount of ${EGG.name}`)).toBeTruthy();
  });

  describe("editing", () => {
    const reads = (day: unknown, m: typeof lunch) => ({ [DAY]: day, [LOGS]: { meals: [m.log] } });

    test("a changed amount is a new meal over the old one, with its note, and the guess still a guess", async () => {
      const spy = await open(reads(counted([lunch.meal]), lunch), "m1");
      expect(screen.getByLabelText("Note (optional)")).toHaveProperty("value", "at work");
      type("Amount of Paneer", "80");
      save();
      await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
      const [{ id, body }] = puts(spy);
      expect(id).not.toBe("m1");
      expect(body).toMatchObject({ replaces_id: "m1", notes: "at work", eaten_at: lunch.log.eaten_at });
      expect(body.items).toEqual([{ food_id: "egg", quantity: 1, unit: "portion", assumed: true }, { food_id: "pan", quantity: 80, unit: "g" }]);
    });
    test("supportive mode: the form shows no typed figure, and saving keeps the name and the note", async () => {
      const m = stored("m1", [{ id: "i1", name: "500 kcal shake", shown: "a food the user added" }], { notes: "that was 500 calories" });
      const spy = await open(reads({ date: "2026-12-23", meals: [m.meal] }, m), "m1");
      expect(text()).toContain("Your note is kept.");
      expect(everything()).not.toMatch(/500|kcal|calorie/i);
      save();
      await waitFor(() => expect(puts(spy)).toHaveLength(1));
      expect(puts(spy)[0].body).toMatchObject({ items: [{ name: "500 kcal shake" }], notes: "that was 500 calories" });
    });
    test("a meal told in chat gets its foods listed", async () => {
      const spy = await open(reads(counted([chat.meal]), chat), "m2");
      expect(text()).toContain("You told the coach: dosa at a wedding");
      await pick("anda", EGG.name);
      save();
      await waitFor(() => expect(puts(spy)[0].body).toMatchObject({ replaces_id: "m2", meal_slot: "dinner" }));
    });
    test("a meal changed elsewhere: before opening, and while writing", async () => {
      saveSession(SESSION);
      query.edit = "gone";
      server({ ...reads(counted([lunch.meal]), lunch), [FOODS]: search });
      const { unmount } = render(<LogPage />);
      await screen.findByText(/isn't in today's list any more/);
      unmount();
      await open({ ...reads(counted([lunch.meal]), lunch), [PUT]: [409, { detail: { code: "replaces_gone", message: "x" } }] }, "m1");
      save();
      await waitFor(() => expect(text()).toContain("already changed or deleted"));
    });
  });
});
