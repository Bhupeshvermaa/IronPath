// The service worker (slice 4e-2): keeps four pages and their code on the device, so they open without signal. Nothing else is ever kept: the pages
// hold no user data, and the API is on another address, which this file never touches. To switch it off, publish sw-off.js in its place.
// A set is one complete copy: the four pages with every code file they name. A set counts only once its DONE mark is there, so half a download is
// never used. The newest is shown; the one before stays, because a tab opened earlier may still ask for its code.
const PAGES = ["/", "/workout", "/workout/cardio", "/signin"];
const CODE = "/_next/static/";
const SETS = "ironpath-pages-";
const DONE = "/ironpath-pages-done";
const WAIT = 3000; // decided 25 Dec 2026: no answer by then, and the kept page is shown

const number = (name) => Number(name.slice(SETS.length));
/** The sets on this device, the newest first. */
async function sets() {
  return (await caches.keys()).filter((n) => n.startsWith(SETS)).sort((a, b) => number(b) - number(a));
}
async function complete() {
  const names = await sets();
  const done = await Promise.all(names.map(async (n) => Boolean(await (await caches.open(n)).match(DONE))));
  return names.filter((_, i) => done[i]);
}
async function kept(path) {
  const [newest] = await complete();
  return newest && (await caches.open(newest)).match(path, { ignoreVary: true });
}
async function keptCode(path) {
  for (const name of await complete()) {
    const file = await (await caches.open(name)).match(path, { ignoreVary: true });
    if (file) return file;
  }
  return undefined;
}

const codeIn = (html) => [...new Set(html.match(/\/_next\/static\/[^"'\\\s<>()]+/g) ?? [])];
/** A Wi-Fi login page, an error page or a redirect is an answer too, but never one to keep. */
const isOurs = (res, html) => res.status === 200 && !res.redirected && html.includes("<title>Iron Path</title>") && codeIn(html).length > 0;

async function download() {
  const before = await sets();
  const name = SETS + (before.length ? number(before[0]) + 1 : 1);
  try {
    const set = await caches.open(name);
    const code = new Set();
    await Promise.all(PAGES.map(async (path) => {
      const res = await fetch(path, { cache: "no-cache", credentials: "omit" });
      const html = await res.clone().text();
      if (!isOurs(res, html)) throw new Error(`not our page: ${path}`);
      codeIn(html).forEach((f) => code.add(f));
      await set.put(path, res);
    }));
    await Promise.all([...code].map(async (path) => {
      const res = (await keptCode(path)) ?? (await fetch(path, { credentials: "omit" })); // a file never changes under its name
      if (res.status !== 200 || res.redirected || (res.headers.get("Content-Type") ?? "").includes("text/html")) throw new Error(`no code: ${path}`);
      await set.put(path, res);
    }));
    await set.put(DONE, new Response("ok"));
  } catch (e) {
    await caches.delete(name);
    throw e;
  }
  const stay = (await complete()).slice(0, 2);
  await Promise.all((await sets()).filter((n) => !stay.includes(n)).map((n) => caches.delete(n)));
}
let running = null; // one download at a time
const keep = () => (running ??= download().catch(() => {}).finally(() => (running = null)));

/** The network answered with this page: when it is not the one kept, a new set is downloaded for the next load. */
async function compare(path, res) {
  const html = await res.text();
  if (!isOurs(res, html)) return;
  const old = await kept(path);
  if (!old || (await old.text()) !== html) await keep();
}

let quietUntil = 0; // the network has just not answered: the next page need not wait for it again
const gaveUp = () => void (quietUntil = Date.now() + 10_000);
const inTime = (asked) => new Promise((done, fail) => {
  const timer = setTimeout(() => {
    gaveUp();
    fail(new Error("no answer in time"));
  }, WAIT);
  asked.then(done, fail).finally(() => clearTimeout(timer));
});

async function page(path, asked) {
  asked.catch(() => {}); // it may fail long after the kept page was shown
  const old = await kept(path);
  if (!old) return asked;
  if (Date.now() < quietUntil) return old;
  try {
    const res = await inTime(asked);
    return res.status >= 500 ? old : res;
  } catch {
    return old;
  }
}

self.addEventListener("install", (e) => {
  self.skipWaiting();
  e.waitUntil(keep()); // when it fails, the next page load tries again
});
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const { request } = e;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith(CODE)) return e.respondWith(keptCode(url.pathname).then((file) => file ?? fetch(request)));
  if (!PAGES.includes(url.pathname)) return;
  if (request.mode === "navigate") {
    const both = fetch(request).then((res) => [res, res.clone()]); // one to show, one to compare
    e.waitUntil(both.then(([, copy]) => compare(url.pathname, copy)).catch(() => {}));
    e.respondWith(page(url.pathname, both.then(([res]) => res)));
  } else if (request.headers.get("RSC")) {
    // A tapped link: with no answer in time Next.js loads the page itself, which is answered above.
    e.respondWith(inTime(fetch(request)).catch(() => Response.error()));
  }
});
