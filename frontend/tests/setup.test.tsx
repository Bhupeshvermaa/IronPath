import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import SetupPage from "../app/setup/page";
import { readSession, saveSession } from "../lib/session";
import { GOALS, SEX, SUCCESS, WEIGHED } from "../lib/setup";
import { api, fresh, router, SESSION } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });
type Answer = Parameters<typeof api>[number];
const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.queryByRole("button", { name }) as HTMLButtonElement | null;
const press = (name: string) => fireEvent.click(button(name)!);
const group = (name: RegExp) => within(screen.getByRole("group", { name }));
const main = (name: string) => group(/main goal/).getByRole("radio", { name }) as HTMLInputElement;
const other = (name: string) => group(/other goals/).queryByRole("checkbox", { name }) as HTMLInputElement | null;
const success = (name: string) => group(/success/).getByRole("checkbox", { name }) as HTMLInputElement;
const date = () => screen.getByLabelText(/date you're working towards/) as HTMLInputElement;
const alert = async () => (await screen.findByRole("alert")).textContent!;

const GOAL = { primary_goal: "fat_loss", secondary_goals: ["strength"], success: ["smaller_waist", "more_energy"], target_date: "2027-06-01" };
const has = (goal: unknown, stage = goal ? 1 : 0, body: unknown = null): Answer => [200, { onboarding_stage: stage, onboarding_stages: 5, goal, body, training: null, food: null, health: null }];
async function open(...answers: Answer[]) {
  saveSession(SESSION);
  const spy = api(...answers);
  render(<SetupPage />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  const sent = () => spy.mock.calls.filter(([, i]) => i.method === "PATCH").map(([, i]) => JSON.parse(i.body as string));
  return { spy, sent };
}

test("signed out: goes to sign in and asks the server nothing", async () => {
  const spy = api();
  render(<SetupPage />);
  await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
  expect(spy).not.toHaveBeenCalled();
});
test("a first visit: nothing is chosen for the user, and nothing is sent without a main goal", async () => {
  const { sent } = await open(has(null));
  expect(text()).toContain("Step 1 of 5: Your goal");
  expect(screen.getAllByRole("radio").map((r) => r.parentElement!.textContent)).toEqual(Object.values(GOALS));
  expect([...screen.getAllByRole("radio"), ...screen.getAllByRole("checkbox")].some((x) => (x as HTMLInputElement).checked)).toBe(false);
  expect(date().value).toBe("");
  expect(button("Keep it as it was")).toBeNull();
  fireEvent.submit(screen.getByRole("form"));
  await act(async () => {});
  expect(sent()).toEqual([]);
  expect(text()).not.toMatch(/kcal|calorie|\bkg\b/i);
});
test("only a main goal: the rest is sent as left out", async () => {
  const { spy, sent } = await open(has(null), has({ primary_goal: "endurance", secondary_goals: [], success: [], target_date: null }));
  fireEvent.click(main("Improve endurance"));
  press("Save");
  await screen.findByRole("heading", { name: "Step 2 of 5: Your body" });
  expect(sent()).toEqual([{ stage: "goal", primary_goal: "endurance", secondary_goals: [], success: [], target_date: null }]);
  expect(spy.mock.calls[1][0]).toBe("http://127.0.0.1:8000/api/v1/profile");
  expect(spy.mock.calls[1][1]).toMatchObject({ headers: { Authorization: "Bearer tok-1" } });
  expect(text()).not.toMatch(/Also:|Success:|Working towards/);
  expect(localStorage.length).toBe(1); // the sign-in alone
});
test("every answer, in the order ticked, and what the server stored is shown", async () => {
  const { sent } = await open(has(null), has(GOAL));
  fireEvent.click(main("Lose fat"));
  fireEvent.click(other("Get stronger")!);
  fireEvent.click(other("Improve endurance")!);
  fireEvent.click(other("Build muscle")!);
  fireEvent.click(other("Improve endurance")!); // off again
  fireEvent.click(success("More energy"));
  fireEvent.click(success("Smaller waist"));
  fireEvent.change(date(), { target: { value: "2027-06-01" } });
  press("Save");
  await screen.findByText("Also: Get stronger");
  expect(sent()).toEqual([{ stage: "goal", primary_goal: "fat_loss", secondary_goals: ["strength", "muscle_gain"], success: ["more_energy", "smaller_waist"], target_date: "2027-06-01" }]);
  expect(screen.getByText("Lose fat")).toBeTruthy();
  expect(screen.getByText("Success: Smaller waist, More energy")).toBeTruthy();
  expect(screen.getByText("Working towards: 1 June 2027")).toBeTruthy();
});
test("the main goal is never also an other goal, and three others are the most", async () => {
  const { sent } = await open(has(null), has(GOAL));
  fireEvent.click(main("Lose fat"));
  expect(other("Lose fat")).toBeNull();
  for (const g of ["Get stronger", "Build muscle", "General fitness"]) fireEvent.click(other(g)!);
  expect(other("Improve endurance")!.disabled).toBe(true);
  expect(other("Get stronger")!.disabled).toBe(false);
  fireEvent.click(main("Get stronger")); // it was another goal: now the main one alone
  expect(other("Improve endurance")!.disabled).toBe(false);
  press("Save");
  await waitFor(() => expect(sent()).toEqual([{ stage: "goal", primary_goal: "strength", secondary_goals: ["muscle_gain", "general_fitness"], success: [], target_date: null }]));
});

describe("coming back", () => {
  test("the saved answers are shown, and Change starts from them", async () => {
    const { sent } = await open(has(GOAL), has({ ...GOAL, primary_goal: "recomposition", secondary_goals: [], target_date: null }));
    expect(screen.queryByRole("form", { name: "Your goal" })).toBeNull();
    press("Change your goal");
    expect([main("Lose fat").checked, other("Get stronger")!.checked, success("Smaller waist").checked, success("More energy").checked, success("How I look").checked, date().value])
      .toEqual([true, true, true, true, false, "2027-06-01"]);
    fireEvent.click(main("Lose fat and build muscle"));
    fireEvent.click(other("Get stronger")!);
    fireEvent.change(date(), { target: { value: "" } });
    press("Save");
    await waitFor(() => expect(screen.queryByRole("form", { name: "Your goal" })).toBeNull());
    expect(sent()).toEqual([{ stage: "goal", primary_goal: "recomposition", secondary_goals: [], success: ["smaller_waist", "more_energy"], target_date: null }]);
    expect(text()).not.toMatch(/Also:|Working towards/);
  });
  test("Keep it as it was sends nothing, and an old refusal is gone", async () => {
    const { spy } = await open(has(GOAL), [422, { detail: "the target date must be after today" }]);
    press("Change your goal");
    press("Save");
    await screen.findByRole("alert");
    press("Keep it as it was");
    expect(screen.getByText("Also: Get stronger")).toBeTruthy();
    press("Change your goal");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(spy).toHaveBeenCalledTimes(2);
  });
  test.each([
    [{ ...GOAL, primary_goal: "marathon" }], [{ ...GOAL, secondary_goals: ["toString"] }], [{ ...GOAL, success: ["thinner"] }],
  ])("an answer this version doesn't know (%#): no form, so nothing can replace it", async (goal) => {
    await open(has(goal));
    expect(text()).toContain("Update needed");
    expect(button("Change your goal")).toBeNull();
    expect(screen.queryByRole("form")).toBeNull();
    expect(text()).not.toMatch(/marathon|thinner|toString/);
  });
  test.each([
    [{}], [{ onboarding_stage: 1, onboarding_stages: 5 }], [{ onboarding_stages: 5, goal: null, body: null }], [{ onboarding_stage: 0, goal: null, body: null }],
    [{ onboarding_stage: 1, onboarding_stages: 5, goal: { primary_goal: "strength" }, body: null }],
    [{ onboarding_stage: 1, onboarding_stages: 5, goal: { ...GOAL, target_date: "soon" }, body: null }],
    [{ onboarding_stage: 1, onboarding_stages: 5, goal: { primary_goal: "strength", target_date: null }, body: null }],
    [{ onboarding_stage: 2, onboarding_stages: 5, goal: GOAL }],
    [{ onboarding_stage: 2, onboarding_stages: 5, goal: GOAL, body: { height_cm: 163 } }],
    [{ onboarding_stage: 2, onboarding_stages: 5, goal: GOAL, body: { height_cm: 163, weight_kg: "62", weighed: "other", sex_for_energy: "male", waist_cm: null } }],
    [{ onboarding_stage: 2, onboarding_stages: 5, goal: GOAL, body: { height_cm: 163, weight_kg: 62, weighed: 1, sex_for_energy: "male", waist_cm: null } }],
  ])("an answer that can't be read (%#) is never shown as an empty form", async (answer) => {
    await open([200, answer]);
    expect(await alert()).toContain("can't read the answer");
    expect(screen.queryByRole("form")).toBeNull();
  });
});

describe("all five steps answered", () => {
  test("the goal without a form, and the way to the coach", async () => {
    await open(has(GOAL, 5));
    expect(text()).toContain("You've answered all 5 steps");
    expect(screen.getByText("Also: Get stronger")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the coach" }).getAttribute("href")).toBe("/coach");
    expect(button("Change your goal")).toBeNull();
    expect(screen.queryByRole("form")).toBeNull();
  });
  test("with no goal left, still no form", async () => {
    await open(has(null, 5));
    expect(screen.queryByRole("form")).toBeNull();
    expect(screen.getByRole("link", { name: "Open the coach" })).toBeTruthy();
  });
  test("finished in another tab meanwhile: what the server has is loaded", async () => {
    await open(has(GOAL), [409, { detail: "onboarding is finished: make changes in chat" }], has({ ...GOAL, secondary_goals: [] }, 5));
    press("Change your goal");
    press("Save");
    await screen.findByText(/You've answered all 5 steps/);
    expect(text()).not.toContain("Also:");
  });
});

describe("a save that fails", () => {
  const KEPT = () => expect([main("Get stronger").checked, success("Better fitness").checked, date().value]).toEqual([true, true, "2020-01-01"]);
  test.each([
    [[422, { detail: "the target date must be after today" }], /must be after today/],
    [[422, { detail: [{ loc: ["body"] }] }], /check your answers/],
    [[409, { detail: "changed in chat at the same moment: send it again" }], /changed somewhere else/],
    [[500, {}], /can't tell whether this was saved/],
    ["down", /can't tell whether this was saved/],
    [[200, {}], /can't tell whether this was saved/],
  ] as [Answer, RegExp][])("%#: said, the answers stay, and they can be sent again", async (answer, said) => {
    const { sent } = await open(has(null), answer, has(GOAL));
    fireEvent.click(main("Get stronger"));
    fireEvent.click(success("Better fitness"));
    fireEvent.change(date(), { target: { value: "2020-01-01" } }); // the server decides, never this device's clock
    press("Save");
    expect(await alert()).toMatch(said);
    KEPT();
    press("Save");
    await screen.findByRole("heading", { name: "Step 2 of 5: Your body" });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(sent()[1]).toEqual(sent()[0]);
  });
  test("this device's clock never stops a date", async () => {
    await open(has(null));
    expect([date().min, date().max]).toEqual(["", ""]);
  });
  test("an ended sign-in goes to sign in", async () => {
    await open(has(null), [401, { detail: "session expired or signed out" }]);
    fireEvent.click(main("Get stronger"));
    press("Save");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
  });
  test("an old refusal is gone while the next try is on its way", async () => {
    await open(has(null), [422, { detail: "the target date must be after today" }], has(GOAL));
    fireEvent.click(main("Get stronger"));
    press("Save");
    await screen.findByRole("alert");
    press("Save");
    expect(screen.queryByRole("alert")).toBeNull();
    await screen.findByRole("heading", { name: "Step 2 of 5: Your body" });
  });
  test("a double tap sends once", async () => {
    const { sent } = await open(has(null), has(GOAL));
    fireEvent.click(main("Lose fat"));
    const go = button("Save")!;
    act(() => { go.click(); go.click(); });
    await screen.findByRole("heading", { name: "Step 2 of 5: Your body" });
    expect(sent()).toHaveLength(1);
  });
});

test("coming back to the tab never clears what is being chosen", async () => {
  const { spy } = await open(has(null));
  fireEvent.click(main("Lose fat"));
  await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
  expect(main("Lose fat").checked).toBe(true);
  expect(spy).toHaveBeenCalledTimes(1);
});
test("the labels are the approved ones", () => {
  expect(Object.values(GOALS)).toEqual(["Lose fat", "Lose fat and build muscle", "Build muscle", "Get stronger", "Improve endurance", "General fitness"]);
  expect(Object.values(SUCCESS)).toEqual(["Smaller waist", "Getting stronger", "More energy", "Better fitness", "How I look"]);
});

describe("step 2, the body", () => {
  const BODY = { height_cm: 163, weight_kg: 62.4, weighed: "morning_before_food", sex_for_energy: "female", waist_cm: 78 };
  const type = (label: RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  const box = (label: RegExp) => (screen.getByLabelText(label) as HTMLInputElement).value;
  const radio = (name: string) => screen.getByRole("radio", { name }) as HTMLInputElement;
  const fill = () => {
    type(/Height/, "163");
    type(/Weight in kg/, "62.4");
    fireEvent.click(radio("Morning, before food"));
    fireEvent.click(radio("Female"));
  };
  const bodyForm = () => screen.queryByRole("form", { name: "Your body" });

  test("a first visit: empty, nothing chosen, and no verdict on any number", async () => {
    await open(has(GOAL));
    expect(screen.getByText("Lose fat")).toBeTruthy();
    expect([box(/Height/), box(/Weight in kg/), box(/Waist/)]).toEqual(["", "", ""]);
    expect(screen.getAllByRole("radio").map((r) => [r.parentElement!.textContent, (r as HTMLInputElement).checked]))
      .toEqual([["cm", true], ["ft and in", false], ...[...Object.values(WEIGHED), ...Object.values(SEX)].map((w) => [w, false])]); // the unit is no answer
    expect(button("Keep it as it was")).toBeNull();
    expect(text()).toContain("saved under today's date");
    fill();
    expect(text()).not.toMatch(/bmi|kcal|calorie|overweight|healthy/i);
  });
  test("saved as a whole, then what the server stored is shown", async () => {
    const { spy, sent } = await open(has(GOAL), has(GOAL, 2, BODY));
    fill();
    type(/Waist/, " 78 ");
    press("Save");
    await screen.findByRole("heading", { name: "Step 3 of 5: Your training" });
    expect(sent()).toEqual([{ stage: "body", ...BODY }]);
    expect(spy.mock.calls[1][1]).toMatchObject({ headers: { Authorization: "Bearer tok-1" } });
    expect([...screen.getByRole("region", { name: "Your body" }).querySelectorAll("p")].map((p) => p.textContent))
      .toEqual(["Height: 163 cm", "Weight: 62.4 kg, in the morning before food", "Waist: 78 cm", "Formula for energy needs: Female"]);
    expect(bodyForm()).toBeNull();
    expect(localStorage.length).toBe(1);
  });
  test("the waist can be left out, and taken back later", async () => {
    const { sent } = await open(has(GOAL, 2, BODY), has(GOAL, 2, { ...BODY, waist_cm: null, weighed: "other" }));
    press("Change your answers");
    expect([box(/Height/), box(/Weight in kg/), box(/Waist/), radio("Morning, before food").checked, radio("Female").checked]).toEqual(["163", "62.4", "78", true, true]);
    type(/Waist/, " ");
    fireEvent.click(radio("Another time"));
    press("Save");
    await waitFor(() => expect(bodyForm()).toBeNull());
    expect(sent()).toEqual([{ stage: "body", ...BODY, waist_cm: null, weighed: "other" }]);
    expect(text()).toContain("Weight: 62.4 kg");
    expect(text()).not.toMatch(/Waist|before food/);
  });
  test.each([
    [/Height/, "", /^Height: Use a number, like 163/], [/Height/, "5.4", /^Height: Use 120 to 230 cm/], [/Height/, "231", /^Height: Use 120 to 230/], [/Height/, "163.25", /^Height: Use at most 1 decimal/],
    [/Weight in kg/, "29.9", /^Weight: Use 30 to 300 kg/], [/Weight in kg/, "301", /^Weight: Use 30 to 300/], [/Weight in kg/, "sixty", /^Weight: Use a number, like 71.4/],
    [/Waist/, "39", /^Waist: Use 40 to 200 cm/], [/Waist/, "201", /^Waist: Use 40 to 200/],
  ])("%s %s: said, and nothing is sent", async (label, typed, said) => {
    const { spy } = await open(has(GOAL));
    fill();
    type(label, typed);
    press("Save");
    expect(await alert()).toMatch(said);
    expect(spy).toHaveBeenCalledTimes(1);
  });
  test("the limits themselves are taken, and a mistake is gone once put right", async () => {
    const { sent } = await open(has(GOAL), has(GOAL, 2, BODY));
    fill();
    type(/Height/, "119");
    press("Save");
    await screen.findByRole("alert");
    type(/Height/, "120");
    type(/Weight in kg/, "300");
    type(/Waist/, "40");
    press("Save");
    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() => expect(sent()).toMatchObject([{ height_cm: 120, weight_kg: 300, waist_cm: 40 }]));
  });
  test.each([["Morning, before food", /when you weighed/], ["Female", /formula/]])("without %s nothing is sent", async (left, said) => {
    const { spy } = await open(has(GOAL));
    type(/Height/, "163");
    type(/Weight in kg/, "62.4");
    for (const name of ["Morning, before food", "Female"]) if (name !== left) fireEvent.click(radio(name));
    fireEvent.submit(bodyForm()!);
    expect(await alert()).toMatch(said);
    expect(spy).toHaveBeenCalledTimes(1);
  });

  describe("supportive mode", () => {
    const HIDDEN = { ...BODY, weight_kg: null, weight_hidden: true };
    test("the weight is said to be saved, never shown, and typed again for a change", async () => {
      const { sent } = await open(has(GOAL, 2, HIDDEN), has(GOAL, 2, HIDDEN));
      expect(screen.getByText("Weight: saved")).toBeTruthy(); // that alone
      expect(text()).not.toMatch(/\bkg\b|62/);
      press("Change your answers");
      expect(box(/Weight in kg/)).toBe("");
      expect(text()).toContain("Your saved weight isn't shown here");
      expect(text()).not.toContain("today's date");
      press("Save");
      expect(await alert()).toMatch(/^Weight:/);
      type(/Weight in kg/, "61");
      press("Save");
      await screen.findByRole("heading", { name: "Step 3 of 5: Your training" });
      expect(sent()).toEqual([{ stage: "body", ...BODY, weight_kg: 61 }]);
      expect(text()).not.toMatch(/61/);
    });
  });

  test.each([
    ["the weight was removed on the log page", { ...BODY, weight_kg: null, weighed: null }],
    ["no height", { ...BODY, height_cm: null }], ["no formula", { ...BODY, sex_for_energy: null }],
  ])("%s: asked again, with the rest kept", async (_n, body) => {
    await open(has(GOAL, 2, body));
    expect(bodyForm()).toBeTruthy();
    expect(button("Keep it as it was")).toBeNull();
    expect([box(/Height/), box(/Weight in kg/), box(/Waist/)]).toEqual([body.height_cm === null ? "" : "163", body.weight_kg === null ? "" : "62.4", "78"]);
  });
  test("the weight was removed in another tab while the goal was changed: it is asked for again", async () => {
    await open(has(GOAL, 2, BODY), has(GOAL, 2, { ...BODY, weight_kg: null, weighed: null }));
    press("Change your goal");
    press("Save");
    await waitFor(() => expect(bodyForm()).toBeTruthy());
    expect([box(/Height/), box(/Weight in kg/)]).toEqual(["163", ""]);
  });
  test("a weight kept under another kind on the log page is shown, and the kind is asked for on a change", async () => {
    await open(has(GOAL, 2, { ...BODY, weighed: null }));
    expect(text()).toContain("Weight: 62.4 kg");
    press("Change your answers");
    expect([radio("Morning, before food").checked, radio("Another time").checked]).toEqual([false, false]);
  });
  test.each([[{ ...BODY, sex_for_energy: "x1" }], [{ ...BODY, weighed: "midnight" }]])("an answer this version doesn't know (%#): no form for it", async (body) => {
    await open(has(GOAL, 2, body));
    expect(text()).toContain("Update needed");
    expect(bodyForm()).toBeNull();
    expect(button("Change your answers")).toBeNull();
    expect(text()).not.toMatch(/x1|midnight/);
  });

  test("changing the goal on the way keeps what was typed for the body", async () => {
    const { sent } = await open(has(GOAL), has({ ...GOAL, primary_goal: "endurance" }));
    fill();
    press("Change your goal");
    expect(bodyForm()).toBeNull(); // behind the goal
    fireEvent.click(main("Improve endurance"));
    press("Save");
    await screen.findByText("Improve endurance");
    expect(sent()).toMatchObject([{ stage: "goal" }]);
    expect([box(/Height/), box(/Weight in kg/), radio("Female").checked]).toEqual(["163", "62.4", true]);
  });
  test.each([
    [[500, {}], /can't tell whether this was saved/], ["down", /can't tell whether this was saved/],
    [[422, { detail: [{ loc: ["body"] }] }], /check your answers/], [[409, { detail: "changed in chat at the same moment: send it again" }], /changed somewhere else/],
  ] as [Answer, RegExp][])("not saved (%#): said, kept, and the same goes again", async (answer, said) => {
    const { sent } = await open(has(GOAL), answer, has(GOAL, 2, BODY));
    fill();
    press("Save");
    expect(await alert()).toMatch(said);
    press("Save");
    await screen.findByRole("heading", { name: "Step 3 of 5: Your training" });
    expect(sent()[1]).toEqual(sent()[0]);
  });
  test("Keep it as it was sends nothing", async () => {
    const { spy } = await open(has(GOAL, 2, BODY));
    press("Change your answers");
    type(/Height/, "170");
    press("Keep it as it was");
    expect(text()).toContain("Height: 163 cm");
    press("Change your answers");
    expect(box(/Height/)).toBe("163");
    expect(spy).toHaveBeenCalledTimes(1);
  });
  test("while the body is being saved the goal can't be opened, so an error never lands on the wrong form", async () => {
    await open(has(GOAL), [500, {}]);
    fill();
    press("Save");
    expect(button("Change your goal")!.disabled).toBe(true);
    await screen.findByRole("alert");
    expect(button("Change your goal")!.disabled).toBe(false);
  });
});
