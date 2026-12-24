// The service worker and its off switch, run in a small stand-in for the browser's own caches and network.
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

const HOME = "http://localhost:3000";
const PAGES = ["/", "/workout", "/workout/cardio", "/signin"];
const file = (name: string) => `/_next/static/chunks/${name}`;
/** A page as Next.js builds it: its code named in tags, and again inside a script. */
const html = (path: string, v: string) => `<html><title>Iron Path</title><link href="${file(`all-${v}.css`)}"/><script src="${file(`p${PAGES.indexOf(path)}-${v}.js`)}"></script>`
  + `<script>push("[\\"${file(`late-${v}.js`)}\\"]")</script></html>`;
const reply = (body: string, type = "text/html; charset=utf-8", status = 200) => new Response(body, { status, headers: { "Content-Type": type, Vary: "rsc, Accept-Encoding" } });

class FakeCache {
  items = new Map<string, Response>();
  full = false;
  match = async (path: string) => this.items.get(path)?.clone();
  put = async (path: string, res: Response) => {
    if (store.full) throw new Error("QuotaExceededError");
    this.items.set(path, res);
  };
}
const store = {
  all: new Map<string, FakeCache>(), full: false,
  open: async (n: string) => store.all.get(n) ?? store.all.set(n, new FakeCache()).get(n)!,
  keys: async () => [...store.all.keys()],
  delete: async (n: string) => store.all.delete(n),
};

let version = "v1";
let answer: ((path: string) => Response | Promise<Response> | undefined) | null;
let asked: string[] = [];
const net = vi.fn(async (what: string | { url: string }, _init?: RequestInit) => {
  const path = typeof what === "string" ? what : what.url.replace(HOME, "");
  asked.push(path);
  const own = await answer?.(path);
  if (own) return own;
  if (PAGES.includes(path)) return reply(html(path, version));
  return path.startsWith("/_next/static/") && path.includes(version) ? reply(`code of ${path}`, "application/javascript") : reply("none", "text/html", 404);
});
const down = () => { throw new TypeError("Failed to fetch"); };
const never = () => new Promise<Response>(() => {});

/** Runs the file as the browser would. A new one is what the browser does after stopping it: nothing in memory is left. */
function worker(name = "sw.js") {
  const on: Record<string, (e: any) => void> = {};
  const self = { addEventListener: (k: string, f: (e: any) => void) => (on[k] = f), skipWaiting: vi.fn(), location: { origin: HOME }, clients: { claim: vi.fn(async () => {}) }, registration: { unregister: vi.fn(async () => true) } };
  new Function("self", "caches", "fetch", readFileSync(`public/${name}`, "utf8"))(self, store, net);
  const event = async (kind: string) => {
    const waits: Promise<unknown>[] = [];
    on[kind]?.({ waitUntil: (p: Promise<unknown>) => waits.push(p) });
    await Promise.all(waits);
  };
  /** answered: false when the browser is left to ask by itself. */
  function get(path: string, over: { mode?: string; method?: string; rsc?: boolean } = {}) {
    let res: Promise<Response> | null = null;
    const waits: Promise<unknown>[] = [];
    const url = path.startsWith("http") ? path : HOME + path;
    on.fetch({ request: { url, method: over.method ?? "GET", mode: over.mode ?? "navigate", headers: new Headers(over.rsc ? { RSC: "1" } : {}) }, respondWith: (p: Promise<Response>) => (res = p), waitUntil: (p: Promise<unknown>) => waits.push(p) });
    return { answered: res !== null, res: res as unknown as Promise<Response>, rest: () => Promise.all(waits) };
  }
  const install = async () => { await event("install"); await event("activate"); };
  return { self, event, get, install };
}
const code = (path: string) => ({ path, mode: "no-cors" });
const text = async (r: Promise<Response>) => (await r).text();
const sets = () => [...store.all.keys()];

