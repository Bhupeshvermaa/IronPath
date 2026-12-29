import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import CoachPage from "../app/coach/page";
import { SafetyBanner } from "../components/SafetyBanner";
import { TodayCard } from "../components/TodayCard";
import { steps } from "../lib/chat";
import { readCopy, saveCopy } from "../lib/copy";
import { clearSession, saveSession } from "../lib/session";
import type { Card, Reply, Safety } from "../lib/types";
import { board, fresh, router, SESSION, today } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(window.location.search) };
});
fresh();
const KEY = "ironpath.chat";
const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.queryByRole("button", { name }) as HTMLButtonElement | null;
const press = (name: string) => fireEvent.click(button(name)!);
const box = () => screen.getByLabelText("Message the coach", { selector: "textarea" }) as HTMLTextAreaElement;
const kept = () => JSON.parse(localStorage.getItem(KEY) ?? "null");
const after = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

const HOLD: Safety = { emergency_number: "112", holds: [{ ref: "h", value: { pattern: null, reason_code: "NOTE,S1_CHEST_PAIN" } }] };
const LIFT: Card = { confirm_id: "c1", kind: "lift_hold", summary: "Lift the safety hold set on 25 Dec 2026 (chest pain in a workout note)? Confirm only if a doctor has checked this." };
const reply = (over: Partial<Reply> = {}): Reply => ({ message_markdown: "Good to hear from you.", safety_level: "none", receipts: [], confirmations: [], question: null, ...over });
const frame = (name: string, data: unknown = {}) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
const done = (r: unknown = reply()) => ["received", "facts_logged", "context_ready", "decided", "writing"].map((n) => frame(n)).join("") + frame("done", r);

type Line = string | string[] | { slow: string[] } | "silent" | "down" | number; // slow: 8 seconds before each part
/** The coach's side of the server. lines: what each opened stream gives, in turn; the last one again and again. */
function coach(over: { safety?: Safety | null; blocked?: string | null; cards?: Card[]; lines?: Line[] } = {}) {
  const s = {
    safety: over.safety ?? null, blocked: over.blocked ?? (over.safety ? "on_hold" : null), cards: over.cards ?? [], lines: over.lines ?? [done()],
    sent: [] as { message: string; idempotency_key: string }[], confirmed: [] as string[], opened: 0, tokens: [] as string[],
    left: null as Safety | null, // a hold that stays after a card
    post: 202 as number | "down", confirm: 200 as number | "down" | "lost", load: "up" as "up" | "down" | "odd", hold: null as Promise<void> | null,
  };
  const json = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const path = `${init.method ?? "GET"} ${url.split("/api/v1")[1]}`;
    s.tokens.push((init.headers as Record<string, string>).Authorization);
    if (path === "GET /dashboard" || path === "GET /confirmations") {
      if (s.load === "down") throw new TypeError("Failed to fetch");
      if (path === "GET /confirmations") return json(200, { confirmations: s.cards });
      if (s.load === "odd") return json(200, { local_date: "2026-12-25", cards: {} });
      return json(200, board({ safety: s.safety, today: s.blocked ? today({ state: s.blocked, blocked: s.blocked, planned: null, notes: ["The server's reason."] }) : today() }));
    }
    if (path.startsWith("GET /coach/history")) return json(200, { timezone: "Asia/Kolkata", messages: [], next_before: null });
    if (path === "POST /coach/chat") {
      if (s.post === "down") throw new TypeError("Failed to fetch");
      if (s.post !== 202) return json(s.post, { detail: "no" });
      s.sent.push(JSON.parse(init.body as string));
      return json(202, { event_id: `e${s.sent.length}` });
    }
    if (path.startsWith("GET /coach/stream/")) {
      const line = s.lines[Math.min(s.opened++, s.lines.length - 1)];
      if (line === "down") throw new TypeError("Failed to fetch");
      if (typeof line === "number") return json(line);
      const enc = new TextEncoder();
      return new Response(new ReadableStream({ start(c) {
        if (line === "silent") return;
        if (typeof line === "object" && !Array.isArray(line)) return void line.slow.forEach((part, i) => setTimeout(() => c.enqueue(enc.encode(part)), 8000 * (i + 1)));
        for (const part of [line].flat()) c.enqueue(enc.encode(part));
        c.close();
      } }), { status: 200 });
    }
    if (path.startsWith("POST /confirmations/")) {
      if (s.confirm === "down") throw new TypeError("Failed to fetch");
      if (s.hold) await s.hold;
      if (typeof s.confirm === "number" && s.confirm !== 200) return json(s.confirm, { detail: "no" });
      const id = path.split("/").at(-1)!;
      s.confirmed.push(id);
      s.cards = s.cards.filter((c) => c.confirm_id !== id);
      s.safety = s.left;
      s.blocked = s.left && "on_hold";
      if (s.confirm === "lost") throw new TypeError("Failed to fetch");
      return json(200, { kind: "lift_hold", event_id: "e" });
    }
    throw new Error(`an unexpected request: ${path}`);
  }));
  return s;
}
async function open() {
  render(<CoachPage />);
  await after(10);
}
async function say(words: string, ms = 10) {
  fireEvent.change(box(), { target: { value: words } });
  press("Send");
  await after(ms);
}
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-25T04:00:00Z") });
  saveSession(SESSION);
});
afterEach(() => vi.useRealTimers());

