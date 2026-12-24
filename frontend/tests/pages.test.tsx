import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { describe, expect, test, vi } from "vitest";
import TodayPage from "../app/page";
import SignInPage from "../app/signin/page";
import { readSession, saveSession } from "../lib/session";
import { api, board, fresh, router, server, SESSION, weight, workout } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
const text = () => document.body.textContent ?? "";
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("Sign in", () => {
  async function toCode(...answers: Parameters<typeof api>) {
    const spy = api([202, { sent: true }], ...answers);
    render(<SignInPage />);
    type("Email", " a@test.local ");
    press("Send me a code");
    await screen.findByLabelText("6-digit code");
    return spy;
  }

  test("email, then code, then Today; only the token and its end are kept", async () => {
    const spy = await toCode([200, { ...SESSION, token_type: "bearer", user_id: "u" }]);
    type("6-digit code", "123456");
    press("Sign in");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    expect(spy.mock.calls.map(([url, init]) => [url, init.body])).toEqual([
      ["http://127.0.0.1:8000/api/v1/auth/code", '{"email":"a@test.local"}'],
      ["http://127.0.0.1:8000/api/v1/auth/login", '{"email":"a@test.local","code":"123456"}'],
    ]);
    expect(JSON.parse(localStorage.getItem("ironpath.session")!)).toEqual(SESSION);
  });
  test.each([
    [401, "the code is wrong or has expired", /wrong or has expired/],
    [404, "no_account", /no account with this email/],
    [429, "too many wrong codes for this email; try again tomorrow", /try again tomorrow/],
    [422, [{ loc: ["body"] }], /6 digits/],
    [500, "x", /couldn't reach/],
  ])("a refused code (%i) says why and signs nobody in", async (status, detail, said) => {
    await toCode([status, { detail }]);
    type("6-digit code", "000000");
    press("Sign in");
    expect((await screen.findByRole("alert")).textContent).toMatch(said);
    expect(readSession()).toBeNull();
    expect(router.replace).not.toHaveBeenCalled();
  });
  test.each([
    [[503, { detail: "x" }], /couldn't send the code/],
    [[429, { detail: "too many codes requested; try again later" }], /Too many codes requested/],
    [[422, { detail: [] }], /doesn't look like an email/],
    ["down", /couldn't reach/],
  ] as [[number, unknown] | "down", RegExp][])("a code that wasn't sent (%#) stays on the email step", async (answer, said) => {
    api(answer);
    render(<SignInPage />);
    type("Email", "a@test.local");
    press("Send me a code");
    expect((await screen.findByRole("alert")).textContent).toMatch(said);
    expect(screen.getByLabelText("Email")).toHaveProperty("value", "a@test.local");
  });
  test("a new code, or another email", async () => {
    const spy = await toCode([202, { sent: true }]);
    press("Send a new code");
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByRole("button", { name: "Use another email" })).toHaveProperty("disabled", false));
    press("Use another email");
    expect(screen.getByLabelText("Email")).toBeTruthy();
  });
  test("already signed in goes to Today; an ended sign-in does not", () => {
    saveSession({ ...SESSION, expires_at: "2020-01-01T00:00:00Z" });
    const { unmount } = render(<SignInPage />);
    expect(router.replace).not.toHaveBeenCalled();
    expect(localStorage.length).toBe(0);
    unmount();
    saveSession(SESSION);
    render(<SignInPage />);
    expect(router.replace).toHaveBeenCalledWith("/");
  });
});

describe("Today", () => {
  test("sleep and weight can be logged when the Progress card is hidden", async () => {
    saveSession(SESSION);
    api([200, board({ progress: { weight: weight({ state: "withheld" }), waist: null } })]);
    render(<TodayPage />);
    expect(await screen.findByRole("link", { name: "Log sleep, energy or weight" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Progress" })).toBeNull();
  });

  const hold = { emergency_number: "112", holds: [{ ref: "h", value: { pattern: null, reason_code: "S1_CHEST_PAIN" } }] };
  const comeBack = () => act(async () => void document.dispatchEvent(new Event("visibilitychange")));

  test("signed out: goes to sign in and asks the server nothing", async () => {
    const spy = api();
    render(<TodayPage />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(spy).not.toHaveBeenCalled();
  });
  test("shows the user's own day, safety first, with the bearer token and no cookies", async () => {
    saveSession(SESSION);
    const spy = api([200, board({ safety: hold })], [200, board({ safety: hold })]);
    render(<StrictMode><TodayPage /></StrictMode>);
    await screen.findByText("Full body B");
    expect(text()).toMatch(/Wednesday,? 23 December/);
    expect([...document.querySelectorAll("section")].map((s) => s.getAttribute("aria-label"))).toEqual(["Safety", "Readiness", "Today's session", "Food today", "Progress"]);
    expect(screen.getByRole("link", { name: "Open food" }).getAttribute("href")).toBe("/food");
    expect(screen.getByRole("link", { name: "Today" }).getAttribute("aria-current")).toBe("page");
    expect(spy.mock.calls[0][1]).toMatchObject({ headers: { Authorization: "Bearer tok-1" }, credentials: "omit", cache: "no-store" });
  });
  test("an ended sign-in goes back to sign in and says so once", async () => {
    saveSession(SESSION);
    api([401, { detail: "session expired or signed out" }]);
    const { unmount } = render(<TodayPage />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
    unmount();
    const page = render(<SignInPage />);
    expect(text()).toContain("You've been signed out.");
    page.unmount();
    render(<SignInPage />);
    expect(text()).not.toContain("You've been signed out.");
  });
  test("a failed load offers a retry", async () => {
    saveSession(SESSION);
    api("down", [200, board()]);
    render(<TodayPage />);
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't reach");
    press("Try again");
    await screen.findByText("Full body B");
    expect(screen.queryByRole("alert")).toBeNull();
  });
  test("coming back reloads; if that fails, the old figures go", async () => {
    saveSession(SESSION);
    api([200, board()], "down");
    render(<TodayPage />);
    await screen.findByText("Full body B");
    await comeBack();
    await screen.findByRole("alert");
    expect(text()).not.toMatch(/Full body B|kcal/);
    expect(readSession()).toEqual(SESSION);
  });
  test.each([{}, { local_date: "2026-12-23", cards: { today: board().cards.today, food: board().cards.food } }, null])(
    "an answer without its safety card is never shown as safe (%#)", async (body) => {
      saveSession(SESSION);
      vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status: 200 })));
      render(<TodayPage />);
      expect((await screen.findByRole("alert")).textContent).toContain("can't read the answer");
      expect(text()).not.toContain("Full body B");
    });
  test("a slow old answer never replaces a newer one", async () => {
    saveSession(SESSION);
    const waiting: ((r: Response) => void)[] = [];
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((done) => waiting.push(done))));
    render(<TodayPage />);
    await comeBack();
    const old = board();
    old.cards.today.planned!.name = "Yesterday";
    await act(async () => waiting[1](new Response(JSON.stringify(board()))));
    await act(async () => waiting[0](new Response(JSON.stringify(old))));
    expect(text()).toContain("Full body B");
    expect(text()).not.toContain("Yesterday");
  });
  test("signing out ends it on the server and here", async () => {
    saveSession(SESSION);
    const spy = server({ "GET /dashboard": board(), "GET /workouts/today": workout(), "POST /auth/logout": [204] });
    render(<TodayPage />);
    await screen.findByText("Full body B");
    await waitFor(() => expect(localStorage.getItem("ironpath.workout")).toContain("Full body B"));
    press("Sign out");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(localStorage.getItem("ironpath.workout")).toBeNull();
    expect(spy.mock.calls.at(-1)).toMatchObject(["http://127.0.0.1:8000/api/v1/auth/logout", { method: "POST", headers: { Authorization: "Bearer tok-1" } }]);
    expect(readSession()).toBeNull();
    expect(text()).not.toContain("Full body B");
  });
  test("signing out offline still signs out here, and says the server wasn't told", async () => {
    saveSession(SESSION);
    api([200, board()], "down");
    const { unmount } = render(<TodayPage />);
    await screen.findByText("Full body B");
    press("Sign out");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
    unmount();
    render(<SignInPage />);
    expect(text()).toContain("couldn't reach the server");
  });
  test("signing out in another tab takes this one's day away", async () => {
    saveSession(SESSION);
    api([200, board()]);
    render(<TodayPage />);
    await screen.findByText("Full body B");
    localStorage.clear();
    await act(async () => void window.dispatchEvent(new StorageEvent("storage", { key: "ironpath.session" })));
    expect(router.replace).toHaveBeenCalledWith("/signin");
    expect(text()).not.toContain("Full body B");
  });
});
