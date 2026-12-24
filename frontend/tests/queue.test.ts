import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { add, again, type CardioBody, countUnsent, dismiss, drop, fix, forget, type LocalSession, newKey, newOp, type Op, owner, read, type SetBody, stopSync, sync } from "../lib/queue";
import { saveSession } from "../lib/session";
import { fakeApi } from "./fakeApi";
import { fresh, lift, SESSION } from "./helpers";

fresh();
let s: ReturnType<typeof fakeApi>;
beforeEach(() => {
  s = fakeApi();
  saveSession(SESSION);
});
afterEach(() => {
  stopSync();
  vi.useRealTimers();
});

const NOW = "2026-12-23T04:00:00.000Z";
const local: LocalSession = { id: "w1", plan_session_id: "ps", name: "Full body B", started_at: NOW, exercises: [{ ...lift("Goblet squat"), id: "e1", plan_exercise_id: "Goblet squat" }] };
const begin = (id = "w1", exercise = "e1") =>
  newOp(id, { kind: "start", body: { id, idempotency_key: newKey(), plan_session_id: "ps", started_at: NOW, exercises: [{ id: exercise, plan_exercise_id: "Goblet squat" }] } });
const body = (over: Partial<SetBody> = {}): SetBody => ({ idempotency_key: newKey(), session_exercise_id: "e1", set_index: 1, is_warmup: false, load: 20, load_unit: "kg", reps: 10, ...over });
const set = (id: string, over: Partial<SetBody> = {}, sid = "w1") => newOp(sid, { kind: "set", body: body(over) }, id);
const del = (set_id: string) => newOp("w1", { kind: "delete", set_id });
const end = (kind: "finish" | "abandon", sid = "w1") => (kind === "finish" ? newOp(sid, { kind, body: { finished_at: NOW } }) : newOp(sid, { kind, body: {} }));
const put = (...ops: Op[]) => ops.forEach((o) => add("u1", o, local));
const paths = () => s.changes().map((c) => `${c.method} ${c.path.replace("/workouts", "")}`);
const states = () => read("u1").ops.map((o) => `${o.kind}:${o.state}${o.code && `:${o.code}`}`);
const stored = () => s.today.open_session!.exercises[0].sets;

test("made without signal, sent in the order made, one at a time", async () => {
  s.offline = true;
  put(begin(), set("a"), set("b", { replaces_set_id: "a", reps: 12 }), set("c", { set_index: 2 }), del("c"), end("finish"));
  await sync();
  expect(states()).toEqual(["start:waiting", "set:waiting", "set:waiting", "set:waiting", "delete:waiting", "finish:waiting"]);
  s.offline = false;
  let now = 0, most = 0;
  const real = fetch;
  vi.stubGlobal("fetch", async (...a: Parameters<typeof fetch>) => {
    most = Math.max(most, ++now);
    try { return await real(...a); } finally { now--; }
  });
  await Promise.all([sync(), sync(), sync()]);
  expect(paths()).toEqual(["POST ", "PUT /w1/sets/a", "PUT /w1/sets/b", "PUT /w1/sets/c", "DELETE /w1/sets/c", "POST /w1/finish"]);
  expect(most).toBe(1);
  expect(states().every((x) => x.endsWith(":sent"))).toBe(true);
  expect(read("u1").finished).toEqual({ id: "w1", at: NOW });
});

test("an answer that is lost: exactly the same request again, stored once", async () => {
  put(begin(), set("a"));
  s.loseNext = true;
  await sync();
  expect(states()).toEqual(["start:waiting", "set:waiting"]);
  await sync();
  const starts = s.changes().filter((c) => c.method === "POST");
  expect(starts).toHaveLength(2);
  expect(starts[0]).toEqual(starts[1]);
  s.loseNext = true;
  put(set("b", { set_index: 2 }));
  await sync();
  await sync();
  const b = s.changes().filter((c) => c.path.endsWith("/b"));
  expect(b).toHaveLength(2);
  expect(b[0]).toEqual(b[1]);
  expect(stored().map((x) => x.id)).toEqual(["a", "b"]);
});