describe("lifting a pause", () => {
  test("told, offered, confirmed: the warning goes only once the server says so", async () => {
    const s = coach({ safety: HOLD });
    await open();
    expect(text()).toContain("Training and cardio are paused");
    expect(text()).toContain("If a doctor has checked you, tell the coach here.");
    expect(screen.queryByRole("link", { name: /Has a doctor/ })).toBeNull();
    s.lines = [done(reply({ message_markdown: "Confirm the card below.", confirmations: [LIFT] }))];
    s.cards = [LIFT];
    await say("My doctor checked me and I'm fine");
    expect(text()).toContain("Confirm the card below.");
    expect(screen.getAllByText(LIFT.summary!)).toHaveLength(1); // in the reply and in the list, shown once
    expect(text()).toContain("Training and cardio are paused");
    press("Confirm");
    await after(10);
    expect(s.confirmed).toEqual(["c1"]);
    expect(text()).toContain("Saved.");
    expect(text()).not.toMatch(/are paused|Lift the safety hold|tell the coach here/);
    expect(text()).toContain("Confirm the card below."); // the conversation stays
  });
  test.each([
    ["the last hold", LIFT, null, 200, false], ["one of two holds", LIFT, HOLD, 200, true], ["another card", { ...LIFT, kind: "change_goal" }, null, 200, true], ["a used card", LIFT, null, 410, true],
  ])("%s: whether a note's \"training is paused\" still stands", async (_n, c, left, status, stays) => {
    saveCopy(SESSION.token, Date.now(), "u1", { today: { blocked: "on_hold" } } as never);
    localStorage.setItem("ironpath.queue.u1", JSON.stringify({ session: null, ops: [], finished: null, once: null,
      said: [{ id: "m1", level: "red", text: "Paused, says the note.", support: null, number: "112" }, { id: "m2", level: "support", text: "Thank you for telling me.", support: null, number: "112" }] }));
    const s = coach({ safety: HOLD, cards: [c] });
    s.left = left;
    s.confirm = status;
    await open();
    expect(text()).toContain("Paused, says the note.");
    press("Confirm");
    await after(10);
    expect(text().includes("Paused, says the note.")).toBe(stays);
    expect(text()).toContain("Thank you for telling me.");
  });
  test("a card still open comes back after a reload; Not now changes nothing", async () => {
    const s = coach({ safety: HOLD, cards: [LIFT] });
    await open();
    press("Not now");
    expect(text()).toContain("Nothing was changed.");
    expect(button("Confirm")).toBeNull();
    expect(s.confirmed).toEqual([]);
    cleanup();
    await open();
    expect(button("Confirm")).toBeTruthy();
  });
  test("a double tap confirms once, and nothing else can be confirmed meanwhile", async () => {
    const s = coach({ safety: HOLD, cards: [LIFT, { ...LIFT, confirm_id: "c2", summary: "Another?" }] });
    let go = () => {};
    s.hold = new Promise<void>((r) => (go = r));
    await open();
    const [one, two] = screen.getAllByRole("button", { name: "Confirm" });
    act(() => { // all before the page is drawn again
      one.click();
      one.click();
      two.click();
    });
    await after(10);
    expect(text()).not.toContain("Saved.");
    expect((screen.getAllByRole("button", { name: "Not now" })[1] as HTMLButtonElement).disabled).toBe(true);
    go();
    await after(10);
    expect(s.confirmed).toEqual(["c1"]);
    press("Confirm");
    await after(10);
    expect(s.confirmed).toEqual(["c1", "c2"]);
  });
  test.each([[410, "already used or has expired"], [409, "no longer applies. Nothing was changed."]])("refused (%i): said, the card goes, the pause stays", async (status, words) => {
    const s = coach({ safety: HOLD, cards: [LIFT] });
    s.confirm = status;
    await open();
    press("Confirm");
    await after(10);
    expect(text()).toContain(words);
    expect(button("Confirm")).toBeNull();
    expect(text()).toContain("are paused");
    expect(text()).not.toContain("Saved.");
  });
  test("a lost answer is never called saved; what the server holds is shown", async () => {
    const s = coach({ safety: HOLD, cards: [LIFT] });
    s.confirm = "lost";
    await open();
    press("Confirm");
    await after(10);
    expect(text()).toContain("couldn't tell whether that was saved");
    expect(text()).not.toContain("Saved.");
    expect(text()).not.toContain("are paused"); // it had been
    expect(button("Confirm")).toBeNull();
  });
  test("no signal at all: the card and the pause stay, and it can be confirmed again", async () => {
    const s = coach({ safety: HOLD, cards: [LIFT] });
    await open();
    s.confirm = s.load = "down";
    press("Confirm");
    await after(10);
    expect(text()).toContain("couldn't tell whether that was saved");
    expect(text()).toContain("are paused");
    s.confirm = 200;
    s.load = "up";
    press("Confirm");
    await after(10);
    expect(s.confirmed).toEqual(["c1"]);
    expect(text()).not.toContain("are paused");
  });
  test.each([["an unknown kind", { ...LIFT, kind: "new_kind" }], ["no words", { ...LIFT, summary: null }]])("%s: it can't be confirmed here", async (_n, c) => {
    coach({ cards: [c] });
    await open();
    expect(text()).toContain("Update needed");
    expect(button("Confirm")).toBeNull();
  });
  test("a card taken elsewhere goes once the server no longer lists it, and is never shown twice", async () => {
    const s = coach({ cards: [LIFT], lines: [done(reply({ confirmations: [LIFT] }))] });
    await open();
    s.load = "down";
    await say("My doctor checked me");
    expect(screen.getAllByRole("button", { name: "Confirm" })).toHaveLength(1);
    s.load = "up";
    s.cards = [];
    fireEvent(document, new Event("visibilitychange"));
    await after(10);
    expect(button("Confirm")).toBeNull();
  });
  test("a health screen waiting for a doctor: said, with the server's reason", async () => {
    coach({ blocked: "clearance_pending" });
    await open();
    expect(text()).toContain("Waiting for a doctor's OK");
    expect(text()).toContain("The server's reason.");
    expect(text()).toContain("tell the coach here");
    expect(screen.queryByRole("link", { name: /Has a doctor/ })).toBeNull();
  });
  test("pregnancy and no safe exercises are said, but no doctor's word is asked for", async () => {
    coach({ blocked: "pregnancy" });
    await open();
    expect(text()).toContain("No training plan right now");
    expect(text()).not.toContain("tell the coach here");
  });
  test("no answer never looks like no pause", async () => {
    const s = coach({ safety: HOLD });
    s.load = "down";
    render(<CoachPage />);
    expect(text()).toContain("Loading…");
    await after(10);
    expect(text()).toContain("couldn't reach Iron Path");
    s.load = "up";
    press("Try again");
    await after(10);
    expect(text()).toContain("are paused");
    s.load = "down";
    fireEvent(document, new Event("visibilitychange"));
    await after(10);
    expect(text()).toContain("are paused");
    s.load = "odd";
    fireEvent(document, new Event("visibilitychange"));
    await after(10);
    expect(text()).toContain("can't read the answer");
  });
});

