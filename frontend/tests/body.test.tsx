import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import LogPage from "../app/log/page";
import { readNumber } from "../lib/body";
import { readSession, saveSession } from "../lib/session";
import type { BodyDay } from "../lib/types";
import { fresh, query, router, server, SESSION } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router, query } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(Object.entries(query).filter((q): q is [string, string] => q[1] !== null)) };
});
fresh();
const NOW = "2026-12-23T01:35:20Z"; // 7:05 in India
beforeEach(() => {
  vi.useFakeTimers({ now: new Date(NOW), toFake: ["Date"] });
  vi.spyOn(console, "error"); // React's own warnings, such as two forms with one key
});
afterEach(() => {
  vi.useRealTimers();
  expect(vi.mocked(console.error).mock.calls).toEqual([]);
  vi.restoreAllMocks();
});

const DAY = "GET /log/day", SLEEP = "PUT /log/sleep", WEIGHT = "PUT /log/weight";
const text = () => document.body.textContent ?? "";
const everything = () => document.body.innerHTML + [...document.querySelectorAll("input")].map((e) => e.value).join();
const press = (name: string, within_?: HTMLElement) => fireEvent.click((within_ ? within(within_) : screen).getByRole("button", { name }));
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const field = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;
const form = (name: string) => screen.getByRole("form", { name });
const alert = async () => (await screen.findByRole("alert")).textContent;
const sent = (spy: ReturnType<typeof server>, method = "PUT") => spy.mock.calls.filter(([, i]) => i.method === method)
  .map(([url, i]) => ({ path: url.split("/api/v1")[1].replace(/\/[^/]+$/, ""), id: url.split("/").at(-1), body: i.body ? JSON.parse(i.body as string) : null }));
const reads = (spy: ReturnType<typeof server>) => spy.mock.calls.filter(([u]) => u.includes("/log/day")).length;

const NIGHT = { id: "s1", hours: 7.5, date: "2026-12-23", told_with: [] as string[] };
const MORNING = { id: "w1", kg: 71.4, measured_at: "2026-12-23T01:10:42+00:00", date: "2026-12-23", series: "morning_fasted" };
const body = (over: Partial<BodyDay> = {}): BodyDay => ({
  date: "2026-12-23", today: "2026-12-23", timezone: "Asia/Kolkata", limits: { kg: [25, 350], sleep_hours: [0, 16] }, sleep: [], weights: [], feeling: { energy: null, stress: null, sleep_fragmented: null }, ...over,
});
async function open(day: unknown = body(), more: Record<string, unknown> = {}) {
  saveSession(SESSION);
  const spy = server({ [DAY]: day, ...more });
  render(<LogPage />);
  await screen.findByRole("heading", { name: "Weight", level: 2 });
  return spy;
}
/** The day before a save, then after it. */
const then = (...days: BodyDay[]) => () => (days.length > 1 ? days.shift() : days[0]);
const taken = (existing: object) => [409, { detail: { code: "already_logged", message: "x", existing } }];

