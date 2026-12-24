import { render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import TodayPage from "../app/page";
import { CoachNoteCard } from "../components/CoachNoteCard";
import { saveSession } from "../lib/session";
import type { Coach } from "../lib/types";
import { api, board, coach, fresh, router, SESSION } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
const text = () => document.body.textContent ?? "";
const show = (c?: Coach) => render(<CoachNoteCard coach={c} />);
const NEXT = [{ name: "Goblet squat", line: "Goblet squat: 17.5 kg, 3 sets of 8 to 12 reps" }, { name: "Plank", line: "Plank: 2 sets of 20 seconds" }];

test("no note: no card", () => {
  show({ state: "empty", note: null });
  expect(text()).toBe("");
});

test.each([
  ["referral", ["Your knee pain is getting worse.", "See a physiotherapist or doctor about it."]],
  ["swap", ["Swap any exercise that hurts your left knee.", "Swap any exercise that hurts your lower back."]],
  ["easy_cardio", ["Keep cardio easy today, 30 minutes at most."]],
])("a %s in the server's words and nothing else", (type, lines) => {
  show(coach({ type, lines, next: NEXT })); // targets belong to a session: with another note they stay out
  expect(text()).toBe(`Coach note${lines.join("")}`);
});

test("the last session, with its next targets closed until asked for", () => {
  show(coach({ next: NEXT }));
  expect(screen.getByText("You finished 12 sets on Tuesday, 22 December.")).toBeTruthy();
  const row = screen.getByText("Next time (2 exercises)");
  const details = row.closest("details")!;
  expect(details.open).toBe(false);
  row.click();
  expect(details.open).toBe(true);
  expect([...details.querySelectorAll("li")].map((l) => l.textContent)).toEqual(NEXT.map((n) => n.line));
});

test("one exercise is said as one", () => {
  show(coach({ next: NEXT.slice(0, 1) }));
  expect(text()).toContain("Next time (1 exercise)");
});

test("no targets: no row to open", () => {
  show(coach({ lines: ["You finished 3 sets today.", "There are no targets for next time right now."] }));
  expect(document.querySelector("details")).toBeNull();
  expect(text()).toContain("There are no targets for next time right now.");
});

test.each([
  undefined, { state: "ready", note: null }, { state: "empty", note: coach().note }, { state: "paused", note: coach().note },
  coach({ type: "plan_change" }), coach({ type: "toString" }), coach({ lines: [] }),
  coach({ next: [{ name: "Goblet squat" } as never] }), // the older server, with no finished line
])("a note it can't read is never shown", (c) => {
  show(c);
  expect(text()).toContain("Update needed");
  expect(text()).not.toMatch(/12 sets|Goblet/);
});

test("on Today it stands between the session and the food", async () => {
  saveSession(SESSION);
  api([200, board({ coach_note: coach() })]);
  render(<TodayPage />);
  await screen.findByText("Full body B");
  const cards = screen.getAllByRole("region").map((s) => s.getAttribute("aria-label"));
  const at = cards.indexOf("Coach note");
  expect([cards[at - 1], cards[at + 1]]).toEqual(["Today's session", "Food today"]);
});
