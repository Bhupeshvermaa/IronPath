import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import SignInPage from "../app/signin/page";
import { readSession } from "../lib/session";
import { api, fresh, router, SESSION } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
afterEach(() => vi.restoreAllMocks());
type Answer = Parameters<typeof api>[number];
const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.queryByRole("button", { name }) as HTMLButtonElement | null;
const press = (name: string) => fireEvent.click(button(name)!);
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const value = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;
const agree = () => screen.getByRole("checkbox") as HTMLInputElement;
const SENT: Answer = [202, { sent: true }];
const NONE: Answer = [404, { detail: "no_account" }];
const MADE: Answer = [201, { ...SESSION, token_type: "bearer", user_id: "u" }];
const alert = async () => (await screen.findByRole("alert")).textContent!;
const zone = (timeZone: string) => vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockReturnValue({ timeZone } as Intl.ResolvedDateTimeFormatOptions);

/** To the form, filled in, the way a new person gets there. */
async function toForm(...answers: Answer[]) {
  const spy = api(SENT, NONE, ...answers);
  render(<SignInPage />);
  type("Email", " new@test.local ");
  press("Send me a code");
  await screen.findByLabelText("6-digit code");
  type("6-digit code", "123456");
  press("Sign in");
  await screen.findByRole("heading", { name: "No account yet" });
  press("Create an account");
  type("Invite code", " abcd-efgh-jkmn ");
  type("Birth date", "1990-05-17");
  fireEvent.click(agree());
  const bodies = () => spy.mock.calls.map(([url, init]) => [url.split("/auth/")[1], JSON.parse(init.body as string)]);
  return { spy, bodies };
}
const BODY = { email: "new@test.local", code: "123456", invite_code: "abcd-efgh-jkmn", birth_date: "1990-05-17", timezone: "Asia/Kolkata", health_data_consent: true };

test("a new person: the same code goes on to the account, then Today; only the sign-in is kept", async () => {
  const { bodies } = await toForm(MADE);
  expect(text()).toContain("Your account will use new@test.local.");
  press("Create account");
  await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
  expect(bodies()[2]).toEqual(["signup", BODY]);
  expect(JSON.parse(localStorage.getItem("ironpath.session")!)).toEqual(SESSION);
  expect(localStorage.length).toBe(1);
  expect(sessionStorage.length).toBe(0);
});
test("the sign-in page says that an invite is needed", () => {
  api();
  render(<SignInPage />);
  expect(text()).toContain("New here? You need an invite code.");
});
test("a mistyped email never makes an account: it is shown, and another can be given", async () => {
  const spy = api(SENT, NONE);
  render(<SignInPage />);
  type("Email", "tpyo@test.local");
  press("Send me a code");
  await screen.findByLabelText("6-digit code");
  type("6-digit code", "123456");
  press("Sign in");
  await screen.findByRole("heading", { name: "No account yet" });
  expect(text()).toContain("There's no account for tpyo@test.local.");
  expect(screen.queryByLabelText("Invite code")).toBeNull();
  press("Use another email");
  expect(screen.getByLabelText("Email")).toBeTruthy();
  expect(spy).toHaveBeenCalledTimes(2);
});
test("another email: nothing of the last person's form is left", async () => {
  const { spy } = await toForm(SENT, NONE);
  press("Use another email");
  type("Email", "other@test.local");
  press("Send me a code");
  await screen.findByLabelText("6-digit code");
  expect(value("6-digit code")).toBe("");
  type("6-digit code", "222222");
  press("Sign in");
  await screen.findByRole("heading", { name: "No account yet" });
  press("Create an account");
  expect([value("Invite code"), value("Birth date"), agree().checked]).toEqual(["", "", false]);
  expect(spy).toHaveBeenCalledTimes(4);
});

describe("consent", () => {
  test("never ticked for the user, and nothing is sent without it", async () => {
    const { spy } = await toForm();
    fireEvent.click(agree());
    expect(agree().checked).toBe(false);
    fireEvent.submit(screen.getByRole("form"));
    await act(async () => {});
    expect(spy).toHaveBeenCalledTimes(2);
  });
  test("says what is stored and why", async () => {
    await toForm();
    expect(screen.getByRole("checkbox", { name: /stores and uses the health information I give it, such as my weight, sleep, pain and food, to coach me/ })).toBeTruthy();
  });
});

describe("the timezone", () => {
  test.each(["Asia/Kolkata", "Asia/Calcutta", ""])("a device on %s: India time, with nothing to choose", async (tz) => {
    zone(tz);
    const { bodies } = await toForm(MADE);
    expect(text()).toContain("Your days follow India time.");
    expect(screen.queryByRole("radio")).toBeNull();
    press("Create account");
    await waitFor(() => expect(bodies()[2]?.[1].timezone).toBe("Asia/Kolkata"));
  });
  test("a device elsewhere: India time unless the user says so", async () => {
    zone("America/New_York");
    const { bodies } = await toForm(MADE);
    const [india, here] = screen.getAllByRole("radio") as HTMLInputElement[];
    expect([india.checked, here.checked]).toEqual([true, false]);
    fireEvent.click(screen.getByLabelText("This device's time (America/New York)"));
    press("Create account");
    await waitFor(() => expect(bodies()[2]?.[1].timezone).toBe("America/New_York"));
  });
  test("and back to India time", async () => {
    zone("Europe/London");
    const { bodies } = await toForm(MADE);
    fireEvent.click(screen.getAllByRole("radio")[1]);
    fireEvent.click(screen.getByLabelText("India time"));
    press("Create account");
    await waitFor(() => expect(bodies()[2]?.[1].timezone).toBe("Asia/Kolkata"));
  });
});