describe("the reply", () => {
  test("the words, what was saved, the fixed cards and the question; as text, never as code", async () => {
    coach({ lines: [done(reply({ message_markdown: "**Rest** today.\n<img src=x onerror=alert(1)>", receipts: [{ summary: "slept 4 hours" }], relief: { text: "While it settles." }, support: { text: "Call this line." }, question: "How bad is it?" }))] });
    await open();
    await say("  slept 4 hours  ");
    for (const t of ["Rest today.", "<img src=x", "Saved: slept 4 hours", "While it settles.", "Call this line.", "How bad is it?"]) expect(text()).toContain(t);
    expect(text()).not.toContain("**");
    expect(document.querySelector("img")).toBeNull();
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Coach"); // brought into view
    expect(box().value).toBe("");
    expect(text()).not.toContain("Saved: While");
  });
  test("nothing saved: nothing said about saving", async () => {
    coach();
    await open();
    await say("hello");
    expect(text()).not.toContain("Saved");
  });
  test("red: an alert, the saved workout goes at once, and the warning follows", async () => {
    const s = coach({ lines: [done(reply({ message_markdown: "Please stop exercising now.", safety_level: "red" }))] });
    await open();
    saveCopy(SESSION.token, Date.now(), "u1", { today: { blocked: null } } as never);
    expect(readCopy()?.page).toBeTruthy();
    s.safety = HOLD;
    s.blocked = "on_hold";
    await say("chest pain");
    expect(screen.getAllByRole("alert").some((a) => a.textContent!.includes("Please stop exercising now."))).toBe(true);
    expect(readCopy()?.page).toBeNull();
    expect(screen.getByRole("link", { name: "Call 112" })).toBeTruthy();
  });
  test("red with a part this version can't read: the saved workout goes all the same", async () => {
    coach({ lines: [done({ safety_level: "red" })] });
    await open();
    saveCopy(SESSION.token, Date.now(), "u1", { today: { blocked: null } } as never);
    await say("chest pain");
    expect(readCopy()?.page).toBeNull();
    expect(text()).toContain("this version of the app can't show it");
    expect(kept().text).toBe("chest pain");
  });
  test("a page that finds training paused takes the saved workout away", async () => {
    saveCopy(SESSION.token, Date.now(), "u1", { today: { blocked: null } } as never);
    await after(5);
    coach({ blocked: "clearance_pending" });
    await open();
    expect(readCopy()?.page).toBeNull();
  });
  test("the message couldn't be read: its words come back, and go again under a new key", async () => {
    const s = coach({ lines: [done(reply({ message_markdown: "Nothing was saved.", degraded: "extraction_unavailable" })), done()] });
    await open();
    await say("slept 4 hours");
    expect(text()).toContain("Nothing was saved.");
    expect(box().value).toBe("slept 4 hours");
    press("Send");
    await after(10);
    expect(s.sent.map((m) => m.message)).toEqual(["slept 4 hours", "slept 4 hours"]);
    expect(s.sent[0].idempotency_key).not.toBe(s.sent[1].idempotency_key);
  });
  test("an offered card shows even when the list can't be loaded", async () => {
    const s = coach({ safety: HOLD, lines: [done(reply({ confirmations: [LIFT] }))] });
    await open();
    s.load = "down";
    await say("My doctor checked me");
    expect(button("Confirm")).toBeTruthy();
    expect(text()).toContain("are paused");
  });
  test.each([["no words", { message_markdown: "" }], ["no level", { safety_level: undefined }], ["a card without id", { confirmations: [{ kind: "lift_hold", summary: "x" }] }], ["no receipts", { receipts: undefined }], ["an odd support card", { support: {} }], ["an odd question", { question: 3 }]])("%s: not shown as a reply, and kept", async (_n, over) => {
    coach({ lines: [done({ ...reply(), ...over })] });
    await open();
    await say("hello");
    expect(text()).toContain("can't show it");
    expect(kept().text).toBe("hello");
  });
});