beforeEach(() => {
  store.all.clear();
  store.full = false;
  version = "v1";
  answer = null;
  asked = [];
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

describe("keeping the pages", () => {
  test("on install: four pages and all the code they name, and it takes over at once", async () => {
    const w = worker();
    await w.install();
    expect(w.self.skipWaiting).toHaveBeenCalled();
    expect(w.self.clients.claim).toHaveBeenCalled();
    expect(sets()).toEqual(["ironpath-pages-1"]);
    expect([...store.all.get("ironpath-pages-1")!.items.keys()].sort()).toEqual([...PAGES, "/ironpath-pages-done", file("all-v1.css"), file("late-v1.js"), ...[0, 1, 2, 3].map((i) => file(`p${i}-v1.js`))].sort());
  });
  test("without signal every page and its code open, also after the browser stopped the worker", async () => {
    await worker().install();
    answer = down;
    const w = worker();
    for (const p of PAGES) expect(await text(w.get(p).res)).toBe(html(p, "v1"));
    expect(await text(w.get(file("late-v1.js"), code("")).res)).toContain("code of");
    expect(await text(w.get("/workout?from=home").res)).toBe(html("/workout", "v1"));
  });
  test.each([["the API", "http://127.0.0.1:8000/api/v1/workouts/today", {}], ["the API at this address's path", "http://127.0.0.1:8000/workout", {}], ["a change", "/workout", { method: "POST" }], ["Food", "/food", {}], ["Sleep", "/log", {}],
    ["a page below one kept", "/workout/other", {}], ["another file", "/favicon.ico", { mode: "no-cors" }]])("%s is never touched", async (_name, path, over) => {
    const w = worker();
    await w.install();
    asked = [];
    expect(w.get(path, over).answered).toBe(false);
    expect(asked).toEqual([]);
  });
  test("only the pages and their code are ever asked for or kept", async () => {
    await worker().install();
    expect(asked.every((p) => PAGES.includes(p) || p.startsWith("/_next/static/"))).toBe(true);
    expect(net.mock.calls.every(([, init]) => init?.credentials === "omit")).toBe(true);
  });
  const LOGIN = "<html><title>Free Wi-Fi</title><form></form></html>";
  test.each([
    ["a Wi-Fi login page", (p: string) => (p === "/workout" ? reply(LOGIN) : undefined)],
    ["one with code of its own", (p: string) => (p === "/workout" ? reply(LOGIN + file("x-v1.js")) : undefined)],
    ["our title with no code", (p: string) => (p === "/workout" ? reply("<title>Iron Path</title>") : undefined)],
    ["an error page", (p: string) => (p === "/signin" ? reply(html(p, "v1"), "text/html", 500) : undefined)],
    ["a code file missing", (p: string) => (p === file("late-v1.js") ? reply("", "text/plain", 404) : undefined)],
    ["a login page in place of code", (p: string) => (p === file("late-v1.js") ? reply(LOGIN) : undefined)],
    ["the signal gone half way", (p: string) => (p === file("late-v1.js") ? down() : undefined)],
    ["a redirect", (p: string) => (p === "/" ? Object.defineProperty(reply(html(p, "v1")), "redirected", { value: true }) : undefined)],
    ["a redirect in place of code", (p: string) => (p === file("late-v1.js") ? Object.defineProperty(reply("x", "application/javascript"), "redirected", { value: true }) : undefined)],
  ])("%s: nothing is kept, and the next page load tries again", async (_name, bad) => {
    answer = bad;
    const w = worker();
    await w.install();
    expect(sets()).toEqual([]);
    answer = null;
    const got = w.get("/workout");
    expect(await text(got.res)).toBe(html("/workout", "v1"));
    await got.rest();
    expect(sets()).toEqual(["ironpath-pages-1"]);
  });
  test("a full device: the page still opens, and nothing half is left", async () => {
    store.full = true;
    const w = worker();
    await w.install();
    expect(sets()).toEqual([]);
    expect(await text(w.get("/workout").res)).toBe(html("/workout", "v1"));
  });
  test("a download the browser stopped half way is never used, and goes with the next one", async () => {
    const half = await store.open("ironpath-pages-7");
    await half.put("/workout", reply("half"));
    answer = down;
    await expect(worker().get("/workout").res).rejects.toThrow();
    answer = null;
    const got = worker().get("/workout");
    await got.rest();
    expect(sets()).toEqual(["ironpath-pages-8"]);
  });
  test("other caches at this address are left alone", async () => {
    await store.open("something-else");
    version = "v1";
    await worker().install();
    expect(sets()).toContain("something-else");
  });
});

describe("the network first", () => {
  test("its answer is shown, not the kept page", async () => {
    const w = worker();
    await w.install();
    version = "v2";
    expect(await text(w.get("/workout").res)).toBe(html("/workout", "v2"));
  });
  test("no answer within 3 seconds: the kept page; the next one at once, for 10 seconds", async () => {
    const w = worker();
    await w.install();
    answer = never;
    let got = "";
    void text(w.get("/workout").res).then((t) => (got = t));
    await vi.advanceTimersByTimeAsync(2900);
    expect(got).toBe("");
    await vi.advanceTimersByTimeAsync(200);
    expect(got).toBe(html("/workout", "v1"));
    expect(await text(w.get("/workout/cardio").res)).toBe(html("/workout/cardio", "v1"));
    await vi.advanceTimersByTimeAsync(10_001);
    got = "";
    void text(w.get("/workout").res).then((t) => (got = t));
    await vi.advanceTimersByTimeAsync(1000);
    expect(got).toBe("");
  });
  test("an answer in time is no reason to give up later", async () => {
    const w = worker();
    await w.install();
    await w.get("/workout").res;
    await vi.advanceTimersByTimeAsync(5000);
    version = "v2";
    expect(await text(w.get("/workout").res)).toBe(html("/workout", "v2"));
  });
  test("the server is broken: the kept page; without one, its answer", async () => {
    answer = () => reply("broken", "text/html", 503);
    expect(await text(worker().get("/workout").res)).toBe("broken");
    answer = null;
    const w = worker();
    await w.install();
    answer = () => reply("broken", "text/html", 503);
    expect(await text(w.get("/workout").res)).toBe(html("/workout", "v1"));
  });
  test.each([302, 404])("another answer (%i) is the network's to give", async (status) => {
    const w = worker();
    await w.install();
    answer = () => reply("moved", "text/html", status);
    expect((await w.get("/workout").res).status).toBe(status);
  });
  test("a Wi-Fi login page is shown, so the user can log in, and replaces nothing", async () => {
    const w = worker();
    await w.install();
    answer = () => reply("<title>Free Wi-Fi</title>");
    asked = [];
    const got = w.get("/workout");
    expect(await text(got.res)).toContain("Wi-Fi");
    await got.rest();
    expect(asked).toEqual(["/workout"]); // nor is anything downloaded for it
    answer = down;
    expect(await text(w.get("/workout").res)).toBe(html("/workout", "v1"));
  });
  test("a tapped link: Next.js's own request, given up after 3 seconds, and then the kept page comes at once", async () => {
    const w = worker();
    await w.install();
    answer = () => reply("data", "text/x-component");
    expect(await text(w.get("/workout/cardio?_rsc=1", { mode: "cors", rsc: true }).res)).toBe("data");
    answer = never;
    let type = "";
    void w.get("/workout/cardio?_rsc=1", { mode: "cors", rsc: true }).res.then((r) => (type = r.type));
    await vi.advanceTimersByTimeAsync(3100);
    expect(type).toBe("error");
    expect(await text(w.get("/workout/cardio").res)).toBe(html("/workout/cardio", "v1"));
    expect(w.get("/workout", { mode: "cors" }).answered).toBe(false); // neither a page load nor Next.js's request
  });
});

describe("a new version", () => {
  test("is downloaded as a whole after a page load, asked for once, and the same version again changes nothing", async () => {
    const w = worker();
    await w.install();
    asked = [];
    await w.get("/workout").rest();
    expect(asked).toEqual(["/workout"]);
    version = "v2";
    await Promise.all([w.get("/workout").rest(), w.get("/").rest()]);
    expect(sets()).toEqual(["ironpath-pages-1", "ironpath-pages-2"]);
    expect(asked.filter((p) => p === file("late-v2.js"))).toHaveLength(1);
    answer = down;
    for (const p of PAGES) expect(await text(w.get(p).res)).toBe(html(p, "v2"));
    expect(await text(w.get(file("late-v1.js"), code("")).res)).toContain("late-v1"); // for a tab opened before
  });
  test("half a new version: the old one stays, whole", async () => {
    const w = worker();
    await w.install();
    version = "v2";
    answer = (p) => (p === file("p3-v2.js") ? down() : undefined);
    await w.get("/workout").rest();
    answer = down;
    for (const p of PAGES) expect(await text(w.get(p).res)).toBe(html(p, "v1"));
    expect(sets()).toEqual(["ironpath-pages-1"]);
  });
  test("two sets are kept, no more, also past the ninth", async () => {
    const w = worker();
    await w.install();
    for (let i = 2; i <= 11; i++) {
      version = `v${i}x`;
      await w.get("/workout").rest();
    }
    expect(sets()).toEqual(["ironpath-pages-10", "ironpath-pages-11"]);
    answer = down;
    expect(await text(w.get("/").res)).toBe(html("/", "v11x"));
  });
  test("code that didn't change is not downloaded again", async () => {
    const w = worker();
    await w.install();
    asked = [];
    answer = (p) => (PAGES.includes(p) ? reply(html(p, "v1") + "<!-- build 2 -->") : undefined);
    await w.get("/workout").rest();
    expect(asked.filter((p) => p.startsWith("/_next"))).toEqual([]);
    expect(sets()).toHaveLength(2);
    answer = down;
    expect(await text(w.get(file("late-v1.js"), code("")).res)).toContain("late-v1");
  });
});

test("the off switch deletes the kept pages, removes itself, and touches nothing else", async () => {
  await worker().install();
  await store.open("something-else");
  const off = worker("sw-off.js");
  await off.event("install");
  expect(off.self.skipWaiting).toHaveBeenCalled();
  await off.event("activate");
  expect(sets()).toEqual(["something-else"]);
  expect(off.self.registration.unregister).toHaveBeenCalled();
  expect(readFileSync("public/sw-off.js", "utf8")).not.toMatch(/"fetch"/);
});

describe("starting it", () => {
  afterEach(() => vi.unstubAllEnvs());
  function browser() {
    const old = { unregister: vi.fn(async () => true) };
    const sw = { register: vi.fn(async () => ({})), getRegistrations: vi.fn(async () => [old]), controller: {} as object | null };
    vi.stubGlobal("navigator", { serviceWorker: sw });
    vi.stubGlobal("caches", { ...store, match: async (p: string) => (await Promise.all([...store.all.values()].map((c) => c.match(p)))).find(Boolean) });
    return { sw, old };
  }
  test("only in the built app, and a newer one is always looked for", async () => {
    const { keepPages } = await import("../lib/keepPages");
    const { sw, old } = browser();
    vi.stubEnv("NODE_ENV", "production");
    await keepPages();
    expect(sw.register).toHaveBeenCalledWith("/sw.js", { updateViaCache: "none" });
    expect(old.unregister).not.toHaveBeenCalled();
  });
  test("in development a leftover one is removed with its pages", async () => {
    const { keepPages } = await import("../lib/keepPages");
    const { sw, old } = browser();
    await worker().install();
    await store.open("something-else");
    vi.stubEnv("NODE_ENV", "development");
    await keepPages();
    expect(sw.register).not.toHaveBeenCalled();
    expect(old.unregister).toHaveBeenCalled();
    expect(sets()).toEqual(["something-else"]);
  });
  test("a browser without it, or that refuses it, breaks nothing", async () => {
    const { keepPages, pagesKept } = await import("../lib/keepPages");
    vi.stubEnv("NODE_ENV", "production");
    vi.stubGlobal("navigator", {});
    await keepPages();
    expect(await pagesKept()).toBe(false);
    const { sw } = browser();
    sw.register.mockRejectedValue(new Error("blocked"));
    await keepPages();
  });
  test("the pages count as kept only when a whole set is there and the worker is in charge", async () => {
    const { pagesKept } = await import("../lib/keepPages");
    const { sw } = browser();
    expect(await pagesKept()).toBe(false);
    await worker().install();
    expect(await pagesKept()).toBe(true);
    sw.controller = null;
    expect(await pagesKept()).toBe(false);
  });
});
