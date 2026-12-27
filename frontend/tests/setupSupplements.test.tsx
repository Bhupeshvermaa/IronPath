// Step 4 of setting up, the supplements taken now: typed as on the label, never rounded, never commented on.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, test, vi } from "vitest";
import SetupPage from "../app/setup/page";
import { saveSession } from "../lib/session";
import { addSupplement, type Draft, HOW_OFTEN, MOST_SUPPLEMENTS, openDraft, type Supplement, supplementWords, UNITS } from "../lib/setup";
import { api, fresh, SESSION } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
afterEach(() => vi.restoreAllMocks());
type Answer = Parameters<typeof api>[number];
const WHEY: Supplement = { product_name: "MuscleBlaze Biozyme", compound: "whey protein", dose_amount: 1, dose_unit: "scoop", how_often: "daily" };
const D3: Supplement = { product_name: "vitamin D3", compound: "vitamin d3", dose_amount: 60000, dose_unit: "IU", how_often: "monthly" };
const CHAT = { diet_patterns: [], weekday_rules: [], allergies: [], excluded_foods: [], supplements: [] as unknown[] };
const food = (supplements: unknown, told: unknown = []) => ({ diet_pattern: "vegetarian", has_allergies: false, allergies: [], excluded_foods: [], weekday_rules: [], who_cooks: null, meals_per_day: null, food_budget: null,
  supplements, from_chat: { ...CHAT, supplements: told } });
const has = (f: unknown, body = {}): Answer => [200, { onboarding_stage: 4, onboarding_stages: 5, goal: { primary_goal: "strength", secondary_goals: [], success: [], target_date: null },
  body: { height_cm: 163, weight_kg: 62.4, weighed: "other", sex_for_energy: "female", waist_cm: null, ...body }, training: { experience: "beginner", training_days: 3, session_minutes: 45, training_location: "gym", equipment: [] }, food: f, health: null }];