describe("sent once", () => {
  test("kept on the device until its reply is here; while it runs nothing else goes", async () => {
    const s = coach({ lines: ["silent"] });
    await open();
    await say("hello");
    expect(kept()).toEqual({ text: "hello", key: s.sent[0].idempotency_key });
    expect(text()).toContain("Sending…");
    fireEvent.change(box(), { target: { value: "more" } });
    expect(button("Send")!.disabled).toBe(true);
    fireEvent.submit(screen.getByRole("form"));
    await after(10);
    expect(s.sent).toHaveLength(1);
    expect(button("Send again")).toBeNull();
  });
  test("answered: nothing is left on the device", async () => {
    coach();
    await open();
    await say("hello");
    expect(localStorage.getItem(KEY)).toBeNull();
  });
  test("a reload in the middle: shown, sent by the user under the same key, answered", async () => {
    const s = coach({ lines: ["silent"] });
    await open();
    await say("slept 4 hours");
    cleanup();
    await after(200_000);
    expect(s.opened).toBe(1); // the page that was left asks no more
    s.lines = [done()];
    render(<StrictMode><CoachPage /></StrictMode>);
    await after(10);
    expect(text()).toContain("slept 4 hours");
    expect(text()).toContain("has no reply yet");
    expect(s.sent).toHaveLength(1);
    press("Send again");
    await after(10);
    expect(text()).toContain("Good to hear from you.");
    expect(s.sent[1]).toEqual(s.sent[0]);
    expect(kept()).toBeNull();
  });
  test("no answer to the message itself: the same key goes again", async () => {
    const s = coach();
    s.post = "down";
    await open();
    await say("hello");
    expect(text()).toContain("We couldn't get the reply");
    const { key } = kept();
    s.post = 202;
    press("Send again");
    await after(10);
    expect(s.sent).toEqual([{ message: "hello", idempotency_key: key }]);
  });
  test("a double tap on Send again sends once", async () => {
    const s = coach();
    localStorage.setItem(KEY, JSON.stringify({ text: "hello", key: "key-hello" }));
    await open();
    const again = button("Send again")!;
    act(() => {
      again.click();
      again.click();
    });
    await after(10);
    expect(s.sent).toHaveLength(1);
  });
  test("removed: gone from the page and the device, and it says what that doesn't do", async () => {
    const s = coach();
    s.post = "down";
    await open();
    await say("hello");
    expect(text()).toContain("doesn't undo anything the coach already saved");
    press("Remove from this page");
    expect(kept()).toBeNull();
    expect(text()).not.toMatch(/hello|couldn't get/);
  });
  test("refused before it was stored: the words come back", async () => {
    const s = coach();
    s.post = 422;
    await open();
    await say("hello");
    expect(text()).toContain("couldn't be sent");
    expect(box().value).toBe("hello");
    expect(kept()).toBeNull();
  });
  test("one waiting in another tab goes first, and the new words stay", async () => {
    const s = coach();
    await open();
    localStorage.setItem(KEY, JSON.stringify({ text: "from the other tab", key: "other-key" }));
    await say("mine");
    expect(s.sent).toEqual([]);
    expect(text()).toContain("from the other tab");
    expect(box().value).toBe("mine");
    expect(kept().key).toBe("other-key");
  });
  test("a reply never removes another tab's message", async () => {
    const s = coach({ lines: ["silent", done()] });
    await open();
    await say("hello");
    localStorage.setItem(KEY, JSON.stringify({ text: "theirs", key: "other-key" }));
    await after(21_000);
    expect(s.opened).toBe(2);
    expect(kept().key).toBe("other-key");
  });
  test("a device that can't keep it still sends it", async () => {
    const s = coach();
    await open();
    const put = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("full"); });
    s.lines = ["silent"];
    await say("chest pain");
    fireEvent.change(box(), { target: { value: "more" } });
    fireEvent.submit(screen.getByRole("form"));
    await after(10);
    put.mockRestore();
    expect(s.sent.map((m) => m.message)).toEqual(["chest pain"]);
    expect(box().value).toBe("more");
  });
  test("an empty message isn't sent", async () => {
    const s = coach();
    await open();
    fireEvent.change(box(), { target: { value: "   " } });
    fireEvent.submit(screen.getByRole("form"));
    await after(10);
    expect(s.sent).toEqual([]);
  });
});