test("a change added while another is being sent goes too", async () => {
  let go = () => {};
  s.hold = new Promise((r) => (go = r));
  put(begin());
  const first = sync();
  await vi.waitFor(() => expect(s.changes()).toHaveLength(1));
  put(set("a"));
  void sync();
  go();
  await first;
  expect(paths()).toEqual(["POST ", "PUT /w1/sets/a"]);
});

test("no answer: tried again by itself, waiting longer each time", async () => {
  vi.useFakeTimers();
  await owner("tok-1");
  s.offline = true;
  put(begin());
  const tried = () => vi.mocked(fetch).mock.calls.length;
  await sync();
  const n = tried();
  await vi.advanceTimersByTimeAsync(2100);
  expect(tried()).toBe(n + 1);
  await vi.advanceTimersByTimeAsync(2100);
  expect(tried()).toBe(n + 1);
  await vi.advanceTimersByTimeAsync(2000);
  expect(tried()).toBe(n + 2);
  s.offline = false;
  await vi.advanceTimersByTimeAsync(9000);
  expect(states()).toEqual(["start:sent"]);
});

test.each([500, 503, 429])("%i is not a refusal: it waits", async (status) => {
  put(begin());
  s.refuse = () => [status, status === 503 ? "busy" : ""];
  await sync();
  expect(states()).toEqual(["start:waiting"]);
});

test("a refused change holds back everything after it, and nothing is dropped", async () => {
  put(begin(), set("a"), set("b", { set_index: 2 }), end("finish"));
  s.refuse = (c) => (c.path.endsWith("/a") ? [422, "bad_set"] : null);
  await sync();
  await sync();
  expect(states()).toEqual(["start:sent", "set:refused:bad_set", "set:waiting", "finish:waiting"]);
  expect(paths()).toEqual(["POST ", "PUT /w1/sets/a"]);
});

describe("a refused set", () => {
  const refused = async (...more: Op[]) => {
    put(begin(), set("a"), ...more);
    s.refuse = (c) => (c.path.endsWith("/a") ? [422, "bad_set"] : null);
    await sync();
    return read("u1").ops.find((o) => o.id === "a")! as Extract<Op, { kind: "set" }>;
  };
  test("corrected goes under a new id, in its own place", async () => {
    const a = await refused(set("b", { set_index: 2 }));
    fix("u1", a, body({ reps: 9 }));
    await sync();
    const [, bad, good, b] = s.changes();
    expect(good.path).not.toBe(bad.path);
    expect(good.body.idempotency_key).not.toBe(bad.body.idempotency_key);
    expect(good.body.reps).toBe(9);
    expect(b.path).toBe("/workouts/w1/sets/b");
  });
  test("corrected, still a pain that stops the workout: the stop stays with it", async () => {
    const a = await refused();
    const stop = { text: "Stop.", number: "112" };
    fix("u1", a, body(), stop);
    expect(countUnsent().stop).toEqual(stop);
  });
  test("removed takes its own edits with it, and nothing else", async () => {
    const a = await refused(set("a2", { replaces_set_id: "a" }), set("b", { set_index: 2 }));
    drop("u1", a);
    await sync();
    expect(paths()).toEqual(["POST ", "PUT /w1/sets/a", "PUT /w1/sets/b"]);
  });
  test("deleted here since: there is nothing to ask", async () => {
    await refused(set("a2", { replaces_set_id: "a" }), del("a2"), set("b", { set_index: 1 }));
    expect(paths()).toEqual(["POST ", "PUT /w1/sets/a", "PUT /w1/sets/b"]);
    expect(stored().map((x) => x.id)).toEqual(["b"]);
  });
  test("an edit that was refused and then deleted deletes the set it was to replace", async () => {
    put(begin(), set("o"), set("a", { replaces_set_id: "o" }), del("a"));
    s.refuse = (c) => (c.path.endsWith("/a") ? [422, "bad_set"] : null);
    await sync();
    expect(paths().at(-1)).toBe("DELETE /w1/sets/o");
    expect(stored()).toEqual([]);
  });
  test("tried again goes exactly as it was", async () => {
    const a = await refused();
    s.refuse = null;
    again("u1", a);
    await sync();
    expect(s.changes()[1]).toEqual(s.changes()[2]);
    expect(states()).toEqual(["start:sent", "set:sent"]);
  });
});

