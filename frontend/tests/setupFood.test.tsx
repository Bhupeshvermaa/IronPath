// Step 4 of setting up: diet, allergies, foods left out, who cooks, meals and budget.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, test, vi } from "vitest";
import SetupPage from "../app/setup/page";
import { readSession, saveSession } from "../lib/session";
import { addFood, ALLERGENS, COOKS, DIETS, VEG_DAYS_FOR, WEEKDAYS } from "../lib/setup";
import { api, fresh, router, SESSION } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
afterEach(() => vi.restoreAllMocks());
type Answer = Parameters<typeof api>[number];
const GOAL = { primary_goal: "fat_loss", secondary_goals: [], success: [], target_date: null };
const BODY = { height_cm: 163, weight_kg: 62.4, weighed: "other", sex_for_energy: "female", waist_cm: null };
const TRAINING = { experience: "beginner", training_days: 3, session_minutes: 45, training_location: "gym", equipment: [] };
const NO_CHAT = { diet_patterns: [], weekday_rules: [], allergies: [], excluded_foods: [], supplements: [] };
const WHEY = { product_name: "Whey", compound: "whey protein", dose_amount: 1, dose_unit: "scoop", how_often: "daily" };
const FOOD = { diet_pattern: "non_vegetarian", has_allergies: true, allergies: ["kiwi", "milk"], excluded_foods: ["brinjal"], weekday_rules: [{ pattern: "vegetarian", weekdays: [2, 4] }],
  who_cooks: "family_or_cook", meals_per_day: 3, food_budget: "low", supplements: [WHEY], from_chat: NO_CHAT };