describe("the line to the server", () => {
  test("steps in halves, several at once, with signs of life between", () => {
    expect(steps(": keepalive\n\nevent: received\ndata: {}\n\nevent: do")).toEqual({ found: [{ name: "received", data: "{}" }], rest: "event: do" });
    expect(steps("event: a\ndata: 1\n\nevent: b\ndata: 2\n\n").found).toHaveLength(2);
  });
  test("a reply cut anywhere is put together again", async () => {
    const all = done(reply({ message_markdown: "Whole again." }));
    coach({ lines: [[all.slice(0, 9), all.slice(9, 200), ": keepalive\n\n".slice(0, 0), all.slice(200)]] });
    await open();
    await say("hello");
    expect(text()).toContain("Whole again.");
  });
  test("cut before the end: opened again, sent once", async () => {
    const s = coach({ lines: [frame("received"), "down", 503, done()] });
    await open();
    await say("hello");
    expect(text()).toContain("Reading your message…");
    await after(4000);
    expect(text()).toContain("Good to hear from you.");
    expect([s.sent.length, s.opened]).toEqual([1, 4]);
  });
  test("20 seconds of silence count as cut; in the end the user is told", async () => {
    const s = coach({ lines: ["silent"] });
    await open();
    await say("hello");
    await after(19_000);
    expect(s.opened).toBe(1);
    await after(2000);
    expect(s.opened).toBe(2);
    await after(140_000);
    expect(s.opened).toBe(6);
    expect(text()).toContain("We couldn't get the reply");
    expect(button("Send again")).toBeTruthy();
    expect(kept().text).toBe("hello");
  });
  test("a long wait with signs of life is not silence", async () => {
    const s = coach({ lines: [{ slow: [": keepalive\n\n", ": keepalive\n\n", ": keepalive\n\n", ": keepalive\n\n", done()] }] });
    await open();
    await say("hello");
    await after(41_000);
    expect(s.opened).toBe(1);
    expect(text()).toContain("Good to hear from you.");
  });
  test("the server gives up: its own words, and the same key again", async () => {
    const s = coach({ lines: [frame("error", { error: "busy", action: "resend_same_key", message: "Still working, says the server." }), done()] });
    await open();
    await say("hello");
    expect(text()).toContain("Still working, says the server.");
    expect(s.opened).toBe(1);
    press("Send again");
    await after(10);
    expect(s.sent[1]).toEqual(s.sent[0]);
    expect(text()).not.toContain("Still working");
  });
  test("an id the server no longer knows: told at once, not asked again and again", async () => {
    const s = coach({ lines: [404] });
    await open();
    await say("hello");
    expect(s.opened).toBe(1);
    expect(text()).toContain("We couldn't get the reply");
  });
  test("the token goes in the header, never in the address", async () => {
    const s = coach();
    await open();
    await say("hello");
    expect(s.tokens.every((t) => t === `Bearer ${SESSION.token}`)).toBe(true);
    expect(vi.mocked(fetch).mock.calls.some(([u]) => String(u).includes(SESSION.token))).toBe(false);
  });
});