describe("what is logged", () => {
  test("nights and weights as facts, with their kind and time in the profile's timezone", async () => {
    await open(body({ sleep: [NIGHT], weights: [MORNING, { ...MORNING, id: "w2", kg: 72, series: "toString" }] }));
    expect(screen.getByRole("article", { name: "Sleep" }).textContent).toContain("7.5 hours");
    expect(screen.getByRole("article", { name: "Morning weight" }).textContent).toMatch(/6:40.*71\.4 kg/);
    expect(screen.getByRole("article", { name: "Weight" }).textContent).toContain("72 kg");
    expect(screen.queryByRole("form", { name: "Log sleep" })).toBeNull(); // one night a day
    expect(form("Log weight")).toBeTruthy();
  });
  test("supportive mode: no weight figure anywhere, and an edit starts empty", async () => {
    const { kg: _, ...hidden } = MORNING;
    await open(body({ weights: [hidden] }), { [WEIGHT]: taken({ ...hidden }) });
    expect(screen.getByRole("article", { name: "Morning weight" }).textContent).toContain("Logged");
    press("Edit");
    expect([field("Weight in kg"), field("Time")]).toEqual(["", "06:40"]);
    press("Cancel");
    type("Weight in kg", "70");
    fireEvent.click(screen.getByLabelText("Morning, before food"));
    press("Save weight");
    expect(await alert()).toMatch(/^You already logged a morning weight for this day at 6:40.am\. Replace it\?$/);
    expect(everything()).not.toMatch(/71|undefined|NaN/);
  });
  test("an earlier day is asked for once today is known; one too old or not a day is today", async () => {
    query.day = "2026-12-20";
    const spy = await open((path: string) => body({ date: path.split("date=")[1] ?? "2026-12-23" }));
    expect(spy.mock.calls.map(([u]) => u.split("/log/")[1])).toEqual(["day", "day?date=2026-12-20"]);
    expect(screen.getByRole("link", { name: "Previous day" }).getAttribute("href")).toBe("/log?day=2026-12-19");
    expect(field("Time")).toBe(""); // never guessed for an earlier day
  });
  test("a day too long ago is today", async () => {
    query.day = "2026-12-01";
    expect(reads(await open())).toBe(1);
    expect(text()).toContain("Today");
  });
  test.each([
    { ...body(), timezone: "Mars/Base" }, { ...body(), today: 5 }, { ...body(), limits: { kg: [25, 350] } }, { ...body(), sleep: [{ id: "s" }] },
    { ...body(), feeling: undefined }, { ...body(), feeling: { energy: 4, stress: null, sleep_fragmented: null } }, { ...body(), feeling: { energy: null, stress: null } }, { ...body(), weights: null }, { ...body(), weights: [{ id: "w" }] },
  ])("an answer it can't read shows no form (%#)", async (day) => {
    saveSession(SESSION);
    server({ [DAY]: day });
    render(<LogPage />);
    expect(await alert()).toContain("can't read the answer");
    expect(screen.queryByRole("form")).toBeNull();
  });
});