test("an exercise swapped in while changes wait keeps its name here", () => {
  put(begin());
  add("u1", set("a", { session_exercise_id: "e2" }), { ...local, exercises: [...local.exercises, { ...lift("Row"), id: "e2", plan_exercise_id: null }] });
  expect(read("u1").session!.exercises.map((e) => e.name)).toEqual(["Goblet squat", "Row"]);
  expect(read("u1").session!.plan_session_id).toBe("ps");
});

test("a set to delete that the server never had is deleted", async () => {
  put(begin(), del("never"));
  await sync();
  expect(states()).toEqual(["start:sent", "delete:sent"]);
});

test("the sign-in ended: everything stays, and only the same person's sign-in sends it", async () => {
  put(begin(), set("a"));
  s.signedOut = true;
  const ended = vi.fn(() => true);
  await sync(ended);
  expect(ended).toHaveBeenCalledOnce();
  expect(states()).toEqual(["start:waiting", "set:waiting"]);
  s.signedOut = false;
  s.user = "u2";
  saveSession({ ...SESSION, token: "tok-2" });
  await sync();
  expect(s.changes().filter((c) => c.token === "tok-2")).toEqual([]);
  expect(countUnsent()).toEqual({ n: 0, refused: false, stop: null });
  expect(states()).toEqual(["start:waiting", "set:waiting"]);
  s.user = "u1";
  saveSession({ ...SESSION, token: "tok-3" });
  await sync();
  expect(states()).toEqual(["start:sent", "set:sent"]);
});

test("a start refused because another workout is open: that one's changes go first, then the start again", async () => {
  s.today = { ...s.today, state: "in_progress", open_session: { id: "other", started_at: NOW, exercises: [{ id: "x", exercise: lift("Row"), target: null, next: null, sets: [], last_time: null }] } };
  s.keys.set("other", "");
  put(begin(), set("a"));
  await sync();
  expect(states()).toEqual(["start:refused:session_open", "set:waiting"]);
  add("u1", end("abandon", "other"), { ...local, id: "other" });
  expect(read("u1").session?.id).toBe("w1");
  await sync();
  expect(paths()).toEqual(["POST ", "POST /other/abandon", "POST ", "PUT /w1/sets/a"]);
});

test("dropping a refused start takes its sets, and no other workout's", async () => {
  s.refuse = () => [409, "on_hold"];
  put(begin(), set("a"));
  await sync();
  drop("u1", read("u1").ops[0]);
  expect(read("u1")).toMatchObject({ session: null, ops: [], finished: null });
  expect(localStorage.getItem("ironpath.queue.u1")).toBeNull();
});

test("only what was sent can be forgotten", () => {
  put(begin(), set("a"));
  forget("u1", read("u1").ops.map((o) => o.id));
  expect(states()).toHaveLength(2);
});

test("a device that can't store it says so, and nothing is sent", async () => {
  const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("full", "QuotaExceededError"); });
  expect(add("u1", begin(), local)).toBe(false);
  spy.mockRestore();
  await sync();
  expect(s.changes()).toEqual([]);
});

test("storage that fails while sending stops the sending", async () => {
  put(begin());
  const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("full"); });
  await sync();
  expect(s.changes()).toHaveLength(1);
  s.refuse = () => [409, "on_hold"];
  await sync();
  expect(s.changes()).toHaveLength(2);
  spy.mockRestore();
});

test("two tabs: one lock around the sending", async () => {
  const request = vi.fn(async (_name: string, run: () => Promise<void>) => run());
  vi.stubGlobal("navigator", { locks: { request } });
  put(begin());
  await sync();
  expect(request).toHaveBeenCalledWith("ironpath.queue", expect.any(Function));
  expect(states()).toEqual(["start:sent"]);
});

test("stored text that can't be read counts as empty", () => {
  localStorage.setItem("ironpath.queue.u1", "{broken");
  expect(read("u1").ops).toEqual([]);
});