describe("whose conversation it is", () => {
  test("the sign-in ended: to the sign-in page, with nothing left on the device", async () => {
    coach({ lines: [401] });
    await open();
    await say("hello");
    expect(router.replace).toHaveBeenCalledWith("/signin");
    expect(localStorage.getItem(KEY)).toBeNull();
  });
  test("it ended while a card was confirmed: nothing is called saved", async () => {
    const s = coach({ cards: [LIFT] });
    s.confirm = 401;
    await open();
    press("Confirm");
    await after(10);
    expect(router.replace).toHaveBeenCalledWith("/signin");
    expect(text()).not.toContain("Saved.");
  });
  test("signing in or out takes a waiting message away", () => {
    for (const change of [() => clearSession(), () => void saveSession({ ...SESSION, token: "tok-2" })]) {
      saveSession(SESSION);
      localStorage.setItem(KEY, JSON.stringify({ text: "x", key: "k" }));
      change();
      expect(localStorage.getItem(KEY)).toBeNull();
    }
  });
  test("someone else signs in in another tab: the conversation, the draft and the running reply go", async () => {
    const s = coach({ lines: [done(), "silent", done(reply({ message_markdown: "For the first one." }))] });
    await open();
    await say("my secret");
    await say("second");
    fireEvent.change(box(), { target: { value: "a draft" } });
    saveSession({ ...SESSION, token: "tok-2" });
    fireEvent(window, new StorageEvent("storage", { key: "ironpath.session" }));
    await after(200_000);
    expect(text()).not.toMatch(/my secret|second|Good to hear|For the first one/);
    expect(box().value).toBe("");
    s.lines = [done(reply({ message_markdown: "For the new one." }))];
    await say("hi");
    expect(text()).toContain("For the new one.");
  });
});