describe("sleep", () => {
  test("saving sends the hours and the day on screen, then shows them", async () => {
    const spy = await open(then(body(), body({ sleep: [NIGHT] })), { [SLEEP]: {} });
    type("Hours slept", "7,5");
    press("Save sleep");
    await screen.findByRole("article", { name: "Sleep" });
    const [put] = sent(spy);
    expect([put.path, put.body]).toEqual(["/log/sleep", { hours: 7.5, date: "2026-12-23" }]);
    expect(put.id).toMatch(/^[0-9a-f-]{36}$/);
    expect(screen.getByRole("status").textContent).toBe("Saved for 23 Dec.");
    expect(text()).not.toMatch(/good|great|short|enough|well done/i);
  });
  test("an edit replaces the night", async () => {
    const spy = await open(body({ sleep: [NIGHT] }), { [SLEEP]: {} });
    press("Edit");
    expect(field("Hours slept")).toBe("7.5");
    type("Hours slept", "6");
    press("Save change");
    await screen.findByRole("status");
    expect(sent(spy)[0].body).toEqual({ hours: 6, date: "2026-12-23", replaces_id: "s1" });
    expect(sent(spy)[0].id).not.toBe("s1");
  });
  test("removing says what else goes, asks once, and a double tap removes nothing", async () => {
    const spy = await open(then(body({ sleep: [{ ...NIGHT, told_with: ["energy", "stress"] }] }), body()), { "DELETE /facts/recovery_logs/s1": [204] });
    const first = screen.getByRole("button", { name: "Remove" });
    fireEvent.click(first);
    fireEvent.click(first);
    expect(text()).toContain("What you told the coach with it about energy and stress goes too.");
    expect(within(screen.getByRole("group", { name: /Remove this sleep/ })).getAllByRole("button").map((b) => b.textContent)).toEqual(["Keep it", "Yes, remove"]);
    expect(sent(spy, "DELETE")).toEqual([]);
    press("Yes, remove");
    await screen.findByRole("form", { name: "Log sleep" });
    expect(sent(spy, "DELETE")).toHaveLength(1);
  });
  test("a night with nothing else told says nothing about it", async () => {
    await open(body({ sleep: [NIGHT] }));
    press("Remove");
    expect(text()).toContain("Remove this entry?");
    expect(text()).not.toContain("told the coach");
  });
  test("a removal that didn't go through says so; one already gone is fine", async () => {
    const answers: unknown[] = ["down", [404, {}]];
    const spy = await open(then(body({ weights: [MORNING] }), body()), { "DELETE /facts/measurements/w1": () => answers.shift() });
    press("Remove");
    press("Yes, remove");
    expect(await alert()).toContain("couldn't remove");
    expect(reads(spy)).toBe(1);
    press("Remove");
    press("Yes, remove");
    await waitFor(() => expect(screen.queryByRole("article")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("weight", () => {
  const fill = (kg = "71.2", kind = "Morning, before food") => {
    type("Weight in kg", kg);
    fireEvent.click(screen.getByLabelText(kind));
  };
  test("the kind is never chosen for the user; the time starts at now", async () => {
    const spy = await open(body(), { [WEIGHT]: {} });
    expect(screen.getAllByRole("radio").some((r) => (r as HTMLInputElement).checked)).toBe(false);
    expect(field("Time")).toBe("07:05");
    type("Weight in kg", "71.2");
    press("Save weight");
    expect(await alert()).toBe("Choose when you weighed yourself.");
    expect(sent(spy)).toEqual([]);
    fireEvent.click(screen.getByLabelText("After a workout"));
    type("Time", "");
    press("Save weight");
    expect(await alert()).toContain("Add the time");
    type("Time", "06:30");
    press("Save weight");
    await screen.findByRole("status");
    expect(sent(spy)[0]).toMatchObject({ path: "/log/weight", body: { kg: 71.2, series: "post_workout", measured_at: "2026-12-23T01:00:00.000Z" } });
    expect("replaces_id" in sent(spy)[0].body).toBe(false);
    expect(field("Weight in kg")).toBe(""); // a new, empty form
  });
  test("an edit keeps the exact moment unless the time is changed", async () => {
    const spy = await open(body({ weights: [MORNING] }), { [WEIGHT]: {} });
    press("Edit");
    expect([field("Weight in kg"), field("Time")]).toEqual(["71.4", "06:40"]);
    expect((screen.getByLabelText("Morning, before food") as HTMLInputElement).checked).toBe(true);
    expect(screen.queryByRole("form", { name: "Log weight" })).toBeNull();
    type("Weight in kg", "71.1");
    press("Save change");
    await screen.findByRole("status");
    press("Edit");
    type("Time", "06:41");
    press("Save change");
    await waitFor(() => expect(sent(spy)).toHaveLength(2));
    expect(sent(spy).map((s) => [s.body.measured_at, s.body.replaces_id])).toEqual([[MORNING.measured_at, "w1"], ["2026-12-23T01:11:00.000Z", "w1"]]);
  });
  test("already logged: named, then replaced only when asked, under a new id", async () => {
    let n = 0;
    const spy = await open(then(body(), body({ weights: [{ ...MORNING, kg: 71.2 }] })), { [WEIGHT]: () => (n++ ? {} : taken(MORNING)) });
    fill();
    press("Save weight");
    expect(await alert()).toMatch(/^You already logged a morning weight for this day: 71\.4 kg at 6:40.am\. Replace it\?$/);
    expect(within(screen.getByRole("group", { name: "Already logged" })).getAllByRole("button").map((b) => b.textContent)).toEqual(["Keep it", "Replace it"]);
    fireEvent.submit(form("Log weight")); // Enter
    expect(sent(spy)).toHaveLength(1);
    press("Replace it");
    await screen.findByRole("article");
    const [a, b] = sent(spy);
    expect(b.body).toEqual({ ...a.body, replaces_id: "w1" });
    expect(b.id).not.toBe(a.id);
  });
  test("keeping the first sends nothing more, and shows it", async () => {
    const spy = await open(then(body(), body({ sleep: [NIGHT] })), { [SLEEP]: taken(NIGHT) });
    type("Hours slept", "8");
    press("Save sleep");
    expect(await alert()).toBe("You already logged your sleep for this day: 7.5 hours. Replace it?");
    press("Keep it");
    await screen.findByRole("article", { name: "Sleep" });
    expect(sent(spy)).toHaveLength(1);
    expect(screen.queryByRole("status")).toBeNull(); // nothing was saved
  });
  test("an edit onto a kind that is taken is not offered as a replacement", async () => {
    const spy = await open(body({ weights: [MORNING] }), { [WEIGHT]: taken({ ...MORNING, id: "w9" }) });
    press("Edit");
    fireEvent.click(screen.getByLabelText("Evening"));
    press("Save change");
    expect(await alert()).toContain("Remove that one first");
    expect(screen.queryByRole("button", { name: "Replace it" })).toBeNull();
    expect(sent(spy)).toHaveLength(1);
  });
  test("no answer: only the same request goes again, and nothing can be changed meanwhile", async () => {
    const answers: unknown[] = ["down", [502, "bad"], {}];
    const spy = await open(body(), { [WEIGHT]: () => answers.shift() });
    fill();
    press("Save weight");
    expect(await alert()).toContain("may or may not be saved");
    expect((screen.getByLabelText("Weight in kg").closest("fieldset") as HTMLFieldSetElement).disabled).toBe(true);
    press("Try again");
    await waitFor(() => expect(sent(spy)).toHaveLength(2));
    await screen.findByRole("button", { name: "Try again" });
    press("Try again");
    await screen.findByRole("status");
    expect(sent(spy)[1]).toEqual(sent(spy)[0]);
    expect(sent(spy)[2]).toEqual(sent(spy)[0]);
  });
  test("no answer to a replacement: the same replacement goes again", async () => {
    const answers: unknown[] = [taken(MORNING), "down", {}];
    const spy = await open(body(), { [WEIGHT]: () => answers.shift() });
    fill();
    press("Save weight");
    await alert();
    press("Replace it");
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await screen.findByRole("status");
    expect(sent(spy)[2]).toEqual(sent(spy)[1]);
  });
  test("no answer, then a look at what is saved", async () => {
    const spy = await open(then(body(), body({ weights: [MORNING] })), { [WEIGHT]: "down" });
    fill();
    press("Save weight");
    await alert();
    press("Check what's saved");
    await screen.findByRole("article", { name: "Morning weight" });
    expect(field("Weight in kg")).toBe("");
    expect(sent(spy)).toHaveLength(1);
  });
  test.each([
    ["changed in another tab", [409, { detail: { code: "replaces_gone" } }]], ["not found", [422, { detail: { code: "replaces_unknown" } }]],
    ["removed before a late copy arrived", [200, { voided: true }]],
  ])("%s: says so and loads the day", async (_name, answer) => {
    const spy = await open(then(body({ weights: [MORNING] }), body()), { [WEIGHT]: answer });
    press("Edit");
    press("Save change");
    expect((await screen.findByRole("status")).textContent).toContain("changed or removed in the meantime");
    await waitFor(() => expect(screen.queryByRole("article")).toBeNull());
    expect(reads(spy)).toBe(2);
  });
  test("a refused time keeps what was written", async () => {
    await open(body(), { [WEIGHT]: [422, { detail: { code: "bad_time" } }] });
    fill();
    press("Save weight");
    expect(await alert()).toContain("That time hasn't come yet");
    expect(field("Weight in kg")).toBe("71.2");
  });
  test("saving the sleep keeps the weight being written", async () => {
    await open(then(body(), body({ sleep: [NIGHT] })), { [SLEEP]: {} });
    fill();
    type("Hours slept", "7.5");
    press("Save sleep");
    await screen.findByRole("article", { name: "Sleep" });
    expect(field("Weight in kg")).toBe("71.2");
  });
  test("an ended sign-in goes to sign in", async () => {
    await open(body(), { [WEIGHT]: [401, {}] });
    fill();
    press("Save weight");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
  });
});

test("two taps in the same instant send one request", async () => {
  const twice = (name: string) => act(async () => {
    const b = screen.getByRole("button", { name });
    b.click();
    b.click();
  });
  const spy = await open(body({ weights: [MORNING] }), { [SLEEP]: {}, "DELETE /facts/measurements/w1": [204] });
  type("Hours slept", "8");
  await twice("Save sleep");
  press("Remove");
  await twice("Yes, remove");
  expect([sent(spy).length, sent(spy, "DELETE").length]).toEqual([1, 1]);
});

describe("how you feel", () => {
  const told = (over: Partial<BodyDay["feeling"]>) => body({ feeling: { energy: null, stress: null, sleep_fragmented: null, ...over } });
  const box = (asks: string) => within(screen.getByRole("group", { name: asks }));
  const pick = (asks: string, choice: string) => fireEvent.click(box(asks).getByLabelText(choice));
  const chosen = (asks: string) => (box(asks).getAllByRole("radio") as HTMLInputElement[]).filter((r) => r.checked).map((r) => r.parentElement!.textContent);
  const BROKEN = "Was your sleep broken?";

  test("nothing is chosen for the user, and nothing is sent without an answer", async () => {
    const spy = await open();
    expect([chosen("Energy"), chosen("Stress"), chosen(BROKEN)]).toEqual([[], [], []]);
    expect(text()).toContain("1 is very low and 5 is very high");
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    press("Save answers");
    expect(await alert()).toBe("Choose an answer first.");
    expect(sent(spy)).toEqual([]);
  });
  test("only what was changed is sent; what is told shows as chosen", async () => {
    const spy = await open(then(told({ energy: { value: 2, id: "r1" }, stress: { value: 3, id: "r1" } }), told({ energy: { value: 4, id: "r2" }, stress: { value: 3, id: "r1" }, sleep_fragmented: { value: false, id: "r2" } })), { "PUT /log/feeling": {} });
    expect([chosen("Energy"), chosen("Stress"), chosen(BROKEN)]).toEqual([["2"], ["3"], []]);
    pick("Energy", "4");
    pick("Stress", "5");
    pick("Stress", "3"); // back to what is told: no change
    pick(BROKEN, "No");
    press("Save answers");
    expect((await screen.findByRole("status")).textContent).toBe("Saved for 23 Dec.");
    expect(sent(spy)[0]).toMatchObject({ path: "/log/feeling", body: { date: "2026-12-23", energy: 4, sleep_fragmented: false } });
    expect(sent(spy)[0].body).not.toHaveProperty("stress");
    await waitFor(() => expect([chosen("Energy"), chosen("Stress"), chosen(BROKEN)]).toEqual([["4"], ["3"], ["No"]]));
    press("Save answers");
    expect(await alert()).toBe("Choose an answer first."); // it is saved already
  });
  test("a No shows as chosen over a Yes told before", async () => {
    await open(told({ sleep_fragmented: { value: true, id: "r1" } }));
    pick(BROKEN, "No");
    expect(chosen(BROKEN)).toEqual(["No"]);
  });
  test("after a save the page shows what the server has, not what was tapped", async () => {
    await open(then(body(), told({ energy: { value: 1, id: "chat" } })), { "PUT /log/feeling": {} });
    pick("Energy", "4");
    press("Save answers");
    await waitFor(() => expect(chosen("Energy")).toEqual(["1"]));
  });
  test("no answer from the server: only the same request goes again", async () => {
    const answers: unknown[] = ["down", {}];
    const spy = await open(body(), { "PUT /log/feeling": () => answers.shift() });
    pick("Stress", "4");
    press("Save answers");
    await alert();
    expect((screen.getByRole("group", { name: "Stress" }).closest("fieldset[disabled]"))).toBeTruthy();
    press("Try again");
    await screen.findByRole("status");
    expect(sent(spy)[1]).toEqual(sent(spy)[0]);
  });
  test("removing one answer names its entry, and keeps what is being picked in the others", async () => {
    const spy = await open(then(told({ energy: { value: 2, id: "r1" }, sleep_fragmented: { value: true, id: "r1" } }), told({ sleep_fragmented: { value: true, id: "r3" } })),
      { "DELETE /log/feeling/r1/energy": [204] });
    pick("Stress", "2");
    pick("Energy", "5");
    press("Remove your answer: Energy");
    await waitFor(() => expect(chosen("Energy")).toEqual([]));
    expect([chosen("Stress"), chosen(BROKEN)]).toEqual([["2"], ["Yes"]]);
    expect(sent(spy, "DELETE")).toHaveLength(1);
  });
  test("a removal that didn't go through says so; one changed since loads the day", async () => {
    const answers: unknown[] = ["down", [404, {}]];
    const spy = await open(then(told({ stress: { value: 2, id: "r1" } }), told({ stress: { value: 4, id: "r2" } })), { "DELETE /log/feeling/r1/stress": () => answers.shift() });
    press("Remove your answer: Stress");
    expect(await alert()).toContain("couldn't remove");
    expect([reads(spy), chosen("Stress")]).toEqual([1, ["2"]]);
    press("Remove your answer: Stress");
    await waitFor(() => expect(chosen("Stress")).toEqual(["4"]));
    expect(screen.queryByRole("alert")).toBeNull();
  });
  test("saving the sleep keeps the answers being picked, and saving them keeps the weight", async () => {
    await open(then(body(), body({ sleep: [NIGHT] })), { [SLEEP]: {}, "PUT /log/feeling": {} });
    pick("Energy", "3");
    type("Weight in kg", "71.2");
    type("Hours slept", "7.5");
    press("Save sleep");
    await screen.findByRole("article", { name: "Sleep" });
    expect(chosen("Energy")).toEqual(["3"]);
    press("Save answers");
    await waitFor(() => expect(chosen("Energy")).toEqual([]));
    expect(field("Weight in kg")).toBe("71.2");
  });
});

describe("a tab left open", () => {
  const comeBack = () => act(async () => void document.dispatchEvent(new Event("visibilitychange")));
  test("overnight: the new day, with an empty form", async () => {
    const next = body({ date: "2026-12-24", today: "2026-12-24" });
    const spy = await open(then(body(), next), { [SLEEP]: {} });
    type("Hours slept", "8");
    await comeBack();
    expect([reads(spy), field("Hours slept")]).toEqual([1, "8"]); // the same day: nothing is lost
    vi.setSystemTime(new Date("2026-12-24T01:30:00Z"));
    await comeBack();
    await waitFor(() => expect(text()).toMatch(/24 December/));
    expect(field("Hours slept")).toBe("");
  });
  test("past midnight without leaving it: saved for the day shown, and says which", async () => {
    const spy = await open(then(body(), body({ date: "2026-12-24", today: "2026-12-24" })), { [SLEEP]: {} });
    vi.setSystemTime(new Date("2026-12-23T19:00:00Z"));
    type("Hours slept", "8");
    press("Save sleep");
    expect((await screen.findByRole("status")).textContent).toBe("Saved for 23 Dec.");
    expect(sent(spy)[0].body.date).toBe("2026-12-23");
  });
});

test.each([
  ["7.5", 7.5], [" 7,5 ", 7.5], ["0", 0], ["16", 16], ["16.1", "Use 0 to 16 hours."], ["7.25", "Use at most 1 decimal."],
  ["", "Use a number, like 7.5."], ["7:30", "Use a number, like 7.5."], ["-1", "Use a number, like 7.5."], ["1e1", "Use a number, like 7.5."],
])("hours typed as %j", (typed, want) => expect(readNumber(typed, [0, 16], "hours", 1)).toBe(want));
test.each([["71.45", 71.45], ["25", 25], ["24.9", "Use 25 to 350 kg."], ["350.5", "Use 25 to 350 kg."], ["71.455", "Use at most 2 decimals."], ["x", "Use a number, like 71.4."]])(
  "kg typed as %j", (typed, want) => expect(readNumber(typed, [25, 350], "kg", 2)).toBe(want));
