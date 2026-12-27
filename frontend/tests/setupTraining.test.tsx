// Step 3 of setting up: experience, days, minutes, place and home equipment.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, test, vi } from "vitest";
import SetupPage from "../app/setup/page";
import { readSession, saveSession } from "../lib/session";
import { KIT, MACHINES, readKit, type Training } from "../lib/setup";
import { api, fresh, router, SESSION } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
afterEach(() => vi.restoreAllMocks());
type Answer = Parameters<typeof api>[number];
const GOAL = { primary_goal: "fat_loss", secondary_goals: [], success: [], target_date: null };
const BODY = { height_cm: 163, weight_kg: 62.4, weighed: "morning_before_food", sex_for_energy: "female", waist_cm: null };
const HOME: Training = { experience: "beginner", training_days: 3, session_minutes: 45, training_location: "home", equipment: ["band", "dumbbell", "dumbbells"] };
const GYM: Training = { ...HOME, training_location: "gym", equipment: [] };
const has = (training: unknown, stage = training ? 3 : 2): Answer => [200, { onboarding_stage: stage, onboarding_stages: 5, goal: GOAL, body: BODY, training, food: null, health: null }];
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
const form = () => screen.queryByRole("form", { name: "Your training" });
const pick = (name: string | RegExp) => fireEvent.click(screen.getByLabelText(name));
const on = (name: string | RegExp) => screen.getByLabelText<HTMLInputElement>(name).checked;
const minutes = () => screen.getByLabelText<HTMLInputElement>(/How many minutes/);
const type = (v: string) => fireEvent.change(minutes(), { target: { value: v } });
const ticked = () => screen.queryAllByRole<HTMLInputElement>("checkbox").filter((b) => b.checked).map((b) => b.parentElement!.textContent);
const wrong = () => screen.getByRole("alert").textContent;
const saved = () => [...screen.getByRole("region", { name: "Your training" }).querySelectorAll("p")].map((p) => p.textContent);
const fill = (place: string) => { pick(/^Beginner/); pick("3"); type("45"); pick(place); };