describe("cardio and notes", () => {
  const walk = (id: string, over: Partial<CardioBody> = {}): Op => ({ ...newOp("w1", { kind: "cardio", body: { idempotency_key: newKey(), workout_session_id: "w1", modality: "walk", started_at: NOW, duration_min: 20, ...over } }, id), number: "112" });
  const gone = (cardio_id: string) => newOp("w1", { kind: "cardio_delete", cardio_id });
  const note = (text: string, id: string): Op => ({ ...newOp("w1", { kind: "note", body: { text } }, id), number: "112" });

  test("sent in the order made with the sets, only what the server takes", async () => {
    s.offline = true;
    put(begin(), walk("c"), walk("d", { replaces_id: "c", duration_min: 25 }), note("fine", "n"), note("very fine", "m"), gone("d"), set("a"), end("finish"));
    await sync();
    s.offline = false;
    await sync();
    expect(paths()).toEqual(["POST ", "PUT /cardio/c", "PUT /cardio/d", "PUT /w1/notes", "PUT /w1/notes", "DELETE /cardio/d", "PUT /w1/sets/a", "POST /w1/finish"]);
    expect(s.changes().every((c) => !c.body || !("number" in c.body))).toBe(true);
    expect(read("u1").said).toEqual([]);
  });
  test("an answer that is lost is heard on the next try, once", async () => {
    put(begin());
    await sync();
    s.loseNext = true;
    put(note("chest pain", "n"));
    await sync();
    expect(read("u1").said).toEqual([]);
    await sync();
    expect(read("u1").said).toEqual([{ id: "n", sid: "w1", level: "red", text: "Something in your note, says the server.", support: null, number: "112" }]);
  });
  test("a cardio note is heard too; with an edit that only moves the minutes it is not said again", async () => {
    put(begin(), walk("c", { notes: "chest tight" }));
    await sync();
    expect(read("u1").said.map((m) => [m.id, m.level])).toEqual([["c", "red"]]);
    dismiss("u1", "c");
    put({ ...walk("d", { replaces_id: "c", notes: "chest tight" }), heard: true });
    await sync();
    expect(read("u1").said.map((m) => m.id)).toEqual(["d-notice"]); // why nothing changes, not the warning again
  });
  test("a refused entry deleted since is let go, but never one with a note nobody has checked", async () => {
    s.refuse = (c) => (c.path.includes("/cardio/") && c.method === "PUT" ? [422, "bad_time"] : null);
    put(begin(), walk("c"), gone("c"));
    await sync();
    expect(states()).toEqual(["start:sent"]);
    put(walk("d", { notes: "chest tight" }), gone("d"));
    await sync();
    expect(states()).toEqual(["start:sent", "cardio:refused:bad_time", "cardio_delete:waiting"]);
  });
  test("a refused edit deleted since deletes the entry it was to replace", async () => {
    put(begin(), walk("c"));
    await sync();
    s.refuse = (c) => (c.path.endsWith("/cardio/d") ? [422, "bad_time"] : null);
    put(walk("d", { replaces_id: "c" }), gone("d"));
    await sync();
    expect(paths().at(-1)).toBe("DELETE /cardio/c");
    expect(s.today.open_session!.cardio).toEqual([]);
  });
  test("an entry to delete that the server never had is deleted", async () => {
    put(begin(), gone("nope"));
    await sync();
    expect(states()).toEqual(["start:sent", "cardio_delete:sent"]);
  });
  test("a server that is down keeps a note waiting; one without a key refuses it", async () => {
    s.refuse = (c) => (c.path.endsWith("/notes") ? [503, ""] : null);
    put(begin(), note("fine", "n"));
    await sync();
    expect(states()).toEqual(["start:sent", "note:waiting"]);
    s.refuse = (c) => (c.path.endsWith("/notes") ? [503, "notes_unavailable"] : null);
    await sync();
    expect(states()).toEqual(["start:sent", "note:refused:notes_unavailable"]);
  });
  test("the sign-in ended: cardio and the note stay", async () => {
    put(begin(), walk("c"), note("fine", "n"));
    s.signedOut = true;
    await sync(() => true);
    expect(states()).toEqual(["start:waiting", "cardio:waiting", "note:waiting"]);
  });
});
