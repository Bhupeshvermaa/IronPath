// Older messages on the Coach page. What may be read is the server's to say: backend/tests/test_chat_history.py.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import CoachPage from "../app/coach/page";
import { keepMessage } from "../lib/chat";
import { clearSession, saveSession } from "../lib/session";
import type { Card, OldMessage, Reply, Safety } from "../lib/types";
import { board, fresh, router, SESSION, today } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams() };
});
fresh();
const scrolled = vi.fn(), moved = vi.fn();
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-25T04:00:00Z"), toFake: ["Date"] }); // 9:30 am in India
  saveSession(SESSION);
  Element.prototype.scrollIntoView = function (this: Element) { scrolled(this); };
  window.scrollBy = moved as never;
});
afterEach(() => {
  vi.useRealTimers();
  scrolled.mockClear();
  moved.mockClear();
  Reflect.deleteProperty(Element.prototype, "scrollIntoView");
});

type Mine = Extract<OldMessage, { from: "user" }>;
type Theirs = Extract<OldMessage, { from: "coach" }>;
const me = (id: string, text: string | null, over: Partial<Mine> = {}): Mine => ({ id, from: "user", created_at: "2026-12-24T05:00:00+00:00", text, hidden: text === null, key: `k-${id}`, ...over });
const coach = (id: string, text: string | null, over: Partial<Theirs> = {}): Theirs => ({ id, from: "coach", created_at: "2026-12-24T05:00:05+00:00", text, hidden: text === null, event_id: `e-${id}`, question: null, receipts: [], support: null, relief: null, ...over });
const HOLD: Safety = { emergency_number: "112", holds: [{ ref: "h", value: { pattern: null, reason_code: "S1_CHEST_PAIN" } }] };
const REPLY: Reply = { message_markdown: "Good to hear from you.", safety_level: "none", receipts: [], confirmations: [], question: null };

/** list: everything stored, oldest first. The server pages it as the real one does. */
function server(list: OldMessage[], over: { safety?: Safety; cards?: Card[]; reply?: Partial<Reply> } = {}) {
  const s = { list, safety: over.safety ?? null, reply: { ...REPLY, ...over.reply }, fail: null as null | "down" | "odd" | 401, asked: [] as string[], hold: null as Promise<void> | null,
    answered: null as null | ((key: string, text: string) => void) };
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const path = url.split("/api/v1")[1];
    if (path === "/dashboard") return json(board({ safety: s.safety, today: s.safety ? today({ state: "on_hold", blocked: "on_hold", planned: null }) : today() }));
    if (path === "/confirmations") return json({ confirmations: over.cards ?? [] });
    if (path.startsWith("/coach/history")) {
      s.asked.push(path.split("?")[1]);
      if (s.hold) await s.hold;
      if (s.fail === "down") throw new TypeError("Failed to fetch");
      if (s.fail === 401) return json({}, 401);
      if (s.fail === "odd") return json({ timezone: "Asia/Kolkata", messages: [{ id: "x" }], next_before: null });
      const q = new URLSearchParams(path.split("?")[1]), at = q.get("before") ? s.list.findIndex((m) => m.id === q.get("before")) : s.list.length;
      const from = Math.max(0, at - Number(q.get("limit")));
      return json({ timezone: "Asia/Kolkata", messages: s.list.slice(from, at), next_before: from > 0 ? s.list[from].id : null });
    }
    if (init.method === "POST") {
      const { message, idempotency_key: key } = JSON.parse(init.body as string);
      s.answered?.(key, message);
      return json({ event_id: "e" }, 202);
    }
    return new Response(`event: done\ndata: ${JSON.stringify(s.reply)}\n\n`);
  }));
  return s;
}
const text = () => document.body.textContent ?? "";
const older = () => screen.queryByRole("region", { name: "Earlier messages" });
const button = (name: string) => screen.queryByRole("button", { name }) as HTMLButtonElement | null;
const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 20))));
const open = async (strict = false) => {
  render(strict ? <StrictMode><CoachPage /></StrictMode> : <CoachPage />);
  await settle();
};
const say = async (words: string) => {
  fireEvent.change(screen.getByRole("textbox", { name: "Message the coach" }), { target: { value: words } });
  fireEvent.click(button("Send")!);
  await settle();
};
const comeBack = async () => {
  act(() => void document.dispatchEvent(new Event("visibilitychange")));
  await settle();
};
const times = (words: string) => text().split(words).length - 1;
const many = (n: number) => Array.from({ length: n }, (_, i) => me(`m${i}`, `message ${i}.`));

