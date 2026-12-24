import { describe, expect, test } from "vitest";
import { ACTIVITIES, cardioAsLogged, cardioBody, cardioWords, detailsOf, NO_CARDIO, readCardio, startFor, type TypedCardio, typedCardio } from "../lib/cardio";
import { ALONE, newOp, type CardioOp, type Queue } from "../lib/queue";
import { shown } from "../lib/sets";
import { opened, session, walked, workout } from "./helpers";

const TZ = "Asia/Kolkata";
const NOW = new Date("2026-12-24T13:00:30Z"); // 18:30 in India
const typed = (over: Partial<TypedCardio> = {}): TypedCardio => ({ ...NO_CARDIO, activity: "walk", minutes: "20", started: "2026-12-24T18:10", ...over });
const read = (over: Partial<TypedCardio> = {}) => readCardio(typed(over), NOW, TZ);

test("the server's eight activities, each with the details that suit it", () => {
  expect(ACTIVITIES.map(([a]) => `${a}: ${detailsOf(a).join(" ")}`)).toEqual(["walk: distance speed", "incline_walk: distance incline speed", "run: distance incline speed",
    "cycle: distance speed", "swim: distance", "cross_trainer: distance", "stair: ", "other: distance"]);
  expect(detailsOf("kayak")).toEqual([]);
});
test("only what was told is sent, and the time is the user's own clock", () => {
  expect(read()).toEqual({ modality: "walk", started_at: "2026-12-24T12:40:00.000Z", duration_min: 20 });
  expect(read({ activity: "run", effort: "hard", distance: "3.25", incline: "0", speed: "9,5", note: "  windy ", pain: { score: "3", region: "knee", side: "left", quality: "unsure" } })).toEqual({
    modality: "run", started_at: "2026-12-24T12:40:00.000Z", duration_min: 20, intensity: "hard", distance_km: 3.25, incline_pct: 0, speed_kmh: 9.5, notes: "windy", pain: { score: 3, region: "knee", side: "left" } });
});
test("a detail typed for another activity is not sent", () => {
  expect(read({ activity: "stair", distance: "2", incline: "x", speed: "900" })).toEqual({ modality: "stair", started_at: "2026-12-24T12:40:00.000Z", duration_min: 20 });
});
test.each([
  [{ activity: "" }, "Choose the activity."], [{ minutes: "" }, "Add the minutes."], [{ minutes: "0" }, "The minutes must be 1 to 600."], [{ minutes: "601" }, "The minutes must be 1 to 600."],
  [{ minutes: "2.5" }, "Use a whole number for the minutes."], [{ started: "" }, "Add the day and time you started."], [{ started: "2026-12-24T18:31" }, "That start time hasn't come yet."],
  [{ distance: "0" }, "The distance must be 0.01 to 300."], [{ distance: "301" }, "The distance must be 0.01 to 300."], [{ speed: "61" }, "The speed must be 0.1 to 60."],
  [{ activity: "run", incline: "41" }, "The incline must be 0 to 40."], [{ pain: { score: "", region: "knee", side: "", quality: "" } }, "Choose how bad the pain is."],
  [{ pain: { score: "3", region: "", side: "", quality: "" } }, "Choose where it hurts."],
])("%o: %s", (over, said) => expect(read(over)).toBe(said));
test("the server takes no start more than 7 days ago, also for an edit that keeps it", () => {
  expect(read({ started: "2026-12-17T18:31" })).toMatchObject({ started_at: "2026-12-17T13:01:00.000Z" });
  expect(read({ started: "2026-12-17T18:30" })).toBe("That was more than 7 days ago, so it can't be saved.");
  const old = walked("c", { started_at: "2026-12-17T13:00:00Z" });
  expect(readCardio(typedCardio(old, TZ), NOW, TZ, old)).toMatch(/^That was more than 7 days ago/);
});
test("outside a workout the body names none", () => {
  const said = { modality: "walk", started_at: "x", duration_min: 5 };
  expect(cardioBody(said, ALONE, "old")).toEqual({ ...said, idempotency_key: expect.any(String), replaces_id: "old" });
});
test("600 minutes is the most", () => expect(read({ minutes: "600" })).toMatchObject({ duration_min: 600 }));

