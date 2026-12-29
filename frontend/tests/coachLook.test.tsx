// The Coach screen as drawn (docs/ui-spec-canvas-2026-12-23.md and the canvas's Coach board). What it does is in chat.test.tsx.
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import CoachPage from "../app/coach/page";
import { ConfirmCard } from "../components/ConfirmCard";
import { saveSession } from "../lib/session";
import type { Card, Reply } from "../lib/types";
import { board, fresh, SESSION, today } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(window.location.search) };
});
fresh();
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-25T04:00:00Z") });
  saveSession(SESSION);
  Element.prototype.scrollIntoView = scrolled;
});
afterEach(() => {
  vi.useRealTimers();
  scrolled.mockClear();
  Reflect.deleteProperty(Element.prototype, "scrollIntoView");
});
const scrolled = vi.fn(() => Promise.resolve()); // as the newest Chrome answers: an effect that hands this back to React breaks the page

const HOLD = { emergency_number: "112", holds: [{ ref: "h", value: { pattern: null, reason_code: "S1_CHEST_PAIN" } }] };
const LIFT: Card = { confirm_id: "c1", kind: "lift_hold", summary: "Lift the safety hold?\nConfirm only if a doctor has checked this." };
const reply = (over: Partial<Reply> = {}): Reply => ({ message_markdown: "Good to hear from you.", safety_level: "none", receipts: [], confirmations: [], question: null, ...over });