describe("a first visit", () => {
  test("nothing is chosen, and what to have at home is asked only for home or both", async () => {
    await open(has(null));
    expect(screen.getByRole("heading", { name: "Step 3 of 5: Your training" })).toBeTruthy();
    expect(screen.getAllByRole<HTMLInputElement>("radio").map((r) => [r.parentElement!.textContent, r.checked])).toEqual([
      ["Beginner New to it, or coming back after a long break", false], ["Intermediate Training regularly, and sure of the main lifts", false], ["Advanced Several years of regular training", false],
      ...[1, 2, 3, 4, 5, 6, 7].map((n) => [String(n), false]), ["Gym", false], ["Home", false], ["Both", false]]);
    expect([minutes().value, screen.queryAllByRole("checkbox").length, button("Keep it as it was")]).toEqual(["", 0, null]);
    expect(text()).toContain("Include the warm-up.");
    pick("Gym");
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    for (const place of ["Home", "Both"]) {
      pick(place);
      expect(screen.getAllByRole("checkbox").map((b) => b.parentElement!.textContent)).toEqual([...Object.values(KIT), "None of these"]);
      expect(ticked()).toEqual([]);
    }
  });
  test("each missing answer is asked for in turn, and nothing is sent", async () => {
    const { sent } = await open(has(null));
    const steps: [() => void, string][] = [
      [() => {}, "Choose how much strength training you have done."], [() => pick(/^Advanced/), "Choose how many days a week you can train."],
      [() => pick("7"), "Minutes: Use a whole number, like 45."], [() => type("45.5"), "Minutes: Use a whole number, like 45."], [() => type("0"), "Minutes: Use 10 to 180."], [() => type("9"), "Minutes: Use 10 to 180."],
      [() => type("181"), "Minutes: Use 10 to 180."], [() => type(" 180 "), "Choose where you will train."], [() => pick("Home"), "Tick what you have at home, or \"None of these\"."],
      [() => pick("Both"), "Tick what you have at home, or \"None of these\"."]];
    for (const [now, said] of steps) {
      now();
      press("Save");
      expect(wrong()).toBe(said);
    }
    expect(sent()).toEqual([]);
    expect(text()).not.toMatch(/too many|rest day|at most/i); // 7 days: the plan explains it, not this page
  });
  test("a gym: saved whole, and shown as the server stored it", async () => {
    const { spy, sent } = await open(has(null), has(GYM));
    fill("Gym");
    press("Save");
    await screen.findByText(/Your answers are saved. The next step isn't in the app yet/);
    expect(sent()).toEqual([{ stage: "training", ...GYM }]);
    expect(spy.mock.calls[1][1]).toMatchObject({ headers: { Authorization: "Bearer tok-1" } });
    expect(saved()).toEqual(["3 days a week, 45 minutes each", "Experience: Beginner", "Where: Gym"]);
    expect(form()).toBeNull();
    expect(localStorage.length).toBe(1);
  });
  test("a home with equipment", async () => {
    const { sent } = await open(has(null), has({ ...HOME, training_location: "both", training_days: 1 }));
    fill("Both");
    pick("A pair of dumbbells");
    pick("Resistance band");
    pick("Bench");
    pick("Bench");
    press("Save");
    await screen.findByRole("region", { name: "Your training" });
    expect(sent()[0].equipment).toEqual(["dumbbells", "band"]);
    expect(saved()).toEqual(["1 day a week, 45 minutes each", "Experience: Beginner", "Where: Gym and home", "At home: resistance band, a pair of dumbbells"]);
  });
  test("\"None of these\" is an answer, and never stands beside equipment", async () => {
    const { sent } = await open(has(null), has({ ...HOME, equipment: [] }));
    fill("Home");
    pick("Bench");
    pick("None of these");
    expect(ticked()).toEqual(["None of these"]);
    pick("Squat rack");
    expect(ticked()).toEqual(["Squat rack"]);
    pick("None of these");
    press("Save");
    await screen.findByRole("region", { name: "Your training" });
    expect(sent()[0]).toMatchObject({ training_location: "home", equipment: [] });
    expect(saved().at(-1)).toBe("At home: no equipment");
  });
  test("equipment ticked before switching to the gym is not sent", async () => {
    const { sent } = await open(has(null), has(GYM));
    fill("Home");
    pick("Bench");
    pick("Gym");
    press("Save");
    await screen.findByRole("region", { name: "Your training" });
    expect(sent()[0].equipment).toEqual([]);
  });
});

describe("changing it", () => {
  test("opens with what is saved, the pair without the single one the server adds, and can be left as it was", async () => {
    const { sent } = await open(has(HOME));
    press("Change your training");
    expect([on(/^Beginner/), on("3"), minutes().value, on("Home"), ticked()]).toEqual([true, true, "45", true, ["A pair of dumbbells", "Resistance band"]]);
    pick("Both");
    press("Keep it as it was");
    expect(saved()).toContain("Where: Home");
    expect(sent()).toEqual([]);
  });
  test("no equipment, answered before, is still ticked", async () => {
    await open(has({ ...HOME, equipment: [] }));
    press("Change your training");
    expect(ticked()).toEqual(["None of these"]);
  });
  test("from a gym, home equipment is a new question", async () => {
    await open(has(GYM));
    press("Change your training");
    expect(text()).not.toContain("takes your home equipment off");
    pick("Home");
    expect(ticked()).toEqual([]);
  });
  test("to a gym: says first that the home equipment goes", async () => {
    await open(has(HOME));
    press("Change your training");
    expect(text()).not.toContain("takes your home equipment off");
    pick("Gym");
    expect(text()).toContain("Saving this takes your home equipment off your answers.");
  });
});

describe("told to the coach before this step", () => {
  test("what was told is shown, and the step still has to be answered", async () => {
    await open(has({ experience: null, training_days: null, session_minutes: null, training_location: "home", equipment: [] }, 2));
    expect([on("Home"), ticked(), minutes().value]).toEqual([true, [], ""]); // nothing told is not "none"
    cleanup();
    await open(has(HOME, 2));
    expect(form()).toBeTruthy();
    expect(button("Keep it as it was")).toBeNull();
  });
  test("a part that is missing later is asked for again, with the rest filled in", async () => {
    await open(has({ ...HOME, session_minutes: null }));
    expect([on(/^Beginner/), minutes().value, button("Keep it as it was")]).toEqual([true, "", null]);
  });
  test("a kettlebell is named, and left out, because the server would refuse it", async () => {
    const { sent } = await open(has({ ...HOME, equipment: ["band", "kettlebell"] }), has({ ...HOME, equipment: ["band"] }));
    expect(saved().at(-1)).toBe("At home: resistance band");
    press("Change your training");
    expect(text()).toContain("You also told us about: kettlebell. No exercise here uses it, so saving takes it off your answers.");
    expect(ticked()).toEqual(["Resistance band"]);
    press("Save");
    await screen.findByRole("region", { name: "Your training" });
    expect(sent()[0].equipment).toEqual(["band"]);
  });
  test("a machine at home is kept, and can be taken off", async () => {
    const { sent } = await open(has({ ...HOME, equipment: ["cable_machine"] }), has({ ...HOME, equipment: ["cable_machine"] }));
    press("Change your training");
    expect(ticked()).toEqual(["Cable machine"]);
    pick("Cable machine");
    expect(ticked()).toEqual([]);
    pick("Cable machine");
    press("Save");
    await screen.findByRole("region", { name: "Your training" });
    expect(sent()[0].equipment).toEqual(["cable_machine"]);
  });
  test.each([{ experience: "true_beginner" }, { training_location: "park" }])("an answer this version has no words for shows no form: %o", async (over) => {
    await open(has({ ...HOME, ...over }));
    expect(text()).toContain("Update needed");
    expect(form()).toBeNull();
  });
});

describe("with the other steps", () => {
  test("what is typed here stays while step 1 or 2 is changed", async () => {
    await open(has(null));
    fill("Home");
    pick("Bench");
    for (const other of ["Change your goal", "Change your answers"]) {
      press(other);
      expect(form()).toBeNull();
      press("Keep it as it was");
      expect([on(/^Beginner/), minutes().value, ticked()]).toEqual([true, "45", ["Bench"]]);
    }
  });
  test("a refusal of step 2 is not said here as well", async () => {
    await open(has(null), [422, { detail: [] }]);
    press("Change your answers");
    press("Save");
    await screen.findByRole("alert");
    expect(document.querySelectorAll('[role="alert"]')).toHaveLength(1);
  });
  test.each<[Answer, RegExp]>([["down", /can't tell whether this was saved/], [[409, { detail: "changed in chat at the same moment: send it again" }], /changed somewhere else/], [[422, { detail: "unknown equipment: ['x']" }], /check your answers/]])(
    "not saved: said, kept, and the same goes again", async (answer, said) => {
      const { sent } = await open(has(null), answer, has(GYM));
      fill("Gym");
      press("Save");
      expect((await screen.findByRole("alert")).textContent).toMatch(said);
      expect([on(/^Beginner/), minutes().value]).toEqual([true, "45"]);
      press("Save");
      await screen.findByRole("region", { name: "Your training" });
      expect(sent()[1]).toEqual(sent()[0]);
    });
  test("an ended sign-in goes to sign in", async () => {
    await open(has(null), [401, { detail: "session expired or signed out" }]);
    fill("Gym");
    press("Save");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
  });
  test.each([undefined, { ...HOME, equipment: null }, { ...HOME, training_days: "3" }, { ...HOME, experience: 1 }])("an answer that can't be read is a problem, never an empty form: %o", async (t) => {
    await open(has(t, 3));
    expect(form()).toBeNull();
    expect(button("Try again")).toBeTruthy();
  });
});

test("the equipment words are the backend's, every one", () => {
  const file = readFileSync("../backend/app/domain/library.py", "utf8");
  const words = [.../^EQUIPMENT = \(([^)]*)\)/m.exec(file)![1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]);
  expect([...Object.keys(KIT), ...Object.keys(MACHINES)].sort()).toEqual(words.filter((w) => w !== "none").sort());
  expect(readKit(["dumbbell"])).toEqual({ known: ["dumbbell"], other: [] });
});
test("a level's meaning stands on its own line, and seven days fit small tiles", () => {
  const css = readFileSync("components/TrainingStageForm.module.css", "utf8");
  expect(css).toContain("fieldset.wide > div { grid-template-columns: 1fr; }");
  expect(css).toContain(".wide strong { display: block; }");
  expect(css).toContain("minmax(64px, 1fr)");
});