const PLAIN = { ...FOOD, diet_pattern: "vegetarian", has_allergies: false, allergies: [], excluded_foods: [], weekday_rules: [], who_cooks: null, meals_per_day: null, food_budget: null, supplements: [] };
const ONLY_CHAT = { ...PLAIN, diet_pattern: null, from_chat: { ...NO_CHAT, diet_patterns: ["jain"], weekday_rules: [{ pattern: "vegetarian", weekdays: [1, 6] }], allergies: ["peanut"], excluded_foods: ["mushroom"] } };
const has = (food: unknown, stage = food ? 4 : 3): Answer => [200, { onboarding_stage: stage, onboarding_stages: 5, goal: GOAL, body: BODY, training: TRAINING, food, health: null }];
async function open(...answers: Answer[]) {
  saveSession(SESSION);
  const spy = api(...answers);
  render(<SetupPage />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  const sent = () => spy.mock.calls.filter(([, i]) => i.method === "PATCH").map(([, i]) => JSON.parse(i.body as string));
  return { spy, sent };
}
const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.queryByRole<HTMLButtonElement>("button", { name });
const press = (name: string) => fireEvent.click(button(name)!);
const form = () => screen.queryByRole("form", { name: "Your food" });
const group = (name: string | RegExp) => within(screen.getByRole("group", { name }));
const pick = (asks: string | RegExp, name: string) => fireEvent.click(group(asks).getByLabelText(name));
const checked = () => [...form()!.querySelectorAll<HTMLInputElement>("input:checked")].map((b) => b.getAttribute("aria-label") ?? b.parentElement!.textContent);
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const listed = (name: string) => [...(screen.queryByRole("list", { name })?.querySelectorAll("span") ?? [])].map((s) => s.textContent);
const alerts = () => screen.queryAllByRole("alert").map((a) => a.textContent);
const card = () => [...screen.getByRole("region", { name: "Your food" }).querySelectorAll("p")].map((p) => p.textContent);
const saved = () => screen.findByRole("region", { name: "Your food" });
const DIET = "How do you usually eat?", DAYS = /Vegetarian on some days/, ANY = "Any food allergies?", WHICH = "Which ones?", OTHER = /Any foods you don't eat/;

describe("a first visit", () => {
  test("nothing is chosen; days and allergies are asked only when they apply", async () => {
    await open(has(null));
    expect(screen.getByRole("heading", { name: "Step 4 of 5: Your food" })).toBeTruthy();
    expect([checked(), button("Keep it as it was"), screen.queryByRole("group", { name: DAYS }), screen.queryByRole("group", { name: WHICH })]).toEqual([[], null, null, null]);
    expect(screen.getAllByRole("group").map((g) => g.querySelector("legend")!.textContent)).toEqual([DIET, ANY, "Who cooks most of your meals? (optional)", "How many meals a day? (optional)", "Food budget (optional)", "Any supplements you take now? (optional)"]);
    expect(text()).not.toMatch(/from your chat|takes these|fast|calorie|kcal/i);
    for (const [k, name] of Object.entries(DIETS)) {
      pick(DIET, name);
      expect(screen.queryByRole("group", { name: DAYS }) !== null).toBe(VEG_DAYS_FOR.includes(k));
    }
    pick(ANY, "Yes");
    expect(group(WHICH).getAllByRole("checkbox").map((b) => b.parentElement!.textContent)).toEqual(Object.values(ALLERGENS));
    pick(ANY, "No");
    expect(screen.queryByRole("group", { name: WHICH })).toBeNull();
  });
  test("only the diet and the allergies are needed", async () => {
    const { sent, spy } = await open(has(null), has(PLAIN));
    press("Save");
    expect(alerts()).toEqual(["Choose how you usually eat."]);
    pick(DIET, "Vegetarian");
    press("Save");
    expect(alerts()).toEqual(["Answer whether you have any food allergies."]);
    pick(ANY, "Yes");
    press("Save");
    expect(alerts()).toEqual(["Choose or add your allergies, or answer No."]);
    expect(sent()).toEqual([]);
    pick(ANY, "No");
    press("Save");
    await saved();
    expect(sent()).toEqual([{ stage: "food", diet_pattern: "vegetarian", has_allergies: false, allergies: [], excluded_foods: [], weekday_rules: [], supplements: [] }]);
    expect(spy.mock.calls[1][1]).toMatchObject({ headers: { Authorization: "Bearer tok-1" } });
    expect(card()).toEqual(["Vegetarian", "Allergies: none"]);
    expect(text()).toContain("Your answers are saved. The next step isn't in the app yet.");
    expect(localStorage.length).toBe(1);
  });
  test("everything answered is sent whole and shown as stored", async () => {
    const { sent } = await open(has(null), has(FOOD));
    pick(DIET, "Non-veg");
    pick(DAYS, "Thursday");
    pick(DAYS, "Tuesday");
    pick(DAYS, "Sunday");
    pick(DAYS, "Sunday");
    pick(ANY, "Yes");
    pick(WHICH, "Milk");
    type("Another allergy", " Kiwi ");
    press("Add allergy");
    type(OTHER, "Brinjal");
    fireEvent.keyDown(screen.getByLabelText(OTHER), { key: "Enter" });
    pick(/Who cooks/, "Family or cook");
    pick(/How many meals/, "3");
    pick(/Food budget/, "Low");
    press("Save");
    await saved();
    expect(sent()).toEqual([{ stage: "food", diet_pattern: "non_vegetarian", has_allergies: true, allergies: ["milk", "kiwi"], excluded_foods: ["brinjal"],
      weekday_rules: [{ pattern: "vegetarian", weekdays: [2, 4] }], who_cooks: "family_or_cook", meals_per_day: 3, food_budget: "low", supplements: [] }]);
    expect(card()).toEqual(["Non-veg", "Vegetarian on Tue, Thu", "Allergies: kiwi, milk", "You don't eat: brinjal", "Who cooks: Family or cook", "Meals a day: 3", "Food budget: Low", "You take: Whey (whey protein): 1 scoop, daily"]);
  });
  test("days picked for a diet that has no use for them are not sent, and all seven are a diet", async () => {
    const { sent } = await open(has(null), has(PLAIN));
    pick(DIET, "Eggetarian");
    pick(ANY, "No");
    for (const day of WEEKDAYS) pick(DAYS, day);
    press("Save");
    expect(alerts()).toEqual(["Vegetarian every day is a diet: choose Vegetarian at the top."]);
    pick(DIET, "Vegetarian");
    press("Save");
    await saved();
    expect(sent()[0].weekday_rules).toEqual([]);
  });
});

describe("foods typed", () => {
  test("a word not added stops the save: it may be an allergy", async () => {
    const { sent } = await open(has(null), has(PLAIN));
    pick(DIET, "Vegan");
    pick(ANY, "Yes");
    pick(WHICH, "Milk");
    type("Another allergy", "kiwi ");
    press("Save");
    expect(alerts()).toEqual(["You typed \"kiwi\" but didn't add it. Add it, or clear the box."]);
    type("Another allergy", " ");
    type(OTHER, "okra");
    press("Save");
    expect(alerts()).toEqual(["You typed \"okra\" but didn't add it. Add it, or clear the box."]);
    expect(sent()).toEqual([]);
    type("Another allergy", "kiwi");
    type(OTHER, "");
    pick(ANY, "No"); // the box is out of sight, and No is an answer
    press("Save");
    await saved();
    expect(sent()[0].allergies).toEqual([]);
  });
  test("added, removed, a tile's own word ticks the tile, and the spelling is asked about", async () => {
    await open(has(null));
    pick(ANY, "Yes");
    pick(WHICH, "Soy");
    expect(text()).not.toContain("Check the spelling");
    type("Another allergy", "MILK");
    press("Add allergy");
    expect([checked(), listed("Other allergies")]).toEqual([["Yes", "Milk", "Soy"], []]);
    for (const food of ["kiwi", "Kiwi", "red   chilli"]) { type("Another allergy", food); press("Add allergy"); }
    expect(listed("Other allergies")).toEqual(["kiwi", "red chilli"]);
    expect(text()).toContain("Check the spelling: the coach looks out for these words.");
    expect((screen.getByLabelText("Another allergy") as HTMLInputElement).value).toBe("");
    button("Remove kiwi")!.focus();
    press("Remove kiwi");
    expect(listed("Other allergies")).toEqual(["red chilli"]);
    expect(text()).toContain("looks out for this word.");
    expect(document.activeElement).toBe(screen.getByLabelText("Another allergy"));
  });
  test("what the server would refuse is said at once, and gone when typing goes on", async () => {
    await open(has(null));
    for (const bad of ["", "k", "milk, eggs", "दूध", "7up", "a b c d e", "x".repeat(41)]) {
      type(OTHER, bad);
      press("Add food");
      expect(alerts()).toEqual(["Add one food at a time, in English letters, like kidney beans."]);
    }
    type(OTHER, "okra");
    expect(alerts()).toEqual([]);
    const twenty = Array.from({ length: 20 }, (_, i) => `food ${"abcdefghijklmnopqrstu"[i]}`);
    expect([addFood(twenty, "okra"), addFood(twenty.slice(1), "okra")]).toEqual(["You can add up to 20. Tell the coach about the others in chat.", [...twenty.slice(1), "okra"]]);
    expect(addFood([], "Baker’s yeast")).toEqual(["baker's yeast"]);
  });
  test("Enter adds the food and never sends the form", async () => {
    await open(has(null));
    type(OTHER, "okra");
    expect(fireEvent.keyDown(screen.getByLabelText(OTHER), { key: "Enter" })).toBe(false);
    expect([listed("Foods you don't eat"), alerts()]).toEqual([["okra"], []]);
  });
});

describe("changing it", () => {
  test("opens with what is saved, and what is not touched is sent back, supplements too", async () => {
    const { sent } = await open(has(FOOD), has(FOOD));
    press("Change your food");
    expect(checked()).toEqual(["Non-veg", "Tuesday", "Thursday", "Yes", "Milk", "Family or cook", "3", "Low"]);
    expect([listed("Other allergies"), listed("Foods you don't eat")]).toEqual([["kiwi"], ["brinjal"]]);
    press("Save");
    await saved();
    const { from_chat: _, ...rest } = FOOD;
    expect(sent()).toEqual([{ stage: "food", ...rest }]);
  });
  test("No, answered before, is still ticked; and No says which allergies go", async () => {
    await open(has(PLAIN));
    press("Change your food");
    expect(checked()).toEqual(["Vegetarian", "No"]);
    expect(text()).not.toContain("takes these allergies off");
  });
  test("to No: says first which allergies go, and Keep it as it was keeps them", async () => {
    const { sent } = await open(has(FOOD));
    press("Change your food");
    pick(ANY, "No");
    expect(text()).toContain("Saving this takes these allergies off your answers: kiwi, milk.");
    pick(ANY, "Yes");
    expect(text()).not.toContain("takes these allergies off");
    expect(listed("Other allergies")).toEqual(["kiwi"]);
    pick(ANY, "No");
    press("Keep it as it was");
    expect(card()).toContain("Allergies: kiwi, milk");
    expect(sent()).toEqual([]);
  });
});

describe("told in chat", () => {
  test("it is shown, stays whatever is answered, and nothing is answered for the user", async () => {
    const { sent } = await open(has(ONLY_CHAT, 3), has({ ...PLAIN, from_chat: ONLY_CHAT.from_chat }));
    expect(checked()).toEqual([]);
    for (const line of ["keeps to it whatever you answer here", "Diet: Jain", "Vegetarian on Mon, Sat", "Allergies: peanut", "You don't eat: mushroom", "To take something off, tell the coach."]) expect(text()).toContain(line);
    pick(DIET, "Vegetarian");
    pick(ANY, "No");
    press("Save");
    await saved();
    expect(sent()[0]).toMatchObject({ has_allergies: false, allergies: [], excluded_foods: [] });
    expect(card()).toEqual(["Vegetarian", "Allergies: none added here", "From your chat: Diet: Jain; Vegetarian on Mon, Sat; Allergies: peanut; You don't eat: mushroom"]);
  });
  test("a word that belongs in chat: said with a link, and everything typed stays", async () => {
    await open(has(null), [422, { detail: { code: "say_it_in_chat", message: "Tell the coach" } }]);
    pick(DIET, "Vegan");
    pick(ANY, "No");
    type(OTHER, "chest pain");
    press("Add food");
    press("Save");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Tell the coach about this in chat, so it can help properly.");
    expect(within(alert).getByRole("link", { name: "Open the coach" }).getAttribute("href")).toBe("/coach");
    expect([checked(), listed("Foods you don't eat")]).toEqual([["Vegan", "No"], ["chest pain"]]);
  });
});

describe("with the other steps", () => {
  test("what is typed here stays while an earlier step is changed", async () => {
    await open(has(null));
    pick(DIET, "Jain");
    type(OTHER, "okra");
    for (const other of ["Change your goal", "Change your answers", "Change your training"]) {
      press(other);
      expect(form()).toBeNull();
      press("Keep it as it was");
      expect([checked(), (screen.getByLabelText(OTHER) as HTMLInputElement).value]).toEqual([["Jain"], "okra"]);
    }
  });
  test("a refusal of step 3 is not said here as well", async () => {
    await open(has(null), [422, { detail: [] }]);
    press("Change your training");
    press("Save");
    await screen.findByRole("alert");
    expect(document.querySelectorAll('[role="alert"]')).toHaveLength(1);
  });
  test("while the food is being saved no other step can be opened", async () => {
    await open(has(null), [500, {}]);
    pick(DIET, "Jain");
    pick(ANY, "No");
    press("Save");
    expect(["Change your goal", "Change your answers", "Change your training"].map((b) => button(b)!.disabled)).toEqual([true, true, true]);
    await screen.findByRole("alert");
  });
  test.each<[Answer, RegExp]>([["down", /can't tell whether this was saved/], [[409, { detail: "changed in chat at the same moment: send it again" }], /changed somewhere else/], [[422, { detail: [] }], /check your answers/]])(
    "not saved: said, kept, and the same goes again", async (answer, said) => {
      const { sent } = await open(has(null), answer, has(PLAIN));
      pick(DIET, "Vegetarian");
      pick(ANY, "No");
      press("Save");
      expect((await screen.findByRole("alert")).textContent).toMatch(said);
      expect(within(screen.getByRole("alert")).queryByRole("link")).toBeNull();
      press("Save");
      await saved();
      expect(sent()[1]).toEqual(sent()[0]);
    });
  test("an ended sign-in goes to sign in", async () => {
    await open(has(null), [401, { detail: "session expired or signed out" }]);
    pick(DIET, "Vegan");
    pick(ANY, "No");
    press("Save");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
  });
});

describe("answers this version can't show", () => {
  test.each([{ diet_pattern: "keto" }, { who_cooks: "robot" }, { food_budget: "none" }, { weekday_rules: [{ pattern: "jain", weekdays: [1] }] }, { from_chat: { ...NO_CHAT, diet_patterns: ["keto"] } },
    { from_chat: { ...NO_CHAT, weekday_rules: [{ pattern: "keto", weekdays: [1] }] } }])("no form, or saving would lose it: %o", async (over) => {
    await open(has({ ...FOOD, ...over }));
    expect(text()).toContain("Update needed");
    expect([form(), button("Change your food")]).toEqual([null, null]);
  });
  test.each([undefined, { ...FOOD, allergies: null }, { ...FOOD, excluded_foods: [1] }, { ...FOOD, meals_per_day: "3" }, { ...FOOD, diet_pattern: 1 }, { ...FOOD, weekday_rules: [{ pattern: "vegetarian", weekdays: [8] }] }, { ...FOOD, supplements: undefined },
    { ...FOOD, from_chat: undefined }, { ...FOOD, from_chat: { ...NO_CHAT, allergies: undefined } }, { ...FOOD, from_chat: { ...NO_CHAT, weekday_rules: null } }])("a problem, never an empty form: %o", async (food) => {
    await open(has(food, 4));
    expect(form()).toBeNull();
    expect(button("Try again")).toBeTruthy();
  });
});

describe("the backend's own words", () => {
  const diet = readFileSync("../backend/app/domain/diet.py", "utf8");
  test("every diet, and vegetarian days only where they leave something out", () => {
    const rows = [...diet.slice(diet.indexOf("PATTERN_EXCLUDES"), diet.indexOf("GROUP_WORDS")).matchAll(/"(\w+)": frozenset\((?:\{([^}]*)\})?\)/g)].map((m) => [m[1], m[2] ?? ""]);
    expect(rows.map(([name]) => name).sort()).toEqual(Object.keys(DIETS).sort());
    expect(rows.filter(([, out]) => !["meat", "fish", "egg"].every((g) => out.includes(g))).map(([name]) => name).sort()).toEqual([...VEG_DAYS_FOR].sort());
  });
  test("every allergy tile is a word the allergy families start from", () => {
    const file = readFileSync("../backend/app/domain/allergens.py", "utf8");
    const starts = [...file.slice(file.indexOf("FAMILIES:")).matchAll(/^    \(_w\("([^"]*)"\)/gm)].flatMap((m) => m[1].split(" ").map((w) => w.replace("_", " ")));
    for (const word of Object.keys(ALLERGENS)) expect(starts).toContain(starts.includes(word) ? word : word.replace(/s$/, ""));
  });
  test("who cooks", () => {
    const routes = readFileSync("../backend/app/api/routes.py", "utf8");
    expect([.../who_cooks: Literal\[([^\]]*)\]/.exec(routes)![1].matchAll(/"(\w+)"/g)].map((m) => m[1])).toEqual(Object.keys(COOKS));
  });
  test("a day's name fits its tile, and the tiles wrap on a narrow phone", async () => {
    const css = readFileSync("components/FoodStageForm.module.css", "utf8");
    expect(css).toContain("fieldset.small > div { grid-template-columns: repeat(auto-fit, minmax(64px, 1fr)); }");
    expect(css).toContain("fieldset.days > div { grid-template-columns: repeat(auto-fit, minmax(84px, 1fr)); }");
    await open(has(FOOD));
    press("Change your food");
    expect([screen.getByRole("group", { name: DAYS }).className, screen.getByRole("group", { name: /How many meals/ }).className].map((c) => /days/.test(c))).toEqual([true, false]);
  });
});