describe("what is shown", () => {
  test("oldest first, by the profile's day, with what was saved, the question and the fixed cards", async () => {
    server([me("1", "New year run", { created_at: "2025-12-31T19:00:00Z" }), me("2", "slept 5 h", { created_at: "2026-12-23T18:00:00Z" }),
      coach("3", "**Go** lighter.", { created_at: "2026-12-23T18:31:00Z", receipts: [{ summary: "slept 5 h" }], question: "How bad is it?", support: { text: "Call this line." }, relief: { text: "Rest it." } }),
      me("4", "hi", { created_at: "2026-12-24T19:00:00Z" })]);
    await open(true);
    expect(within(older()!).getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      expect.stringMatching(/^Thursday,? 1 January$/), expect.stringMatching(/^Wednesday,? 23 December$/), expect.stringMatching(/^Yesterday, Thursday,? 24 December$/), expect.stringMatching(/^Today, Friday,? 25 December$/)]);
    expect(within(older()!).getAllByRole("group").map((g) => [g.getAttribute("aria-label"), g.textContent])).toEqual([
      ["You", "New year run"], ["You", "slept 5 h"], ["Coach", "Saved: slept 5 hGo lighter.Call this line.Rest it.How bad is it?"], ["You", "hi"]]);
    expect(button("Show earlier messages")).toBeNull();
  });
  test("an earlier year is named", async () => {
    server([me("1", "old", { created_at: "2025-12-01T05:00:00Z" })]);
    await open();
    expect(within(older()!).getByRole("heading").textContent).toMatch(/^Monday,? 1 December, 2025$/);
  });
  test("nothing said yet: nothing about it", async () => {
    server([]);
    await open();
    expect(older()).toBeNull();
    expect(text()).not.toMatch(/earlier|Loading/i);
  });
  test("a hidden message says only that, whoever wrote it", async () => {
    server([me("1", null), coach("2", null, { support: { text: "Call this line." } })]);
    await open();
    expect(within(older()!).getAllByRole("group").map((g) => g.textContent)).toEqual(["This message is hidden for now.", "This message is hidden for now.Call this line."]);
  });
  test("words only: no alert, no button and no code in an old message", async () => {
    server([coach("1", "Please stop. <img src=x onerror=alert(1)>")]);
    await open();
    expect(older()!.querySelector("img, button, [role=alert], [role=status]")).toBeNull();
    expect(text()).toContain("<img src=x");
  });
});