async function open(...answers: Answer[]) {
  saveSession(SESSION);
  const spy = api(...answers);
  render(<SetupPage />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  if (button("Change your food")) press("Change your food");
  return () => spy.mock.calls.filter(([, i]) => i.method === "PATCH").map(([, i]) => JSON.parse(i.body as string).supplements);
}
const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.queryByRole<HTMLButtonElement>("button", { name });
const press = (name: string) => fireEvent.click(button(name)!);
const field = (label: string) => screen.getByLabelText<HTMLInputElement>(label);
const type = (label: string, value: string) => fireEvent.change(field(label), { target: { value } });
const lines = () => [...(screen.queryByRole("list", { name: "Supplements you take" })?.querySelectorAll("span") ?? [])].map((s) => s.textContent);
const alerts = () => screen.queryAllByRole("alert").map((a) => a.textContent);
const card = () => screen.findByRole("region", { name: "Your food" });
const WHAT = "What is it?", NAME = "Name on the label (optional)", DOSE = "Dose each time", UNIT = "Unit", OFTEN = "How often?", ADD = "Add this supplement";
const typed = () => [WHAT, NAME, DOSE, UNIT, OFTEN].map((l) => field(l).value);
const fill = (what: string, name: string, dose: string, unit: string, often: string) => [[WHAT, what], [NAME, name], [DOSE, dose], [UNIT, unit], [OFTEN, often]].forEach(([l, v]) => type(l, v));

describe("adding", () => {
  test("closed at first; opened, nothing is chosen and the first box has the focus", async () => {
    await open(has(food([])));
    expect([screen.queryByLabelText(WHAT), lines(), button(ADD)]).toEqual([null, [], null]);
    expect(document.activeElement).not.toBe(button("Add a supplement"));
    press("Add a supplement");
    expect(typed()).toEqual(["", "", "", "", ""]);
    expect(document.activeElement).toBe(field(WHAT));
    expect(text()).toContain("Copy the dose from the label. Only supplements here, not medicines.");
    expect([UNIT, OFTEN].map((l) => within(field(l)).getAllByRole("option").map((o) => o.textContent))).toEqual([["Choose", ...Object.values(UNITS).map(([, many]) => many)], ["Choose", ...Object.values(HOW_OFTEN)]]);
  });
  test("each missing answer is asked for, then it is sent as typed and shown as stored", async () => {
    const sent = await open(has(food([])), has(food([WHEY, D3])));
    press("Add a supplement");
    for (const [label, value, asks] of [[WHAT, "Whey  Protein", "Say what it is, like whey protein."], [DOSE, "1", "Dose: use a number, like 5, 2.5 or 60,000."], [UNIT, "scoop", "Choose the unit of the dose."], [OFTEN, "daily", "Choose how often you take it."]]) {
      press(ADD);
      expect(alerts()).toEqual([asks]);
      type(label, value);
      expect(alerts()).toEqual([]);
    }
    type(NAME, " MuscleBlaze  Biozyme ");
    press(ADD);
    expect(lines()).toEqual(["MuscleBlaze Biozyme (whey protein): 1 scoop, daily"]);
    expect(document.activeElement).toBe(button("Add a supplement"));
    press("Add a supplement");
    expect(typed()).toEqual(["", "", "", "", ""]);
    fill("vitamin D3", "", "60,000", "IU", "monthly");
    expect(fireEvent.keyDown(field(DOSE), { key: "Enter" })).toBe(false); // adds it, and never sends the form
    expect(lines()).toEqual(["MuscleBlaze Biozyme (whey protein): 1 scoop, daily", "vitamin D3: 60,000 IU, monthly"]);
    expect(sent()).toEqual([]);
    press("Save");
    expect([...(await card()).querySelectorAll("p")].map((p) => p.textContent).slice(-2)).toEqual(["You take: MuscleBlaze Biozyme (whey protein): 1 scoop, daily", "You take: vitamin D3: 60,000 IU, monthly"]);
    expect(sent()).toEqual([[WHEY, D3]]);
    expect(text()).not.toMatch(/too much|high dose|safe|recommended/i);
  });
  test("one not finished stops the save and stays; cancelled, the rest is saved", async () => {
    const sent = await open(has(food([WHEY])), has(food([WHEY])));
    press("Add a supplement");
    type(WHAT, "creatine");
    press("Save");
    expect(alerts()).toEqual(["You started a supplement but didn't finish it. Finish it, or tap Cancel under it."]);
    expect([sent(), field(WHAT).value]).toEqual([[], "creatine"]);
    press("Cancel");
    expect(alerts()).toEqual([]);
    expect(document.activeElement).toBe(button("Add a supplement"));
    press("Save");
    await card();
    expect(sent()).toEqual([[WHEY]]);
  });
  test("what is typed stays while an earlier step is changed", async () => {
    await open(has(food([])));
    press("Add a supplement");
    type(WHAT, "creatine");
    press("Change your goal");
    press("Keep it as it was");
    expect(field(WHAT).value).toBe("creatine");
  });
  test("a product that belongs in chat: said with a link, and the list stays", async () => {
    await open(has(food([])), [422, { detail: { code: "say_it_in_chat", message: "Tell the coach" } }]);
    press("Add a supplement");
    fill("fat burner", "", "2", "capsule", "daily");
    press(ADD);
    press("Save");
    expect(within(await screen.findByRole("alert")).getByRole("link", { name: "Open the coach" })).toBeTruthy();
    expect(lines()).toEqual(["fat burner: 2 capsules, daily"]);
  });
  test("fifteen at most", async () => {
    await open(has(food(Array.from({ length: MOST_SUPPLEMENTS }, (_, i) => ({ ...WHEY, product_name: `Tub ${i}` })))));
    press("Add a supplement");
    expect([alerts(), screen.queryByLabelText(WHAT)]).toEqual([["You can add up to 15. Tell the coach about the others in chat."], null]);
    press("Remove Tub 3");
    expect(alerts()).toEqual([]);
    press("Add a supplement");
    expect(field(WHAT)).toBeTruthy();
  });
});

describe("changing", () => {
  test("opens as saved, changes that one alone and keeps its place", async () => {
    const sent = await open(has(food([D3, WHEY])), has(food([])));
    press("Change vitamin D3");
    expect(typed()).toEqual(["vitamin D3", "", "60000", "IU", "monthly"]);
    expect([button("Remove vitamin D3"), button("Change MuscleBlaze Biozyme"), button("Add a supplement")]).toEqual([null, null, null]);
    type(DOSE, "0.0025");
    type(UNIT, "mg");
    type(NAME, "Uprise");
    press("Change this supplement");
    expect(lines()).toEqual(["Uprise (vitamin d3): 0.0025 mg, monthly", "MuscleBlaze Biozyme (whey protein): 1 scoop, daily"]);
    press("Save");
    await card();
    expect(sent()).toEqual([[{ ...D3, product_name: "Uprise", dose_amount: 0.0025, dose_unit: "mg" }, WHEY]]);
  });
  test("Cancel changes nothing; Remove takes one off, and Keep it as it was puts it back", async () => {
    const sent = await open(has(food([D3, WHEY])));
    press("Change vitamin D3");
    type(DOSE, "5");
    press("Cancel");
    expect(lines()[0]).toBe("vitamin D3: 60,000 IU, monthly");
    button("Remove vitamin D3")!.focus();
    press("Remove vitamin D3");
    expect(lines()).toEqual(["MuscleBlaze Biozyme (whey protein): 1 scoop, daily"]);
    expect(document.activeElement).toBe(button("Add a supplement"));
    press("Keep it as it was");
    expect((await card()).textContent).toContain("You take: vitamin D3");
    expect(sent()).toEqual([]);
  });
});

describe("what is typed", () => {
  const draft = (over: Partial<Draft>): Draft => ({ was: null, what: "creatine", name: "", dose: "5", unit: "g", often: "daily", ...over });
  test.each([["5", 5], [" 2.5 ", 2.5], ["0.000001", 0.000001], ["60,000", 60000], ["1,00,000", 100000], ["100,000", 100000], ["1,500.5", 1500.5]])("dose %s", (dose, amount) => {
    expect(addSupplement([], draft({ dose }))).toEqual([{ product_name: "creatine", compound: "creatine", dose_amount: amount, dose_unit: "g", how_often: "daily" }]);
  });
  test.each(["", "1,5", "5 g", "-5", "5.", ".5", "1e3", "५", "0.0000001", "1,0000", "1000,000"])("dose %s is asked about", (dose) => {
    expect(addSupplement([], draft({ dose }))).toMatch(/^Dose: use a number, like/);
  });
  test.each(["0", "0.0", "100000.5", "1,00,001"])("dose %s is out of range", (dose) => {
    expect(addSupplement([], draft({ dose }))).toBe("Dose: use a number above 0, up to 1,00,000.");
  });
  test("names as on a label; others are refused here as by the server", () => {
    for (const what of ["Vitamin D3 60K", "Omega-3", "Zinc + Magnesium", "5-HTP", "B12 (methyl), 1/2", "x".repeat(60)]) expect(addSupplement([], draft({ what }))).toHaveLength(1);
    for (const bad of ["x", "x".repeat(61), "व्हे", "-zinc", "zinc 50%"]) {
      expect(addSupplement([], draft({ what: bad }))).toMatch(/^What it is: /);
      expect(addSupplement([], draft({ name: bad }))).toMatch(/^Name on the label: /);
    }
    expect(addSupplement([], draft({ name: "Baker\u2019s Zinc" }))).toMatchObject([{ product_name: "Baker's Zinc", compound: "creatine" }]);
  });
  test("each name once, in any case; two of a kind need their own label names", () => {
    const again = "Vitamin D3 is in your list already. Change it there, or give this one its own label name.";
    expect(addSupplement([D3], draft({ what: "Vitamin D3" }))).toBe(again);
    expect(addSupplement([WHEY, D3], draft({ was: WHEY.product_name, what: "Vitamin D3" }))).toBe(again);
    expect(addSupplement([D3], draft({ was: D3.product_name, what: "Vitamin D3" }))).toHaveLength(1);
    expect(addSupplement([D3], draft({ what: "vitamin D3", name: "Uprise" }))).toHaveLength(2);
  });
  test("one or many, and opening one gives back the same", () => {
    const words = (dose_amount: number, dose_unit: string, how_often: string) => supplementWords({ ...D3, dose_amount, dose_unit, how_often });
    expect([words(0.5, "tablet", "alternate_days"), words(1, "drop", "as_needed"), words(1.5, "scoop", "twice_daily"), words(5, "g", "fortnightly")])
      .toEqual(["vitamin D3: 0.5 tablet, every other day", "vitamin D3: 1 drop, when needed", "vitamin D3: 1.5 scoops, twice a day", "vitamin D3: 5 g, every two weeks"]);
    for (const s of [WHEY, D3, { ...WHEY, dose_amount: 0.000123 }]) expect(addSupplement([s], openDraft(s))).toEqual([s]);
  });
});

describe("told in chat", () => {
  const TOLD = [{ product_name: "Creatine" }, { product_name: "VITAMIN D3" }, { product_name: "Creatine" }];
  test("names only, without those in the list, and gone once added here", async () => {
    await open(has(food([D3], TOLD)));
    const said = "You told the coach you take: Creatine. To set a dose, add it here under the same name.";
    expect(text()).toContain(said);
    press("Add a supplement");
    fill("creatine", "", "5", "g", "daily");
    press(ADD);
    expect(text()).not.toContain("You told the coach you take");
    press("Remove creatine");
    expect(text()).toContain(said);
    press("Keep it as it was");
    expect((await card()).textContent).toContain("Supplements you told the coach: Creatine");
  });
  test("never listed in supportive mode: one could be a diet pill", async () => {
    await open(has(food([D3], TOLD), { weight_kg: null, weight_hidden: true }));
    expect(lines()).toHaveLength(1);
    expect(text()).not.toMatch(/creatine|told the coach/i);
    press("Keep it as it was");
    await card();
    expect(text()).not.toMatch(/creatine/i);
  });
  test("nothing told, nothing said", async () => {
    await open(has(food([])));
    expect(text()).not.toMatch(/told the coach/);
    press("Keep it as it was");
    expect((await card()).textContent).not.toMatch(/You take|told the coach|none.*supplement/i);
  });
});

describe("answers this version can't show", () => {
  test.each([{ dose_unit: "puff" }, { how_often: "hourly" }])("no form, or saving would lose it: %o", async (over) => {
    await open(has(food([{ ...WHEY, ...over }])));
    expect(text()).toContain("Update needed");
    expect([screen.queryByRole("form", { name: "Your food" }), button("Change your food")]).toEqual([null, null]);
  });
  test.each([[null], [[null]], [[{ ...WHEY, dose_amount: null }]], [[{ ...WHEY, dose_amount: "1" }]], [[{ ...WHEY, product_name: 1 }]], [[{ ...WHEY, compound: null }]], [[{ ...WHEY, dose_unit: null }]], [[{ ...WHEY, how_often: null }]]])("a problem, never an empty list: %o", async (list) => {
    await open(has(food(list)));
    expect(button("Try again")).toBeTruthy();
  });
  test.each([[null], [[{ product_name: null }]], [[null]]])("the same for what chat told: %o", async (told) => {
    await open(has(food([], told)));
    expect(button("Try again")).toBeTruthy();
  });
});

test("the units, how often and limits are the backend's", () => {
  const routes = readFileSync("../backend/app/api/routes.py", "utf8");
  const words = (name: string) => [...new RegExp(`${name}: Literal\\[([^\\]]*)\\]`).exec(routes)![1].matchAll(/"(\w+)"/g)].map((m) => m[1]);
  expect([words("dose_unit"), words("how_often")]).toEqual([Object.keys(UNITS), Object.keys(HOW_OFTEN)]);
  for (const line of ["dose_amount: float = Field(gt=0, le=100000)", `supplements: list[SupplementIn] = Field(default_factory=list, max_length=${MOST_SUPPLEMENTS})`, "min_length=2, max_length=60,", "pattern=r\"^[A-Za-z0-9][A-Za-z0-9 '&+.,()/-]*$\")"]) expect(routes).toContain(line);
});
