import { vi } from "vitest";
import type { LoggedCardio, LoggedSet, OpenSession, Workout } from "../lib/types";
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
    alone: [] as LoggedCardio[], // cardio outside a workout
    keys: new Map<string, string>(), voided: new Set<string>(),
  };
  const fail = (status: number, code: string) => new Response(JSON.stringify({ detail: { code, message: "" } }), { status });
  const ok = (body: unknown = {}) => new Response(JSON.stringify(body), { status: 200 });
  const open = () => s.today.open_session;
  const place = (p: any) => (p ? { score: p.score, region: `${p.side ? `${p.side} ` : ""}${p.region.replace("_", " ")}`, quality: p.quality ?? null } : null);
  const held = () => { s.today = { ...s.today, blocked: "on_hold", ...(!open() && { state: "on_hold", planned: null }) }; };
  /** What a note means: chest pain holds, throwing up switches the figures off. */
  function effect(text: string) {
    const level = /chest/.test(text) ? "red" : /throw up/.test(text) ? "support" : "none";
    if (level === "red") held();
    return { level, text: level === "red" ? "Something in your note, says the server." : level === "support" ? "Thank you for telling me, says the server." : null,
      support: level === "support" ? "Call this line." : null, next_action: null, hint: "Notes are not read as facts." };
  }
  function cardio(c: Call, id: string): Response {
    const own = c.method === "DELETE" ? s.alone.some((x) => x.id === id) : c.body.workout_session_id === undefined;
    const now = (list: LoggedCardio[]) => {
      if (own) s.alone = list;
      else s.today = { ...s.today, open_session: { ...open()!, cardio: list } };
    };
    if (c.method === "DELETE") {
      if (!s.keys.has(id) && !own) return fail(404, "");
      if (!own && !open()) return fail(409, "session_closed");
      now((own ? s.alone : (open()!.cardio ?? [])).filter((x) => x.id !== id));
      return new Response(null, { status: 204 });
    }
    const { notes = null, pain, workout_session_id: sid, replaces_id: old, idempotency_key: _k, ...rest } = c.body;
    const answer = () => {
      const heard = notes && { note_effect: effect(notes) }; // first: the hold it adds is in the notice too
      return ok({ id, notice: s.today.blocked === "on_hold" && !(pain?.score >= 9) ? "Training is paused, says the server." : null, ...heard });
    };
    if (s.keys.has(id)) return s.keys.get(id) === JSON.stringify(c.body) ? answer() : fail(409, "id_conflict");
    if (!own && open()?.id !== sid) return fail(409, s.keys.has(sid) ? "session_closed" : "session_unknown");
    const list = own ? s.alone : (open()!.cardio ?? []);
    if (old && !list.some((x) => x.id === old)) return fail(409, "replaces_gone");
    s.keys.set(id, JSON.stringify(c.body));
    now([...list.filter((x) => x.id !== old), { id, distance_km: null, incline_pct: null, speed_kmh: null, intensity: null, ...rest, notes, pain: place(pain), workout_session_id: sid ?? null, capture_method: "form" }]);
    const got = answer();
    if (pain?.score >= 9 || ["chest", "head"].includes(pain?.region)) held();
    return got;
  }
  function change(c: Call): Response {
    const no = s.refuse?.(c);
    if (no) return fail(...no);
    const [, sid, what, id] = c.path.split("/").slice(1);
    if (sid === "cardio") return cardio(c, what);
    if (what === "notes") {
      if (open()?.id !== sid) return fail(409, s.keys.has(sid) ? "session_closed" : "session_unknown");
      s.today = { ...s.today, open_session: { ...open()!, notes: c.body.text } };
      return ok(effect(c.body.text));
    }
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
      if (rest.pain) set.pain = place(rest.pain);
      if (rest.pain && (rest.pain.score >= 9 || ["chest", "head"].includes(rest.pain.region))) held();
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
      if (what === "finish" && !open()!.exercises.some((e) => e.sets.length) && !open()!.cardio?.length) return fail(409, "no_sets");
      s.keys.set(`${sid}-${what}`, "");
      const status = what === "finish" ? "completed" : "abandoned";
      const cardio = open()!.cardio;
      s.today = { ...s.today, state: what === "finish" ? "done" : "ready", open_session: null, today_sessions: [...s.today.today_sessions, { id: sid, status }] };
      s.summary ??= { id: sid, status, review: null, exercises: [], session_rpe: c.body.session_rpe ?? null, cardio };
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
    if (c.path === "/workouts/cardio?days=7" && c.method === "GET") return ok({ entries: [...s.alone, ...(open()?.cardio ?? []).map((x) => ({ capture_method: "form", ...x, workout_session_id: open()!.id }))], weekly_load: { total: 999 } });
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