test("the start time offered is now less the minutes, on the user's clock, also over midnight", () => {
  expect(startFor("20", NOW, TZ)).toBe("2026-12-24T18:10");
  expect(startFor("30", new Date("2026-12-24T18:40:00Z"), TZ)).toBe("2026-12-24T23:40");
  expect(["", "x", "601"].map((m) => startFor(m, NOW, TZ))).toEqual(["", "", ""]);
});
test("an edit keeps the exact start, the pain and the note; a changed start is the new one", () => {
  const old = walked("c1", { started_at: "2026-12-24T12:40:17.5Z", notes: "windy", pain: { score: 9, region: "left low back", quality: "sharp" }, distance_km: 1.5, intensity: "easy" });
  const form = typedCardio(old, TZ);
  expect(readCardio(form, NOW, TZ, old)).toEqual({ modality: "walk", started_at: "2026-12-24T12:40:17.5Z", duration_min: 20, intensity: "easy", distance_km: 1.5, notes: "windy",
    pain: { score: 9, region: "low_back", side: "left", quality: "sharp" } });
  expect(readCardio({ ...form, started: "2026-12-24T18:00" }, NOW, TZ, old)).toMatchObject({ started_at: "2026-12-24T12:30:00.000Z" });
});
test("in words: no note text, no calories, no steps", () => {
  expect(cardioWords(walked("c", { modality: "incline_walk", duration_min: 1, intensity: "easy", distance_km: 1.5, incline_pct: 0, speed_kmh: 5.5, notes: "ate 1200 kcal", pain: { score: 3, region: "left knee", quality: null } })))
    .toBe("Incline walk: 1 minute, easy, 1.5 km, 0% incline, 5.5 km/h, left knee pain 3 out of 10, with a note");
  expect(cardioWords(walked("c", { modality: "kayak" }))).toBe("Cardio: 20 minutes");
});

describe("on top of the server's copy", () => {
  const op = (id: string, over: { replaces?: string; started?: string } = {}, state: CardioOp["state"] = "waiting") => ({
    ...newOp("s1", { kind: "cardio", body: cardioBody({ modality: "run", started_at: over.started ?? new Date().toISOString(), duration_min: 5 }, "s1", over.replaces) }, id), state }) as CardioOp;
  const now = (notes: string | null, ...ops: Queue["ops"]) =>
    shown(workout({ state: "in_progress", open_session: { ...session(opened("Goblet squat", 0)), cardio: [walked("c1", { started_at: "2020-02-01T00:00:00Z" }), walked("c2", { started_at: "2020-03-01T00:00:00Z" })], notes } }), { session: null, ops, finished: null, said: [], once: null })!.session;
  const marks = (...ops: Queue["ops"]) => now(null, ...ops).cardio.map((c) => `${c.id}:${c.mark}`);
  test("added, edited, deleted, by the time they began", () => {
    expect(marks(op("n"), op("r", {}, "refused"), op("z", { started: "2020-01-01T00:00:00Z" }, "sent"))).toEqual(["z:synced", "c1:synced", "c2:synced", "n:device", "r:attention"]);
    expect(marks(op("n", { replaces: "c1" }), newOp("s1", { kind: "cardio_delete", cardio_id: "c2" }))).toEqual(["n:device"]);
    expect(marks(op("c1", { started: "2020-02-01T00:00:00Z" }, "sent"))).toEqual(["c1:synced", "c2:synced"]);
  });
  test("the newest note counts", () => {
    const note = (text: string) => newOp("s1", { kind: "note", body: { text } });
    expect(now("old").note).toEqual({ text: "old", mark: "synced" });
    expect(now("old", note("a"), note("b")).note).toEqual({ text: "b", mark: "device" });
    expect(now(null).note).toBeNull();
  });
  test("a new key each time, and the body names its workout", () => {
    const a = op("a").body, b = op("b", { replaces: "a" }).body;
    expect(a.idempotency_key).not.toBe(b.idempotency_key);
    expect([a.workout_session_id, a.replaces_id, b.replaces_id]).toEqual(["s1", undefined, "a"]);
    expect(cardioAsLogged(op("a"))).toMatchObject({ id: "a", distance_km: null, notes: null, pain: null });
  });
});