/** answer: a reply, "down" (no signal), "wait" (it never comes) or a status. */
function server(over: { answer?: Reply | "down" | "wait" | number; held?: boolean; blocked?: string; cards?: Card[]; confirm?: number; load?: "down" } = {}) {
  const s = { answer: reply() as Reply | "down" | "wait" | number, cards: [] as Card[], confirm: 200, ...over };
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const path = url.split("/api/v1")[1];
    if (s.load === "down") throw new TypeError("Failed to fetch");
    if (path === "/dashboard") {
      const blocked = s.held ? "on_hold" : (s.blocked ?? null);
      return json(board({ safety: s.held ? HOLD : null, today: blocked ? today({ state: blocked, blocked, planned: null }) : today() }));
    }
    if (path.startsWith("/coach/history")) return json({ timezone: "Asia/Kolkata", messages: [], next_before: null });
    if (path === "/confirmations") return json({ confirmations: s.cards });
    if (path.startsWith("/confirmations/")) {
      if (s.confirm === 200) [s.cards, s.held] = [[], false];
      return json({}, s.confirm);
    }
    if (init.method === "POST") {
      if (s.answer === "down") throw new TypeError("Failed to fetch");
      return typeof s.answer === "number" ? json({}, s.answer) : json({ event_id: "e" }, 202);
    }
    return new Response(new ReadableStream({ start(c) {
      c.enqueue(new TextEncoder().encode("event: received\ndata: {}\n\n"));
      if (s.answer === "wait") return;
      c.enqueue(new TextEncoder().encode(`event: done\ndata: ${JSON.stringify(s.answer)}\n\n`));
      c.close();
    } }));
  }));
  return s;
}
const tick = () => act(async () => void (await vi.advanceTimersByTimeAsync(10)));
const open = async () => {
  render(<CoachPage />);
  await tick();
};
const say = async (words: string) => {
  fireEvent.change(box(), { target: { value: words } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await tick();
};
const box = () => screen.getByRole("textbox", { name: "Message the coach" }) as HTMLTextAreaElement;
const press = async (name: string) => {
  fireEvent.click(screen.getByRole("button", { name }));
  await tick();
};
const marked = (words: string) => screen.getByText(words).closest("p")!.querySelector("svg") !== null;
const form = () => screen.getByRole("form", { name: "Message the coach" });
const css = (file: string, selector: string) => {
  const found = readFileSync(file, "utf8").split("\n").find((l) => l.startsWith(`${selector} {`));
  if (!found) throw new Error(`no ${selector} in ${file}`);
  return found;
};
const PAGE = "app/coach/page.module.css";

describe("the page", () => {
  test("a small title over the tab bar, and no Sign out: that is on Today", async () => {
    server();
    await open();
    expect(screen.getByRole("banner").className).toMatch(/small/);
    expect(css("components/Shell.module.css", ".head.small h1")).toContain("font-size: 1.375rem");
    expect(screen.getByRole("navigation", { name: "Main" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });
  test("nothing drawn on the canvas that isn't built", async () => {
    server({ answer: reply({ receipts: [{ summary: "slept 5 hours" }] }) });
    await open();
    await say("slept 5 hours");
    expect(document.body.textContent).not.toMatch(/Edit|Undo|Why this answer|Already applied|Start workout|Log a meal|Log weight|No gym/);
    expect(within(form()).getAllByRole("button")).toHaveLength(1);
  });
  test("the box to write in: last on the page, in view, one line that grows, three rows where it can't", async () => {
    server({ held: true, cards: [LIFT] });
    await open();
    expect(form().nextElementSibling).toBeNull();
    expect(css(PAGE, ".foot")).toMatch(/position: sticky; bottom: var\(--tab-bar\);.*background: var\(--page\)/);
    expect(css(PAGE, ".write textarea")).toMatch(/field-sizing: content; min-height: 52px; max-height: 145px;.*border: 2px solid var\(--ink\)/);
    expect([box().rows, box().placeholder]).toEqual([3, "English or Hinglish"]);
  });
  test("what is brought into view stops above the box, also at its tallest", () => {
    const px = (rule: string, name: string) => Number(new RegExp(`${name}: (\\d+)px`).exec(rule)![1]);
    const tallest = px(css(PAGE, ".write textarea"), "max-height") + 10 + 14 + 10 + 2 * 22; // with a mistake of two lines
    expect(px(css(PAGE, ".all > :not(.foot), .all > :not(.foot) *"), "scroll-margin-bottom")).toBeGreaterThanOrEqual(tallest - 5);
  });
  test("a message on its way, and one given up, is brought into view; opening the page moves nothing", async () => {
    localStorage.setItem("ironpath.chat", JSON.stringify({ text: "old", key: "k" }));
    const s = server({ held: true });
    await open();
    expect(screen.getByRole("button", { name: "Send again" })).toBeTruthy();
    expect(scrolled).not.toHaveBeenCalled();
    s.answer = "down";
    await press("Send again");
    expect(scrolled).toHaveBeenCalledTimes(2);
    expect(scrolled).toHaveBeenLastCalledWith({ block: "nearest" });
    expect((scrolled.mock.instances[1] as unknown as HTMLElement).textContent).toContain("Send again");
  });
});

describe("the conversation", () => {
  test("saved facts, one row each, stand above an ordinary reply, which has no box", async () => {
    server({ answer: reply({ receipts: [{ summary: "slept 5 hours" }, { summary: "weighed 60 kg" }] }) });
    await open();
    await say("hi");
    const said = screen.getByRole("status", { name: "Coach" });
    expect(within(said).getAllByRole("listitem").map((l) => l.textContent)).toEqual(["Saved: slept 5 hours", "Saved: weighed 60 kg"]);
    expect(said.firstElementChild!.tagName).toBe("UL");
    expect(said.className).not.toMatch(/card|safety/);
    expect(css(PAGE, ".saved li::before")).toContain("width: 10px; height: 10px; border-radius: 50%; background: var(--link)");
    expect(css(PAGE, ".saved li")).toContain("border-bottom: 1px solid var(--control)");
  });
  test("a safety reply is on Sindoor, its words first, and stays so after the hold is lifted", async () => {
    const s = server({ answer: reply({ safety_level: "red", message_markdown: "Stop now.", receipts: [{ summary: "chest pain" }] }) });
    await open();
    [s.held, s.cards] = [true, [LIFT]];
    await say("chest pain");
    const red = () => screen.getByText("Stop now.").parentElement!;
    expect(red().className).toMatch(/safety/);
    expect(red().firstElementChild!.textContent).toBe("Stop now.");
    expect(screen.getByRole("link", { name: "Call 112" })).toBeTruthy();
    await press("Confirm");
    expect(screen.queryByRole("link", { name: "Call 112" })).toBeNull();
    expect(red().className).toMatch(/safety/);
  });
  test("on its way: the server's step in words", async () => {
    server({ answer: "wait" });
    await open();
    await say("hi");
    const step = screen.getByText("Reading your message…");
    expect([step.getAttribute("role"), /step/.test(step.className)]).toEqual(["status", true]);
  });
  test("a doctor's check: Coach's own line, only where a doctor ends the pause", async () => {
    server({ blocked: "clearance_pending" });
    await open();
    expect(screen.getByText(/^If a doctor has checked you/).className).toMatch(/box/);
  });
});

describe("mistakes have a mark, and are never red", () => {
  const LOST = /^We couldn't get the reply/;
  test("not sent yet is a plain note; no answer is a mistake", async () => {
    localStorage.setItem("ironpath.chat", JSON.stringify({ text: "old", key: "k" }));
    server({ answer: "down" });
    await open();
    const group = () => screen.getByRole("group", { name: "No reply yet" });
    expect(group().querySelector("svg")).toBeNull();
    await press("Send again");
    expect(within(group()).getByRole("alert").textContent).toMatch(LOST);
    expect(within(group()).getByRole("alert").querySelector("svg")!.getAttribute("aria-hidden")).toBe("true");
    expect(document.querySelector("[class*=safety]")).toBeNull();
  });
  test("refused before it was stored: said beside the box to write in", async () => {
    server({ answer: 422 });
    await open();
    await say("hi");
    expect(form().contains(screen.getByRole("alert"))).toBe(true);
    expect(marked("This message couldn't be sent. Please change it and try again.")).toBe(true);
  });
  test.each([[410, "This card was already used or has expired."], [409, "This card no longer applies. Nothing was changed."],
    [500, "We couldn't tell whether that was saved. If the card is still here once you have a signal, confirm it again."]])("a card, %i", async (confirm, words) => {
    server({ held: true, cards: [LIFT], confirm });
    await open();
    await press("Confirm");
    expect(marked(words)).toBe(true);
  });
  test("Saved, and Nothing was changed, have none", async () => {
    server({ cards: [LIFT, { ...LIFT, confirm_id: "c2" }] });
    await open();
    fireEvent.click(screen.getAllByRole("button", { name: "Not now" })[0]);
    expect(marked("Nothing was changed.")).toBe(false);
    await press("Confirm");
    expect(marked("Saved.")).toBe(false);
  });
  test("a page that can't load", async () => {
    server({ load: "down" });
    await open();
    expect(screen.getByRole("alert").querySelector("svg")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

describe("the card", () => {
  test("tagged Coach, in the coach's border, Confirm first", () => {
    render(<ConfirmCard card={LIFT} busy={false} yes={() => {}} no={() => {}} />);
    const card = screen.getByRole("region", { name: "The coach is asking" });
    expect(card.className).toMatch(/offer/);
    expect(card.firstElementChild!.textContent).toBe("Coach");
    expect(within(card).getAllByRole("button").map((b) => [b.textContent, b.className.includes("quiet")])).toEqual([["Confirm", false], ["Not now", true]]);
    expect(css("components/ConfirmCard.module.css", ".offer")).toContain("border: 2px solid var(--coach-card); border-radius: 16px; background: var(--surface)");
  });
});