describe("the present", () => {
  const LIFT: Card = { confirm_id: "c", kind: "lift_hold", summary: "Lift the hold?" };
  test("a pause and its card stand after what was said before, and the page opens there", async () => {
    server([me("1", "my chest hurts")], { safety: HOLD, cards: [LIFT] });
    await open();
    const place = (words: string) => text().indexOf(words);
    expect(place("my chest hurts")).toBeLessThan(place("Training and cardio are paused"));
    expect(place("Training and cardio are paused")).toBeLessThan(place("Lift the hold?"));
    expect(scrolled).toHaveBeenCalledTimes(1);
    expect((scrolled.mock.calls[0][0] as Element).nextElementSibling!.textContent).toContain("Training and cardio are paused");
  });
  test("a message still waiting from before is in view, and never shown twice", async () => {
    keepMessage({ text: "my knee hurts", key: "k-9" });
    server([me("1", "hello"), me("9", "my knee hurts")]);
    await open();
    expect(times("my knee hurts")).toBe(1);
    expect(older()!.textContent).toContain("hello");
    expect(older()!.textContent).not.toContain("my knee hurts");
    expect((scrolled.mock.calls[0][0] as Element).nextElementSibling!.textContent).toMatch(/^my knee hurts.*Send it again/);
  });
  test("older messages that come after something was sent never move the page away from it", async () => {
    let go = () => {};
    const s = server([me("1", "hello")]);
    s.hold = new Promise((r) => { go = r; });
    await open();
    await say("slept well");
    let top = 100;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() => ({ top: (top += 300) }) as DOMRect);
    s.hold = null;
    go();
    await settle();
    vi.restoreAllMocks();
    expect(text()).toContain("hello");
    expect(scrolled.mock.calls.every(([e]) => (e as Element).textContent !== "")).toBe(true); // where the present begins is empty
    expect(moved).toHaveBeenLastCalledWith(0, 300);
  });
  test("a turn of this visit stays below and is never shown twice", async () => {
    const s = server([me("1", "hello")], { reply: { event_id: "ev" } });
    s.answered = (key, words) => void (s.list = [...s.list, me("2", words, { key }), coach("3", REPLY.message_markdown, { event_id: "ev" })]);
    await open();
    await say("slept well");
    expect([times("slept well"), times("Good to hear from you."), times("hello")]).toEqual([1, 1, 1]);
    expect(older()!.textContent).not.toContain("slept well");
  });
});

describe("going back", () => {
  test("20 first, then 20 more at a time, until the start; the present stays in place", async () => {
    const s = server(many(45));
    await open();
    expect(s.asked).toEqual(["limit=20"]);
    expect([text().includes("message 25."), text().includes("message 24.")]).toEqual([true, false]);
    let top = 100;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() => ({ top: (top += 300) }) as DOMRect);
    fireEvent.click(button("Show earlier messages")!);
    expect(button("Loading…")!.disabled).toBe(true);
    expect(document.activeElement).toBe(older());
    await settle();
    expect(moved).toHaveBeenLastCalledWith(0, 300);
    vi.restoreAllMocks();
    expect(s.asked.at(-1)).toBe("limit=20&before=m25");
    fireEvent.click(button("Show earlier messages")!);
    await settle();
    expect(within(older()!).getAllByRole("group").map((g) => g.textContent)).toEqual(many(45).map((m) => m.text));
    expect(button("Show earlier messages")).toBeNull();
    expect(scrolled).toHaveBeenCalledTimes(1); // only when the page opened
  });
  test("coming back to the tab reads all of them again, as far back as shown", async () => {
    const s = server(many(130));
    await open();
    for (let i = 0; i < 3; i++) {
      fireEvent.click(button("Show earlier messages")!);
      await settle();
    }
    s.asked = [];
    s.list = s.list.map((m) => ({ ...m, text: null, hidden: true }) as OldMessage); // supportive mode began elsewhere
    await comeBack();
    expect(s.asked).toEqual(["limit=50", "limit=50&before=m80"]);
    expect(text()).not.toMatch(/message \d/);
    expect(within(older()!).getAllByRole("group")).toHaveLength(80);
    expect(button("Show earlier messages")).toBeTruthy();
  });
});