describe("a refusal", () => {
  // The details are the server's own (backend/app/api/auth_routes.py).
  test.each([
    [403, "the invite code is unknown, used or expired", /invite code is unknown, already used or expired/],
    [403, "Iron Path is for adults (18+) only", /you must be 18 or older/],
    [409, "the account with this email is being deleted, so the email cannot be used for a new account until that is finished", /being deleted/],
    [422, "the birth date is in the future or more than 100 years ago; check it", /birth date is in the future/],
    [422, [{ loc: ["body", "invite_code"] }], /check the invite code, the birth date and the 6-digit code/],
    [429, "too many wrong codes for this email; try again tomorrow", /try again tomorrow/],
  ])("%i %s: said, the form stays, and the same code goes again", async (status, detail, said) => {
    const { bodies } = await toForm([status, { detail }], MADE);
    press("Create account");
    expect(await alert()).toMatch(said);
    expect(readSession()).toBeNull();
    expect(screen.queryByLabelText("6-digit code")).toBeNull();
    expect([value("Invite code"), value("Birth date"), agree().checked]).toEqual([" abcd-efgh-jkmn ", "1990-05-17", true]);
    type("Birth date", "1991-01-01");
    press("Create account");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    expect(bodies()[3][1]).toEqual({ ...BODY, birth_date: "1991-01-01" });
  });
  test("the code has run out: a new one is asked for in the form, and the rest is kept", async () => {
    const { bodies } = await toForm([401, { detail: "the code is wrong or has expired" }], SENT, MADE);
    press("Create account");
    expect(await alert()).toMatch(/wrong or has expired/);
    expect(value("6-digit code")).toBe("");
    press("Send a new code");
    await screen.findByText("We've sent a 6-digit code to new@test.local.");
    expect(value("Invite code")).toBe(" abcd-efgh-jkmn ");
    type("6-digit code", " 654321 ");
    press("Create account");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    expect(bodies().slice(3)).toEqual([["code", { email: "new@test.local" }], ["signup", { ...BODY, code: "654321" }]]);
  });
  test("the account is there already: on to signing in", async () => {
    await toForm([409, { detail: "an account with this email exists; log in instead" }], SENT, [200, SESSION]);
    press("Create account");
    expect(await alert()).toMatch(/already an account with this email/);
    expect(button("Create account")).toBeNull();
    press("Get a new code and sign in");
    await screen.findByLabelText("6-digit code");
    type("6-digit code", "654321");
    press("Sign in");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
  });
});

describe("a lost answer", () => {
  test.each([["no signal", "down"], ["a server error", [500, {}]], ["an answer without a sign-in", [201, {}]]] as [string, Answer][])("%s: neither made nor failed, and never sent again as it was", async (_n, answer) => {
    await toForm(answer);
    press("Create account");
    expect(await alert()).toMatch(/can't tell whether your account was created/);
    expect(button("Create account")).toBeNull();
    expect(readSession()).toBeNull();
    expect(router.replace).not.toHaveBeenCalled();
  });
  test("it had not been made: the form comes back as it was, with the new code", async () => {
    const { bodies } = await toForm("down", "down", SENT, NONE, MADE);
    press("Create account");
    await screen.findByRole("alert");
    press("Get a new code and sign in");
    await screen.findByText(/couldn't reach Iron Path/);
    press("Get a new code and sign in");
    await screen.findByLabelText("6-digit code");
    type("6-digit code", "654321");
    press("Sign in");
    await screen.findByRole("heading", { name: "No account yet" });
    press("Create an account");
    press("Create account");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    expect(bodies().at(-1)).toEqual(["signup", { ...BODY, code: "654321" }]);
  });
});

test("after an old code and a lost answer, the code typed to sign in is not asked for again", async () => {
  const { bodies } = await toForm([401, { detail: "x" }], "down", SENT, NONE, MADE);
  press("Create account");
  await screen.findByLabelText("6-digit code");
  type("6-digit code", "222222");
  press("Create account");
  await screen.findByText(/can't tell whether/);
  press("Get a new code and sign in");
  await screen.findByRole("button", { name: "Sign in" });
  type("6-digit code", "333333");
  press("Sign in");
  await screen.findByRole("heading", { name: "No account yet" });
  press("Create an account");
  expect(screen.queryByLabelText("6-digit code")).toBeNull();
  press("Create account");
  await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
  expect(bodies().at(-1)).toEqual(["signup", { ...BODY, code: "333333" }]);
});
test("a double tap makes one account", async () => {
  const { spy } = await toForm(MADE);
  const go = button("Create account")!;
  act(() => { // both before the page is drawn again
    go.click();
    go.click();
  });
  await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
  expect(spy).toHaveBeenCalledTimes(3);
});
test("a browser that stores nothing: the account is made, and the page says so", async () => {
  await toForm(MADE);
  const put = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  press("Create account");
  expect(await alert()).toMatch(/Your account was created.*blocking storage/);
  put.mockRestore();
  expect(screen.getByLabelText("Email")).toBeTruthy();
  expect(router.replace).not.toHaveBeenCalled();
});
