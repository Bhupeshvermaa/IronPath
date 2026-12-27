// Stage 6 of setting up: the estimates, the suggested targets, the training week, and starting them. The server decides, the page shows.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { describe, expect, test, vi } from "vitest";
import SetupPage from "../app/setup/page";
import { readCopy, saveCopy } from "../lib/copy";
import { longDay } from "../lib/day";
import { ACTIVE, ASSESSMENT_STATES, canStart, MISSING, missingWords, MOST_STEPS, type PlanExercise, readAnswers, setsWords, type Start, TRAINING_STATES } from "../lib/plan";
import { saveSession } from "../lib/session";
import { api, assessment, fresh, NO_FIGURES, noWeek, router, SESSION, training } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
type Answer = Parameters<typeof api>[number];
const PROFILE: Answer = [200, { onboarding_stage: 5, onboarding_stages: 5, goal: { primary_goal: "strength", secondary_goals: [], success: [], target_date: null }, body: null, training: null, food: null, health: { parq: {}, needs_doctor_clearance: false } }];
const has = (a: object = {}, t: object = training()): Answer[] => [[200, assessment(a)], [200, t]];
const NEW = has({ state: "not_started", ...NO_FIGURES, inputs: { occupation_activity: null, avg_steps: null } }, noWeek("not_started"));
const OK: Answer = [200, {}];
const refuse = (code: string, over: object = {}): Answer => [409, { detail: { code, message: "SERVER WORDS", ...over } }];
async function open(...answers: Answer[]) {
  saveSession(SESSION);
  const spy = api(PROFILE, ...answers);
  render(<SetupPage />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  return () => spy.mock.calls.filter(([, i]) => i.method === "POST").map(([url, i]) => [url.split("/plan/")[1], i.body === undefined ? undefined : JSON.parse(i.body as string)]);
}
const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.queryByRole<HTMLButtonElement>("button", { name });
const press = (name: string) => fireEvent.click(button(name)!);
const region = (name: string) => screen.queryByRole("region", { name });
const alerts = () => screen.queryAllByRole("alert").map((a) => a.textContent);
const steps = () => screen.getByLabelText<HTMLInputElement>(/How many steps/);
const type = (value: string) => fireEvent.change(steps(), { target: { value } });
const pick = (k: string) => fireEvent.click(screen.getByLabelText(new RegExp(`^${ACTIVE[k][0]}`)));
const idle = () => waitFor(() => expect(document.querySelectorAll("button:disabled")).toHaveLength(0));
const START = "Start my plan", WORK = "Work it out", AGAIN = "Work it out again", CHANGE = "Change how active your day is", KEEP = "Keep it as it was", WEEK = "Your training week", TARGETS = "Daily targets", EST = "Your estimates";
const FIGURE = /kcal|\d ?g\b|calorie/i;

describe("the two questions", () => {
  test("nothing is chosen, one is asked for, and both are sent; then the targets and the week are here", async () => {
    const sent = await open(...NEW, OK, OK, ...has());
    expect(document.querySelectorAll("input:checked")).toHaveLength(0);
    expect(steps().value).toBe("");
    expect(button(START)).toBeNull();
    expect(text()).not.toMatch(FIGURE);
    press(WORK);
    expect(alerts()).toEqual(["Please answer: how active is your day?"]);
    pick("light");
    expect(alerts()).toEqual([]);
    type("8,000");
    press(WORK);
    await screen.findByRole("button", { name: START });
    await idle();
    expect(sent()).toEqual([["assessment", { occupation_activity: "light", avg_steps: 8000 }], ["training", undefined]]);
    expect(screen.queryByRole("form")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Your starting point" }));
  });
  test("steps are optional, and a wrong number is said", () => {
    expect(readAnswers("heavy", " ")).toEqual({ occupation_activity: "heavy" });
    for (const [typed, n] of [["0", 0], ["8000", 8000], ["60,000", 60000], ["8,000", 8000]] as const) expect(readAnswers("heavy", typed)).toEqual({ occupation_activity: "heavy", avg_steps: n });
    for (const typed of ["60001", "-5", "8.5", "8,00", "lots", "1e3"]) expect(readAnswers("heavy", typed)).toContain("whole number up to 60,000");
  });
  test("a wrong number of steps sends nothing", async () => {
    const sent = await open(...NEW);
    pick("light");
    type("lots");
    press(WORK);
    expect(alerts()[0]).toContain("Steps:");
    type("");
    expect(alerts()).toEqual([]);
    expect(sent()).toEqual([]);
  });
  test("changing them starts from what was saved, and can be left", async () => {
    const inputs = { occupation_activity: { value: "moderate" }, avg_steps: { value: 12000 } };
    const sent = await open(...has({ inputs }), OK, OK, ...has({ inputs }));
    press(CHANGE);
    expect(steps().value).toBe("12,000");
    expect(screen.getByLabelText<HTMLInputElement>(new RegExp(`^${ACTIVE.moderate[0]}`)).checked).toBe(true);
    expect([region(TARGETS), region(EST), region(WEEK), button(START)]).toEqual([null, null, null, null]);
    press(KEEP);
    expect(region(TARGETS)).toBeTruthy();
    press(CHANGE);
    press(AGAIN);
    await screen.findByRole("button", { name: START });
    expect(sent()[0]).toEqual(["assessment", { occupation_activity: "moderate", avg_steps: 12000 }]);
  });
  test("an activity this version has no words for is never replaced", async () => {
    await open(...has({ state: "outdated", ...NO_FIGURES, inputs: { occupation_activity: { value: "astronaut" }, avg_steps: null } }));
    expect(text()).toContain("Update needed");
    expect(button(AGAIN)).toBeNull();
    expect(button(START)).toBeNull();
  });
  test("no answer: it says so, keeps what was typed, and the same can go again", async () => {
    const sent = await open(...NEW, "down", ...NEW, OK, OK, ...has());
    pick("light");
    type("8000");
    press(WORK);
    await waitFor(() => expect(alerts()[0]).toContain("can't tell whether it worked"));
    await idle();
    expect(steps().value).toBe("8000");
    press(WORK);
    await screen.findByRole("button", { name: START });
    expect(sent()[1]).toEqual(sent()[0]);
    expect(alerts()).toEqual([]);
  });
  test("a lost answer that did arrive leaves no message beside Start", async () => {
    await open(...NEW, OK, "down", ...has());
    pick("light");
    press(WORK);
    await screen.findByRole("button", { name: START });
    expect(alerts()).toEqual([]);
  });
  test("the targets are saved but the week isn't: the week has its own button", async () => {
    const sent = await open(...NEW, OK, "down", ...has({}, noWeek("not_started")), OK, ...has());
    pick("light");
    press(WORK);
    fireEvent.click(await screen.findByRole("button", { name: "Make my training week" }));
    await screen.findByRole("button", { name: START });
    expect(sent().map(([path]) => path)).toEqual(["assessment", "training", "training"]);
  });
  test("what is missing is named in plain words", async () => {
    await open(...NEW, refuse("missing_facts", { missing: ["weight_kg", "height_cm"] }), ...NEW);
    pick("light");
    press(WORK);
    await waitFor(() => expect(alerts()).toEqual(["Your plan needs something we don't have: your weight and your height. Tell the coach, then try again."]));
    await idle();
    expect(document.activeElement).not.toBe(screen.getByRole("heading", { name: "Your starting point" }));
    expect(missingWords(["new_fact"])).toBe("Your plan needs something we don't have. Tell the coach, then try again.");
  });
  test("a tap while it is sent does nothing more", async () => {
    const sent = await open(...NEW, OK, OK, ...has());
    pick("light");
    const go = button(WORK)!;
    fireEvent.click(go);
    fireEvent.submit(screen.getByRole("form"));
    expect(button(WORK)!.disabled).toBe(true);
    await screen.findByRole("button", { name: START });
    expect(sent()).toHaveLength(2);
  });
});

describe("what is shown", () => {
  test("the estimates and targets are the server's figures", async () => {
    await open(...has());
    expect(region(EST)!.textContent).toBe("Worked out from your height, weight, age and activity.You use ≈ 1,841 kcal a dayLikely between 1,565 and 2,117At rest ≈ 1,444 kcal a dayLikely between 1,299 and 1,588");
    const t = region(TARGETS)!;
    expect(within(t).getByText("Coach")).toBeTruthy();
    expect(within(t).getByRole("heading").textContent).toBe("Suggested daily targets");
    expect(t.textContent).toContain("1,850 kcal");
    expect([...t.querySelectorAll("li")].map((li) => li.textContent)).toEqual(["85 g Protein", "265 g Carbs", "50 g Fat"]);
    expect(within(t).getByText(/about 1841 kcal/).closest("details")!.open).toBe(false);
    expect(text()).not.toMatch(/steps? target|3 weeks|7,000/i);
  });
  test("the bars place low, value and high on one scale", async () => {
    await open(...has());
    const at = [...region(EST)!.querySelectorAll<HTMLElement>("i")].map((i) => [parseFloat(i.style.left), parseFloat(i.style.width)]);
    const full = 2117 / 0.88;
    [[1565, 2117 - 1565], [1841], [1299, 1588 - 1299], [1444]].forEach(([left, width], i) => {
      expect(at[i][0]).toBeCloseTo((left / full) * 100, 3);
      if (width) expect(at[i][1]).toBeCloseTo((width / full) * 100, 3);
    });
  });
  test("figures the user set are not called the coach's", async () => {
    const t = assessment().targets;
    await open(...has({ targets: { ...t, value: { ...t.value, suggested: { kcal: 1850, protein_g: 85, carbs_g: 265, fat_g: 50 } } } }));
    expect(within(region(TARGETS)!).queryByText("Coach")).toBeNull();
    expect(within(region(TARGETS)!).getByRole("heading").textContent).toBe("Your own daily targets");
  });
  test("each day opens to its exercises, and what was left out is said in the server's words", async () => {
    await open(...has({}, training({ left_out: [{ movement: "lunge", reason: "pain", text: "Left out: lunges." }], notes: ["Some sessions are short."] })));
    const week = region(WEEK)!;
    expect([...week.querySelectorAll("summary")].map((s) => s.textContent)).toEqual(["MondayFull body A 35 min", "WednesdayFull body B 38 min", "SundayFull body C 31 min"]);
    expect([...week.querySelectorAll("li")].map((l) => l.textContent)).toEqual(["Goblet squat3 sets of 10 to 15 reps", "Side plank2 sets of 30 seconds on each side", "Dead bug1 set of 8 reps on each side", "Leg press (weight stack)3 sets of 10 to 15 reps"]);
    expect(week.textContent).toContain("Full body, 3 days a week, up to 38 minutes a session.");
    expect(week.textContent).toContain("Left out: lunges.");
    expect(week.textContent).toContain("Some sessions are short.");
    expect(week.textContent).toContain("There are no weights in the plan yet.");
    expect(within(week).getByText("Coach")).toBeTruthy();
  });
  test("one repetition range or a time", () => {
    const e: PlanExercise = { exercise_id: "e", name: "x", sets: 2, rep_low: 5, rep_high: 5, target_seconds: null, per_side: false };
    expect(setsWords(e)).toBe("2 sets of 5 reps");
    expect(setsWords({ ...e, rep_high: 8 })).toBe("2 sets of 5 to 8 reps");
  });
});

describe("when something is different", () => {
  test("waiting for a doctor: estimates, the reason and the way to the coach only", async () => {
    await open(...has({ state: "clearance_pending", targets: null, notes: ["Then I can suggest targets and a plan."] }, noWeek("clearance_pending", { notes: ["Your plan comes after that."] })));
    const wait = within(region("Before you train")!);
    expect(wait.getByText("Waiting for a doctor's OK")).toBeTruthy();
    expect(wait.getByRole("link", { name: "Has a doctor checked you? Tell the coach." }).getAttribute("href")).toBe("/coach");
    expect(region(EST)).toBeTruthy();
    expect([region(TARGETS), region(WEEK), button(START)]).toEqual([null, null, null]);
    expect(text()).not.toMatch(/plan (after|comes)|and a plan/); // in pregnancy there is none, also after a doctor's OK
  });
  test("pregnancy after a doctor's OK: calories only, and no week or start", async () => {
    const t = assessment().targets;
    await open(...has({ targets: { ...t, value: { ...t.value, protein_g: null, carbs_g: null, fat_g: null } }, notes: ["Check this with your doctor."] }, noWeek("pregnancy", { notes: ["We don't make training plans during pregnancy yet."] })));
    expect(region(TARGETS)!.textContent).toContain("1,850 kcal");
    expect(region(TARGETS)!.querySelectorAll("li")).toHaveLength(0);
    expect(text()).toContain("Check this with your doctor.");
    expect(region("Before you train")!.textContent).toContain("No training plan right now");
    expect(region("Before you train")!.textContent).toContain("We don't make training plans during pregnancy yet.");
    expect(screen.queryByRole("link", { name: /Has a doctor/ })).toBeNull();
    expect(button(START)).toBeNull();
  });
  test.each([["on_hold", "Training is paused", 1], ["no_safe_exercises", "No safe exercises to suggest", 0]])("%s: the server's reason, and no start", async (state, words, links) => {
    await open(...has({}, noWeek(state, { notes: ["The reason."] })));
    expect(region("Before you train")!.textContent).toContain(`${words}The reason.`);
    expect(screen.queryAllByRole("link", { name: /Has a doctor/ })).toHaveLength(links);
    expect([region(WEEK), button(START)]).toEqual([null, null]);
  });
  test("a week sent with a pause is never shown or started", async () => {
    await open(...has({}, training({ state: "on_hold", notes: ["The reason."] })));
    expect([region(WEEK), button(START)]).toEqual([null, null]);
  });
  test("supportive mode: no question and no figure, whatever came with it; the week starts alone", async () => {
    const sent = await open(...has({ state: "supportive", notes: ["I'm not showing any numbers for food right now."] }), OK, ...has({ state: "supportive", ...NO_FIGURES, started_on: "2026-12-28" }, training({ state: "started", started_on: "2026-12-28" })));
    expect([region(EST), region(TARGETS), screen.queryByRole("form"), button(CHANGE)]).toEqual([null, null, null, null]);
    expect(text()).not.toMatch(FIGURE);
    expect(text()).toContain("I'm not showing any numbers for food right now.");
    press(START);
    await screen.findByText("Your plan has started");
    expect(sent()).toEqual([["start", { plan_id: "plan-1", targets_id: null }]]);
    expect(text()).not.toMatch(FIGURE);
  });
  test("supportive mode with no week yet: it is made without the question", async () => {
    const sent = await open(...has({ state: "supportive", ...NO_FIGURES }, noWeek("not_started")), OK, ...has({ state: "supportive", ...NO_FIGURES }));
    press("Make my training week");
    await screen.findByRole("button", { name: START });
    expect(sent()).toEqual([["training", undefined]]);
  });
  const back = () => act(async () => void document.dispatchEvent(new Event("visibilitychange")));
  test("supportive mode that began while the questions were open closes them", async () => {
    await open(...has(), ...has({ state: "supportive", ...NO_FIGURES }));
    press(CHANGE);
    await back();
    await waitFor(() => expect(screen.queryByRole("form")).toBeNull());
    expect(text()).not.toMatch(FIGURE);
  });
  test("out of date while the questions were open: there is nothing to keep", async () => {
    await open(...has(), ...has({ state: "outdated", ...NO_FIGURES }));
    press(CHANGE);
    expect(button(KEEP)).toBeTruthy();
    await back();
    await waitFor(() => expect(button(KEEP)).toBeNull());
    expect(button(AGAIN)).toBeTruthy();
  });
  test("a doctor's OK awaited in one answer only still shows no week", async () => {
    await open(...has({ state: "clearance_pending", targets: null }));
    expect(text()).toContain("Waiting for a doctor's OK");
    expect([region(WEEK), button(START)]).toEqual([null, null]);
  });
  test("the targets are out of date: no figures, only the questions again", async () => {
    await open(...has({ state: "outdated", ...NO_FIGURES, notes: ["Something you told me has changed."] }));
    expect(text()).toContain("Something you told me has changed.");
    expect(button(AGAIN)).toBeTruthy();
    expect([region(EST), region(TARGETS), region(WEEK), button(START), button(KEEP)]).toEqual([null, null, null, null, null]);
  });
  test("only the week is out of date: it is made again, and nothing starts before", async () => {
    const sent = await open(...has({}, noWeek("outdated", { notes: ["Make it again to see the new one."] })), "down", ...has({}, noWeek("outdated")), OK, ...has());
    expect(text()).toContain("Make it again to see the new one.");
    expect(button(START)).toBeNull();
    press("Make it again");
    await waitFor(() => expect(alerts()[0]).toContain("can't tell whether it worked"));
    await idle();
    press("Make it again");
    await screen.findByRole("button", { name: START });
    expect(alerts()).toEqual([]);
    expect(sent().map(([path]) => path)).toEqual(["training", "training"]);
  });
  test("a state this version doesn't know shows nothing of it", async () => {
    await open(...has({ state: "new_state" }));
    expect(text()).toContain("Update needed");
    expect(text()).not.toMatch(FIGURE);
    expect(button(START)).toBeNull();
  });
  test("nor does an unknown week", async () => {
    await open(...has({}, training({ state: "new_state" })));
    expect(text()).toContain("Update needed");
    expect(text()).not.toContain("Full body");
    expect(button(START)).toBeNull();
  });
});

describe("starting", () => {
  const STARTED = has({ state: "started", started_on: "2026-12-28" }, training({ state: "started", started_on: "2026-12-28" }));
  test("sends exactly what is on screen, then says so with the way to Today", async () => {
    const sent = await open(...has(), OK, ...STARTED);
    press(START);
    expect(button(START)!.disabled).toBe(true);
    await screen.findByText("Your plan has started");
    await idle();
    expect(sent()).toEqual([["start", { plan_id: "plan-1", targets_id: "targets-1" }]]);
    expect(region("Your plan")!.textContent).toContain(`Since ${longDay("2026-12-28")}`);
    expect(screen.getByRole("link", { name: "Go to Today" }).getAttribute("href")).toBe("/");
    expect([button(START), button(CHANGE)]).toEqual([null, null]);
    expect(within(region(TARGETS)!).getByRole("heading").textContent).toBe("Your daily targets");
    expect(region(WEEK)).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Your starting point" }));
  });
  test("a lost answer: the same goes again", async () => {
    const sent = await open(...has(), "down", ...has(), OK, ...STARTED);
    press(START);
    await waitFor(() => expect(alerts()[0]).toContain("nothing is ever done twice"));
    await idle();
    expect(document.activeElement).not.toBe(screen.getByRole("heading", { name: "Your starting point" }));
    press(START);
    expect(alerts()).toEqual([]);
    await screen.findByText("Your plan has started");
    expect(sent()[1]).toEqual(sent()[0]);
  });
  test("a lost answer that did start it says only that", async () => {
    await open(...has(), "down", ...STARTED);
    press(START);
    await screen.findByText("Your plan has started");
    expect(alerts()).toEqual([]);
  });
  test("already started in another tab: no mistake to report", async () => {
    await open(...has(), refuse("plan_started"), ...STARTED);
    press(START);
    await screen.findByText("Your plan has started");
    expect(alerts()).toEqual([]);
  });
  test("a pain told meanwhile: nothing is started, it is said, and the new state is shown", async () => {
    await open(...has(), refuse("outdated", { outdated: ["plan"] }), ...has({}, noWeek("outdated", { notes: ["Make it again."] })));
    press(START);
    await screen.findByRole("button", { name: "Make it again" });
    expect(alerts()).toEqual(["Something changed since you opened this page, so your plan was not started. This is what we have now."]);
    expect(button(START)).toBeNull();
    expect(text()).not.toContain("SERVER WORDS");
  });
  test("another tab's newer week: it is loaded, and the next tap starts that one", async () => {
    const newer = training();
    newer.plan.ref = "plan-2";
    const sent = await open(...has(), refuse("changed"), ...has({}, newer), OK, ...STARTED);
    press(START);
    await waitFor(() => expect(alerts()[0]).toContain("was not started"));
    await idle();
    press(START);
    await screen.findByText("Your plan has started");
    expect(sent().map(([, b]) => b.plan_id)).toEqual(["plan-1", "plan-2"]);
  });
  test("the targets changed too: the message stays above the questions", async () => {
    await open(...has(), refuse("outdated"), ...has({ state: "outdated", ...NO_FIGURES }));
    press(START);
    await screen.findByRole("button", { name: AGAIN });
    expect(alerts()).toHaveLength(1);
  });
  test("the coach is busy: try again, with nothing taken away", async () => {
    await open(...has(), refuse("busy"), ...has());
    press(START);
    await waitFor(() => expect(alerts()).toEqual(["The coach is still reading your last message. Try again in a moment."]));
    await idle();
    expect(document.activeElement).not.toBe(screen.getByRole("heading", { name: "Your starting point" }));
    expect(button(START)).toBeTruthy();
  });
  test("a pause after the start: no week, the reason, and it still says it has started", async () => {
    await open(...has({ state: "started", started_on: "2026-12-28", ...NO_FIGURES, notes: ["Please ask your doctor."] }, noWeek("clearance_pending", { started_on: "2026-12-28" })));
    expect(text()).toContain("Your plan has started");
    expect(text()).toContain("Waiting for a doctor's OK");
    expect(text()).toContain("Please ask your doctor.");
    expect([region(WEEK), button(START), region(TARGETS), screen.queryByRole("form")]).toEqual([null, null, null, null]);
  });
  test("only a current week and target can be started", () => {
    const can = (a: object, t: object) => canStart({ assessment: assessment(a), training: t } as unknown as Start);
    expect([can({}, training()), can({ state: "supportive", ...NO_FIGURES }, training())]).toEqual([true, true]);
    for (const state of ASSESSMENT_STATES.filter((s) => s !== "ready" && s !== "supportive")) expect(can({ state }, training())).toBe(false);
    for (const state of TRAINING_STATES.filter((s) => s !== "ready")) expect(can({}, training({ state }))).toBe(false);
    expect([can({ targets: null }, training()), can({}, noWeek("ready"))]).toEqual([false, false]);
  });
});

describe("the answer itself", () => {
  const bad: [string, Answer[]][] = [
    ["a missing state", has({ state: undefined })], ["a figure that is no number", has({ targets: { ref: "t", value: { ...assessment().targets.value, kcal: "1850" } } })],
    ["targets left out", has({ targets: undefined })], ["an estimate with no range", has({ estimates: { bmr: null, tdee: { ref: "t", value: { value: 1841 } } } })],
    ["no word on whose targets", has({ targets: { ref: "t", value: { ...assessment().targets.value, suggested: undefined } } })],
    ["steps that are no number", has({ inputs: { occupation_activity: null, avg_steps: { value: "many" } } })],
    ["a week left out", has({}, training({ plan: undefined }))], ["an eighth day", has({}, training({ plan: { ref: "p", value: { rationale: "", sessions: [{ id: "s", day_of_week: 8, name: "x", est_minutes: 1, exercises: [] }] } } }))],
    ["an exercise with neither reps nor a time", has({}, training({ plan: { ref: "p", value: { rationale: "", sessions: [{ id: "s", day_of_week: 1, name: "x", est_minutes: 1, exercises: [{ exercise_id: "e", name: "x", sets: 3, rep_low: null, rep_high: null, target_seconds: null, per_side: false }] }] } } }))],
    ["what was left out with no words", has({}, training({ left_out: [{ movement: "lunge" }] }))], ["no word on when it started", has({}, training({ started_on: undefined }))],
  ];
  test.each(bad)("%s: nothing is guessed", async (_, answers) => {
    await open(...answers);
    expect(alerts()[0]).toContain("can't read the answer");
    expect(text()).not.toMatch(FIGURE);
    expect(button(START)).toBeNull();
  });
  test("no answer: it can be tried again, and the saved goal stays", async () => {
    await open("down", "down", ...has());
    expect(alerts()[0]).toContain("couldn't reach Iron Path");
    expect(region("Your goal")).toBeTruthy();
    press("Try again");
    await screen.findByRole("button", { name: START });
  });
  test("an ended sign-in goes to sign in", async () => {
    await open(...has(), [401, {}]);
    press(START);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
  });
  test("a pause drops the workout kept on this device", async () => {
    saveSession(SESSION);
    saveCopy(SESSION.token, Date.now() - 1000, "u", { today: { blocked: null } });
    expect(readCopy()?.page).toBeTruthy();
    api(PROFILE, ...has({}, noWeek("on_hold")));
    render(<SetupPage />);
    await screen.findByText("Training is paused");
    expect(readCopy()?.page ?? null).toBeNull();
  });
  test("coming back to the page asks again", async () => {
    await open(...has(), ...has({}, noWeek("on_hold")));
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    await screen.findByText("Training is paused");
    expect(button(START)).toBeNull();
  });
});

test("the words fit the backend", () => {
  const read = (f: string) => readFileSync(`../backend/app/${f}`, "utf8");
  const routes = read("api/plan_routes.py"), facts = read("pipeline/plan_facts.py");
  const quoted = (s: string) => [...s.matchAll(/"(\w+)"/g)].map((m) => m[1]);
  expect(Object.keys(ACTIVE)).toEqual(quoted(/occupation_activity: Literal\[([^\]]+)\]/.exec(routes)![1]));
  expect(routes).toContain(`avg_steps: int | None = Field(default=None, ge=0, le=${MOST_STEPS}, strict=True)`);
  const checks = [facts, routes].flatMap((s) => [...s.matchAll(/"(\w+)": (?:goal is|weight is|lambda|health)/g)].map((m) => m[1]));
  expect([...new Set(checks)].sort()).toEqual(Object.keys(MISSING).sort());
  const states = (fn: string) => new RegExp(`def ${fn}[\\s\\S]*?"""([\\s\\S]*?)"""`).exec(routes)![1];
  for (const s of ASSESSMENT_STATES) expect(states("get_assessment")).toContain(s);
  for (const s of TRAINING_STATES) expect(states("get_training_plan")).toContain(s);
});