describe("figures switched off meanwhile", () => {
  test("a reply that begins supportive mode takes the earlier words away at once", async () => {
    const s = server([coach("1", "Stay near 1,750 kcal.")], { reply: { message_markdown: "Stay near 1,800 kcal.", event_id: "ev" } });
    s.answered = (key, words) => void (s.list = [...s.list, me("2", words, { key }), coach("3", "Stay near 1,800 kcal.", { event_id: "ev" })]);
    await open();
    await say("how much should I eat");
    expect(text()).toContain("1,800");
    let go = () => {};
    s.reply = { ...REPLY, message_markdown: "Thank you for telling me.", support: { text: "Call this line." }, event_id: "ev2" };
    s.answered = (key, words) => {
      s.list = [coach("1", null), me("2", "how much should I eat"), coach("3", null, { event_id: "ev" }), me("4", words, { key }), coach("5", "Thank you for telling me.", { event_id: "ev2" })];
      s.hold = new Promise((r) => { go = r; });
    };
    await say("I threw up my lunch");
    expect(text()).not.toMatch(/kcal/); // before the server has sent the older ones again
    expect(text()).toContain("Thank you for telling me.");
    s.hold = null;
    go();
    await settle();
    expect(text()).not.toMatch(/kcal/);
    expect([times("how much should I eat"), times("This message is hidden for now."), times("I threw up my lunch"), times("Thank you for telling me.")]).toEqual([1, 2, 1, 1]);
  });
  test("a turn of this visit the server now hides goes too", async () => {
    const s = server([], { reply: { message_markdown: "Stay near 1,800 kcal.", event_id: "ev" } });
    s.answered = (key, words) => void (s.list = [me("2", words, { key }), coach("3", "Stay near 1,800 kcal.", { event_id: "ev" })]);
    await open();
    await say("I ate 2000 kcal");
    expect(text()).toContain("1,800");
    s.list = [{ ...s.list[0], text: null, hidden: true } as OldMessage, coach("3", null, { event_id: "ev" })];
    await comeBack();
    expect(text()).not.toMatch(/kcal/);
    expect(times("This message is hidden for now.")).toBe(2);
  });
  test("when they can't be checked again, none stays", async () => {
    const s = server([coach("1", "Stay near 1,750 kcal.")]);
    await open();
    s.fail = "down";
    await comeBack();
    expect(text()).not.toContain("1,750");
    expect(text()).toContain("We couldn't load your earlier messages.");
    s.fail = null;
    fireEvent.click(button("Try again")!);
    await settle();
    expect(text()).toContain("1,750");
  });
});

describe("no answer", () => {
  test.each(["down", "odd"] as const)("%s: said, the chat works, and it can be tried again", async (fail) => {
    const s = server([me("1", "hello")]);
    s.fail = fail;
    await open();
    expect(within(older()!).getByRole("alert").textContent).toContain("You can still write to the coach.");
    await say("slept well");
    expect(text()).toContain("Good to hear from you.");
    s.fail = null;
    fireEvent.click(button("Try again")!);
    await settle();
    expect(text()).toContain("hello");
    expect(screen.queryByRole("alert")).toBeNull();
  });
  test("an older page that doesn't come leaves the ones on screen", async () => {
    const s = server(many(30));
    await open();
    s.fail = "down";
    fireEvent.click(button("Show earlier messages")!);
    await settle();
    expect(text()).toContain("message 29.");
    s.fail = null;
    fireEvent.click(button("Try again")!);
    await settle();
    expect(s.asked.at(-1)).toBe("limit=20&before=m10");
    expect(text()).toContain("message 0.");
  });
  test("an ended sign-in goes to sign in", async () => {
    server([me("1", "hello")]).fail = 401;
    await open();
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
  });
  test("someone else signs in: nothing of the last one stays", async () => {
    const s = server([me("1", "my secret")]);
    await open();
    s.list = [me("2", "their own")];
    act(() => {
      clearSession(SESSION.token);
      saveSession({ ...SESSION, token: "tok-2" });
      window.dispatchEvent(new StorageEvent("storage", { key: null }));
    });
    await settle();
    expect(text()).not.toContain("my secret");
    expect(text()).toContain("their own");
  });
  test("before setup is done nothing of it is asked for", async () => {
    const s = server([me("1", "hello")]);
    const was = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => (url.endsWith("/dashboard") ? new Response(JSON.stringify({ ...board(), setup_done: false })) : was(url, init))));
    await open();
    expect([s.asked, older()]).toEqual([[], null]);
    fireEvent.click(button("Something wrong with your health? Tell the coach")!);
    await settle();
    expect(text()).toContain("hello");
  });
});
