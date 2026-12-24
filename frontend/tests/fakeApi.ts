import { vi } from "vitest";
import type { LoggedSet, OpenSession, Workout } from "../lib/types";
import { logged, workout } from "./helpers";

type Call = { method: string; path: string; body: any; token: string };
/** A small stand-in for the workout API with the server's own rules: the same request again answers the same, order matters. */
export function fakeApi(start: Workout = workout()) {
  const s = {
    today: start, user: "u1", offline: false, signedOut: false,
    calls: [] as Call[], // every request that reached the server
    loseNext: false, // the next change is stored, but its answer is lost
    refuse: null as null | ((c: Call) => [number, string] | null),
    hold: null as null | Promise<void>, summary: null as unknown,
    options: [{ exercise_id: "x-row", name: "Row" }, { exercise_id: "x-hinge", name: "Hinge" }] as unknown,
    keys: new Map<string, string>(), voided: new Set<string>(),
  };
  const fail = (status: number, code: string) => new Response(JSON.stringify({ detail: { code, message: "" } }), { status });
  const ok = (body: unknown = {}) => new Response(JSON.stringify(body), { status: 200 });
  const open = () => s.today.open_session;
  function change(c: Call): Response {
    const no = s.refuse?.(c);
    if (no) return fail(...no);
    const [, sid, what, id] = c.path.split("/").slice(1);
    if (c.method === "POST" && c.path === "/workouts") {
      if (s.keys.has(c.body.id)) return s.keys.get(c.body.id) === JSON.stringify(c.body) ? ok() : fail(409, "id_conflict");
      if (open()) return fail(409, "session_open");
      s.keys.set(c.body.id, JSON.stringify(c.body));
      const plan = s.today.planned!.exercises;
      const session: OpenSession = { id: c.body.id, started_at: c.body.started_at, exercises: c.body.exercises.map((e: any) => {
        const { rest_seconds, next, last_time, plan_exercise_id, ...lift } = plan.find((p) => p.plan_exercise_id === e.plan_exercise_id)!;
        return { id: e.id, plan_exercise_id, exercise: lift, target: { rest_seconds }, next, last_time, sets: [] };
      }) };
      s.today = { ...s.today, state: "in_progress", open_session: session };
      return ok();
    }
    if (what === "sets" && c.method === "PUT") {
      if (s.keys.has(id)) return s.keys.get(id) === JSON.stringify(c.body) ? ok() : fail(409, "id_conflict");
      if (open()?.id !== sid) return fail(409, s.keys.has(sid) ? "session_closed" : "session_unknown");
      const e = open()!.exercises.find((x) => x.id === c.body.session_exercise_id)!;
      const { replaces_set_id: old, idempotency_key: _k, session_exercise_id: _e, ...rest } = c.body;
      if (old && !e.sets.some((x) => x.id === old)) return fail(409, "replaces_gone");
      if (!old && e.sets.some((x) => x.set_index === c.body.set_index)) return fail(409, "set_number_taken");
      s.keys.set(id, JSON.stringify(c.body));
      const kg = rest.load_unit === "lb" ? Math.round(rest.load * 45.359237) / 100 : (rest.load ?? null);
      const set: LoggedSet = logged(id, { load: null, load_unit: null, reps: null, ...rest, load_kg: kg });
      if (rest.pain) set.pain = { score: rest.pain.score, region: `${rest.pain.side ? `${rest.pain.side} ` : ""}${rest.pain.region.replace("_", " ")}`, quality: rest.pain.quality ?? null };
      if (rest.pain && (rest.pain.score >= 9 || ["chest", "head"].includes(rest.pain.region))) s.today = { ...s.today, blocked: "on_hold" };
      s.today = { ...s.today, open_session: { ...open()!, exercises: open()!.exercises.map((x) => (x === e ? { ...x, sets: [...x.sets.filter((y) => y.id !== old), set] } : x)) } };
      return ok();
    }
    if (what === "exercises") {
      if (s.keys.has(c.body.id)) return s.keys.get(c.body.id) === JSON.stringify(c.body) ? ok() : fail(409, "id_conflict");
      if (s.today.blocked) return fail(409, s.today.blocked);
      const old = open()!.exercises.find((x) => x.id === c.body.replaces);
      if (!old) return fail(422, "exercise_unknown");
      s.keys.set(c.body.id, JSON.stringify(c.body));
      const name = (s.options as { exercise_id: string; name: string }[]).find((o) => o.exercise_id === c.body.exercise_id)!.name;
      const mine = { ...old, id: c.body.id, substituted_for_id: `of-${old.id}`, exercise: { ...old.exercise, id: c.body.exercise_id, name }, sets: [], next: null };
      const rest = open()!.exercises.flatMap((x) => (x !== old ? [x] : old.sets.length ? [{ ...old, exercise: { ...old.exercise, id: `of-${old.id}` } }] : [mine]));
      s.today = { ...s.today, open_session: { ...open()!, exercises: old.sets.length ? [...rest, mine] : rest } };
      return ok();
    }
    if (what === "sets") {
      if (!s.keys.has(id)) return fail(404, "");
      if (open()) s.today = { ...s.today, open_session: { ...open()!, exercises: open()!.exercises.map((x) => ({ ...x, sets: x.sets.filter((y) => y.id !== id) })) } };
      return new Response(null, { status: 204 });
    }
    if (what === "finish" || what === "abandon") {
      if (s.keys.has(`${sid}-${what}`)) return ok();
      if (open()?.id !== sid) return fail(409, "session_closed");
      if (what === "finish" && !open()!.exercises.some((e) => e.sets.length)) return fail(409, "no_sets");
      s.keys.set(`${sid}-${what}`, "");
      const status = what === "finish" ? "completed" : "abandoned";
      s.today = { ...s.today, state: what === "finish" ? "done" : "ready", open_session: null, today_sessions: [...s.today.today_sessions, { id: sid, status }] };
      s.summary ??= { id: sid, status, review: null, exercises: [] };
      return ok();
    }
    throw new Error(`an unexpected request: ${c.method} ${c.path}`);
  }
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (s.offline) throw new TypeError("Failed to fetch");
    const token = (init.headers as Record<string, string>).Authorization?.slice(7) ?? "";
    const c = { method: init.method!, path: url.split("/api/v1")[1], body: init.body ? JSON.parse(init.body as string) : null, token };
    s.calls.push(c);
    if (s.signedOut) return fail(401, "");
    if (c.path === "/me") return ok({ user_id: s.user, timezone: "Asia/Kolkata" });
    if (c.path === "/auth/logout") return new Response(null, { status: 204 });
    if (c.path === "/workouts/today") return ok(s.today);
    if (c.path.endsWith("/swaps")) return s.today.blocked ? fail(409, s.today.blocked) : ok({ options: s.options });
    if (c.method === "GET" && c.path.startsWith("/workouts/")) return s.summary ? ok(s.summary) : fail(404, "");
    if (s.hold) await s.hold;
    const got = change(c);
    if (s.loseNext) {
      s.loseNext = false;
      throw new TypeError("Failed to fetch");
    }
    return got;
  }));
  /** The changes that reached the server, in order. */
  const changes = () => s.calls.filter((c) => c.method !== "GET" && c.path.startsWith("/workouts"));
  return Object.assign(s, { changes });
}