describe("the way in from a pause", () => {
  const link = () => screen.queryByRole("link", { name: "Has a doctor checked you? Tell the coach." });
  const paused = (blocked: string) => today({ state: blocked, blocked, planned: null });
  test("from the safety card", () => {
    render(<SafetyBanner safety={HOLD} />);
    expect(link()!.getAttribute("href")).toBe("/coach");
  });
  test.each([["on_hold", undefined, true], ["on_hold", "/workout", false], ["clearance_pending", "/workout", true], ["clearance_pending", undefined, true], ["pregnancy", undefined, false], ["no_safe_exercises", undefined, false]])("today's card, %s, linking to %s: %s", (blocked, href, shown) => {
    render(<TodayCard today={paused(blocked)} href={href} />);
    expect(link() !== null).toBe(shown);
  });
  test("none while training is fine", () => {
    render(<TodayCard today={today()} />);
    expect(link()).toBeNull();
  });
  test("Coach is the last tab, and marked on its page", async () => {
    coach();
    await open();
    const tabs = [...screen.getByRole("navigation", { name: "Main" }).querySelectorAll("a")];
    expect(tabs.map((t) => [t.textContent, t.getAttribute("href"), t.getAttribute("aria-current")])).toEqual([["Today", "/", null], ["Food", "/food", null], ["", "/workout", null], ["Coach", "/coach", "page"]]);
  });
});
