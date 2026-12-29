// The only file that talks to the API. The browser calls it directly, so health data never passes the Next.js server.
import { heardOfPause } from "./copy";
import type { Assessment, Chosen, PlanAnswers, Start, Training } from "./plan";
import type { Session } from "./session";
import type { BodyAnswers, FoodAnswers, HealthAnswers, Goal, Profile, TrainingAnswers } from "./setup";
import type { Answers, BodyDay, BodyRequest, Card, CopiedMeal, CopyRequest, Dashboard, Day, Existing, Finished, FoodSearch, LoggedCardio, LogMeal, MealRequest, SavedAnswer, SavedMeal, SavedRequest, SwapOption, Workout, OldMessage } from "./types";

const BASE = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "") + "/api/v1";
const TIMEOUT_MS = 15_000;

/** status 0: no answer (offline, server down, or an unexpected 500, which the browser reports as a CORS error).
 *  code: the server's own word for a refusal, such as "replaces_gone". It is never shown.
 *  range: what the server says about a figure outside its limits, in words for the user.
 *  missing: the facts the server says a plan lacks.
 *  copiedFrom, texts: the day and the user's own words that a refused copy names. existing: the entry already logged. */
export class ApiError extends Error {
  constructor(readonly status: number, readonly detail: string = "", readonly code: string = "",
    readonly copiedFrom: string | null = null, readonly texts: string[] = [], readonly existing: Existing | null = null, readonly missing: string[] = [], readonly range: string = "") {
    super(`API ${status}`);
  }
}

const PAUSES = ["on_hold", "clearance_pending", "pregnancy", "no_safe_exercises"];
/** A note that is a warning sign, or cardio logged during a pause: training is paused, whichever page sent it. */
function saysPaused(answer: unknown): boolean {
  const a = answer as { level?: unknown; notice?: unknown; note_effect?: { level?: unknown } | null } | null;
  return a?.level === "red" || a?.note_effect?.level === "red" || (typeof a?.notice === "string" && a.notice !== "");
}

async function call(method: string, path: string, { token, body }: { token?: string; body?: unknown } = {}): Promise<unknown> {
  let res: Response;
  try {
    res = await fetch(BASE + path, {
      method,
      headers: {
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      credentials: "omit",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new ApiError(0);
  }
  const data = res.status === 204 ? null : await res.json().catch(() => undefined);
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | undefined)?.detail;
    const { code, copied_from_date: from, texts, existing, missing, message } = (detail ?? {}) as { code?: unknown; copied_from_date?: unknown; texts?: unknown; existing?: Existing; missing?: unknown; message?: unknown };
    if (typeof code === "string" && PAUSES.includes(code)) heardOfPause(code);
    throw new ApiError(res.status, typeof detail === "string" ? detail : "", typeof code === "string" ? code : "",
      isDay(from) ? from : null, Array.isArray(texts) ? texts.filter((t) => typeof t === "string") : [], typeof existing?.id === "string" ? existing : null, words(missing) ? missing : [], code === "out_of_range" && typeof message === "string" ? message : "");
  }
  if (data === undefined) throw new ApiError(0);
  if (saysPaused(data)) heardOfPause();
  return data;
}

export const requestCode = (email: string) => call("POST", "/auth/code", { body: { email } });
export const login = (email: string, code: string) => call("POST", "/auth/login", { body: { email, code } }) as Promise<Session>;
export type SignUp = { email: string; code: string; invite_code: string; birth_date: string; timezone: string; health_data_consent: true };
/** Makes the account and signs in. No readable answer: it may have been made all the same. */
export async function signUp(body: SignUp): Promise<Session> {
  const got = (await call("POST", "/auth/signup", { body })) as Session | null;
  if (typeof got?.token !== "string" || typeof got.expires_at !== "string") throw new ApiError(0);
  return got;
}
export const logout = (token: string) => call("POST", "/auth/logout", { token });

/** Thrown when the answer is not one this version can read. */
export class UnreadableAnswer extends Error {}

export async function dashboard(token: string): Promise<Dashboard> {
  const got = (await call("GET", "/dashboard", { token })) as Partial<Dashboard> | null;
  const c = got?.cards;
  // A missing safety card must never look like "no safety hold".
  if (typeof got?.local_date !== "string" || !c || !("safety" in c) || !c.today || !c.food) throw new UnreadableAnswer();
  return got as Dashboard;
}

const isExercise = (e: { next?: unknown; last_time?: unknown } | null) => {
  const next = e?.next as { text?: unknown; words?: unknown } | null | undefined;
  return next === null || (typeof next?.text === "string" && Array.isArray(next.words));
};

const words = (x: unknown): x is string[] => Array.isArray(x) && x.every((w) => typeof w === "string");
/** Without them a pain that must stop the workout could pass as a small one. */
const isPainRules = (r: Partial<Workout["pain_rules"]> | undefined) => Boolean(r) && [r!.flag_from, r!.severe_from].every(Number.isFinite)
  && [r!.flag_qualities, r!.red_regions, r!.regions, r!.sided].every(words) && [r!.stop_text, r!.relief_text, r!.emergency_number].every((t) => typeof t === "string" && t !== "");

const isCardio = (list: unknown) => list === undefined || (Array.isArray(list) && list.every((c) => typeof c?.id === "string" && typeof c.modality === "string"
  && Number.isFinite(c.duration_min) && typeof c.started_at === "string"));

export function isWorkout(x: unknown): x is Workout {
  const got = x as Partial<Workout> | null | undefined;
  // A missing "blocked" must never look like "training is fine".
  return typeof got?.local_date === "string" && typeof got.state === "string" && got.blocked !== undefined && Array.isArray(got.notes)
    && got.planned !== undefined && got.open_session !== undefined && Array.isArray(got.today_sessions) && isPainRules(got.pain_rules)
    && isCardio(got.open_session?.cardio)
    && [got.planned, got.open_session].every((s) => s === null || (Array.isArray(s.exercises) && s.exercises.every(isExercise)));
}
/** Without its workout, an entry of a closed one would look free to change. */
export const isWeek = (x: unknown): x is LoggedCardio[] => Array.isArray(x) && isCardio(x) && x.every((c) => c.workout_session_id !== undefined && typeof c.capture_method === "string");
export function isFinished(x: unknown): x is Finished {
  const got = x as Partial<Finished> | null | undefined;
  const r = got?.review?.value;
  return typeof got?.status === "string" && isCardio(got.cardio) && got.review !== undefined && Array.isArray(got.exercises) && got.exercises.every((e) => Array.isArray(e?.sets))
    && (!r || (Array.isArray(r.words) && Array.isArray(r.exercises) && r.exercises.every(isExercise)));
}

/** Today's workout: what is planned, or the session that is open, from any day. */
export async function workout(token: string): Promise<Workout> {
  const got = await call("GET", "/workouts/today", { token });
  if (!isWorkout(got)) throw new UnreadableAnswer();
  return got;
}

/** The cardio of the last 7 days, told in chat or logged here. The server also adds up the week, which is not read: a walk told in both counts twice there. */
export async function cardioWeek(token: string): Promise<LoggedCardio[]> {
  const got = (await call("GET", "/workouts/cardio?days=7", { token })) as { entries?: LoggedCardio[] } | null;
  if (!isWeek(got?.entries)) throw new UnreadableAnswer();
  return got.entries;
}

/** A finished session with its review; null when it is not there or not finished. */
export async function finished(token: string, id: string): Promise<Finished | null> {
  let got: unknown;
  try {
    got = await call("GET", `/workouts/${id}`, { token });
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
  if (!isFinished(got)) throw new UnreadableAnswer();
  return got.status === "completed" ? got : null;
}

/** What may replace an exercise now; only the server decides that. Empty: nothing is safe. */
export async function swapOptions(token: string, session: string, exercise: string): Promise<SwapOption[]> {
  const got = (await call("GET", `/workouts/${session}/exercises/${exercise}/swaps`, { token })) as { options?: SwapOption[] } | null;
  if (!Array.isArray(got?.options) || !got.options.every((o) => typeof o?.exercise_id === "string" && typeof o.name === "string")) throw new UnreadableAnswer();
  return got.options;
}

/** Sends one change waiting on this device, exactly as it was stored. */
export const sendOp = (token: string, method: "POST" | "PUT" | "DELETE", path: string, body?: unknown) => call(method, `/workouts${path}`, { token, body });

/** Hands the coach a message; the answer is the id its reply comes under. The same key again never records a fact twice. */
export async function sendMessage(token: string, { text, key }: { text: string; key: string }): Promise<string> {
  const got = (await call("POST", "/coach/chat", { token, body: { message: text, idempotency_key: key } })) as { event_id?: unknown } | null;
  if (typeof got?.event_id !== "string") throw new UnreadableAnswer();
  return got.event_id;
}
/** The reply as it is made, step by step. It stays open for as long as that takes, so the caller ends it. */
export async function openReply(token: string, event: string, signal: AbortSignal): Promise<ReadableStream<Uint8Array>> {
  const res = await fetch(`${BASE}/coach/stream/${event}`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store", credentials: "omit", signal });
  if (!res.ok || !res.body) throw new ApiError(res.status);
  return res.body;
}
const isOld = (m: Partial<OldMessage> | null): m is OldMessage => typeof m?.id === "string" && !Number.isNaN(Date.parse(String(m.created_at)))
  && (m.hidden ? m.text === null : typeof m.text === "string")
  && (m.from === "user" || (m.from === "coach" && Array.isArray(m.receipts) && m.receipts.every((r) => typeof r?.summary === "string")
    && (m.question === null || typeof m.question === "string") && [m.support, m.relief].every((x) => x === null || typeof x?.text === "string")));
/** What was said before, oldest first. next: pass it as before for the page before this one; null when there is none. */
export async function chatHistory(token: string, limit: number, before?: string): Promise<{ timezone: string; messages: OldMessage[]; next: string | null }> {
  const got = (await call("GET", `/coach/history?limit=${limit}${before ? `&before=${before}` : ""}`, { token })) as { timezone?: unknown; messages?: OldMessage[]; next_before?: unknown } | null;
  if (!isZone(got?.timezone) || !Array.isArray(got.messages) || !got.messages.every(isOld) || (got.next_before !== null && typeof got.next_before !== "string")) throw new UnreadableAnswer();
  return { timezone: got.timezone, messages: got.messages, next: got.next_before };
}
/** The changes the coach has offered that can still be confirmed. */
export async function openCards(token: string): Promise<Card[]> {
  const got = (await call("GET", "/confirmations", { token })) as { confirmations?: Card[] } | null;
  if (!Array.isArray(got?.confirmations) || !got.confirmations.every((c) => typeof c?.confirm_id === "string" && typeof c.kind === "string")) throw new UnreadableAnswer();
  return got.confirmations;
}
export const confirmCard = (token: string, id: string) => call("POST", `/confirmations/${id}`, { token });

const FIGURES = ["estimated", "uncounted", "target_state", "remaining", "notes"];

const isDay = (x: unknown): x is string => typeof x === "string" && /^\d{4}-\d{2}-\d{2}$/.test(x);
const onDay = (date?: string) => (date ? `?date=${date}` : "");

const isRange = (x: unknown) => Array.isArray(x) && x.length === 2 && x.every(Number.isFinite);
const isZone = (x: unknown): x is string => {
  try {
    return typeof x === "string" && x !== "" && Boolean(new Intl.DateTimeFormat("en", { timeZone: x }));
  } catch {
    return false;
  }
};

/** One day's sleep and weights; without a date, today by the server's clock. */
export async function bodyDay(token: string, date?: string): Promise<BodyDay> {
  const got = (await call("GET", `/log/day${onDay(date)}`, { token })) as Partial<BodyDay> | null;
  if (!isDay(got?.date) || !isDay(got.today) || !isZone(got.timezone) || !isRange(got.limits?.kg) || !isRange(got.limits?.sleep_hours)
    || !Array.isArray(got.sleep) || !got.sleep.every((n) => Number.isFinite(n?.hours) && Array.isArray(n.told_with))
    || !got.feeling || !(["energy", "stress", "sleep_fragmented"] as const).every((k) => got.feeling![k] === null || typeof got.feeling![k]?.id === "string")
    || !Array.isArray(got.weights) || !got.weights.every((w) => typeof w?.measured_at === "string")) throw new UnreadableAnswer();
  return got as BodyDay;
}

/** Saves one night, one weight, or some answers to how the user feels. The same request again answers the same; voided: it was removed in the meantime. */
export const saveBody = (token: string, { what, id, body }: BodyRequest) =>
  call("PUT", `/log/${what}/${id}`, { token, body }) as Promise<{ voided?: boolean } | null>;
export const removeBody = (token: string, what: "sleep" | "weight", id: string) =>
  call("DELETE", `/facts/${what === "sleep" ? "recovery_logs" : "measurements"}/${id}`, { token });
/** Takes one answer out of its day. id: the entry it was seen in; what else that entry holds stays. */
export const removeAnswer = (token: string, id: string, name: keyof Answers) => call("DELETE", `/log/feeling/${id}/${name}`, { token });

/** Who is signed in. Changes waiting on this device belong to a user, never to a sign-in. */
export async function me(token: string): Promise<{ user_id: string; timezone: string }> {
  const got = (await call("GET", "/me", { token })) as { user_id?: unknown; timezone?: unknown } | null;
  if (typeof got?.user_id !== "string" || !got.user_id || !isZone(got.timezone)) throw new UnreadableAnswer();
  return { user_id: got.user_id, timezone: got.timezone };
}

const isDate = (x: unknown) => typeof x === "string" && /^\d{4}-\d{2}-\d{2}$/.test(x);
function readProfile(x: unknown): Profile {
  const got = x as Partial<Profile> | null;
  const g = got?.goal;
  if (!Number.isInteger(got?.onboarding_stage) || !Number.isInteger(got?.onboarding_stages) || g === undefined) throw new UnreadableAnswer();
  if (g !== null && !(typeof g.primary_goal === "string" && words(g.secondary_goals) && words(g.success) && (g.target_date === null || isDate(g.target_date)))) throw new UnreadableAnswer();
  const b = got?.body;
  const maybe = (v: unknown, type: "number" | "string") => v === null || typeof v === type;
  if (b === undefined || (b !== null && !([b.height_cm, b.weight_kg, b.waist_cm].every((v) => maybe(v, "number")) && [b.weighed, b.sex_for_energy].every((v) => maybe(v, "string"))))) throw new UnreadableAnswer();
  const t = got?.training;
  if (t === undefined || (t !== null && !([t.training_days, t.session_minutes].every((v) => maybe(v, "number")) && [t.experience, t.training_location].every((v) => maybe(v, "string")) && words(t.equipment)))) throw new UnreadableAnswer();
  const f = got?.food;
  const days = (x: unknown) => Array.isArray(x) && x.every((r) => typeof r?.pattern === "string" && Array.isArray(r.weekdays) && r.weekdays.every((d: unknown) => [1, 2, 3, 4, 5, 6, 7].includes(d as number)));
  // An allergy that can't be read must never look like none.
  if (f === undefined || (f !== null && !(maybe(f.meals_per_day, "number") && [f.diet_pattern, f.who_cooks, f.food_budget].every((v) => maybe(v, "string")) && [f.allergies, f.excluded_foods].every(words)
    && days(f.weekday_rules) && Array.isArray(f.supplements) && f.supplements.every((s) => typeof s?.dose_amount === "number" && [s.product_name, s.compound, s.dose_unit, s.how_often].every((v) => typeof v === "string")) && [f.from_chat?.diet_patterns, f.from_chat?.allergies, f.from_chat?.excluded_foods].every(words) && days(f.from_chat.weekday_rules)
    && Array.isArray(f.from_chat.supplements) && f.from_chat.supplements.every((s) => typeof s?.product_name === "string")))) throw new UnreadableAnswer();
  // Whether a doctor must check the user first must never be guessed.
  const h = got?.health;
  if (h === undefined || (h !== null && typeof h.needs_doctor_clearance !== "boolean")) throw new UnreadableAnswer();
  return got as Profile;
}
/** What onboarding has saved so far. */
export const profile = async (token: string) => readProfile(await call("GET", "/profile", { token }));
/** Saves stage 1 as a whole: an answer left out is taken back. The same answers again write nothing. */
export const saveGoal = async (token: string, goal: Goal) => readProfile(await call("PATCH", "/profile", { token, body: { stage: "goal", ...goal } }));

/** Saves stage 2 as a whole, in the same way. A changed weight replaces the sign-up weight only, never one logged later. */
export const saveBodyStage = async (token: string, answers: BodyAnswers) => readProfile(await call("PATCH", "/profile", { token, body: { stage: "body", ...answers } }));

/** Saves stage 5, once: after it the server answers 409 to every stage. */
export const saveHealth = async (token: string, answers: HealthAnswers) => readProfile(await call("PATCH", "/profile", { token, body: { stage: "health", ...answers } }));
/** Saves stage 4 as a whole: what is left out of a list is taken off, so all of it is always sent. */
export const saveFood = async (token: string, answers: FoodAnswers) => readProfile(await call("PATCH", "/profile", { token, body: { stage: "food", ...answers } }));
/** Saves stage 3 as a whole, in the same way. For a gym the server takes the home equipment off the profile. */
export const saveTraining = async (token: string, answers: TrainingAnswers) => readProfile(await call("PATCH", "/profile", { token, body: { stage: "training", ...answers } }));

const isFigure = (x: unknown): x is number => Number.isFinite(x);
const orNull = (x: unknown, ok: (v: unknown) => boolean) => x === null || ok(x);
const isText = (x: unknown): x is string => typeof x === "string";
const isFigures = (x: unknown) => { const f = x as Record<string, unknown> | undefined; return isFigure(f?.kcal) && [f.protein_g, f.carbs_g, f.fat_g].every((v) => orNull(v, isFigure)); };
/** An estimate or a target, null when the server shows none. */
const isRated = (x: unknown, ok: (v: never) => boolean) => { const r = x as { value?: unknown; ref?: unknown } | null | undefined; return r === null || (isText(r?.ref) && Boolean(r.value) && ok(r.value as never)); };

function readAssessment(x: unknown): Assessment {
  const got = x as Partial<Assessment> | null;
  const isEstimate = (v: Assessment["estimates"]["bmr"]) => isRated(v, (e: Record<string, unknown>) => [e.value, e.low, e.high].every(isFigure));
  if (!isText(got?.state) || !words(got.notes) || !orNull(got.started_on, isDate) || !got.estimates || ![got.estimates.bmr, got.estimates.tdee].every(isEstimate)
    || !orNull(got.inputs?.occupation_activity, (v) => isText((v as { value?: unknown } | undefined)?.value)) || !orNull(got.inputs?.avg_steps, (v) => isFigure((v as { value?: unknown } | undefined)?.value))
    || !isRated(got.targets, (t: Record<string, unknown>) => isFigures(t) && isText(t.rationale) && orNull(t.suggested, isFigures))) throw new UnreadableAnswer();
  return got as Assessment;
}

function readTraining(x: unknown): Training {
  const got = x as Partial<Training> | null;
  const isExerciseOfPlan = (e: Record<string, unknown>) => [e.exercise_id, e.name].every(isText) && isFigure(e.sets) && typeof e.per_side === "boolean" && (isFigure(e.target_seconds) || (e.target_seconds === null && isFigure(e.rep_low) && isFigure(e.rep_high)));
  const isSession = (s: Record<string, unknown>) => [s.id, s.name].every(isText) && [1, 2, 3, 4, 5, 6, 7].includes(s.day_of_week as number) && isFigure(s.est_minutes) && Array.isArray(s.exercises) && s.exercises.every(isExerciseOfPlan);
  if (!isText(got?.state) || !words(got.notes) || !orNull(got.started_on, isDate) || !Array.isArray(got.left_out) || !got.left_out.every((l) => isText(l?.text))
    || !isRated(got.plan, (p: Record<string, unknown>) => isText(p.rationale) && Array.isArray(p.sessions) && p.sessions.every(isSession))) throw new UnreadableAnswer();
  if (PAUSES.includes(got.state)) heardOfPause(got.state); // the workout kept on this device may not know yet
  return got as Training;
}
/** The starting point: estimates and targets, and the training week. */
export async function startingPoint(token: string): Promise<Start> {
  const [a, t] = await Promise.all([call("GET", "/plan/assessment", { token }), call("GET", "/plan/training", { token })]);
  return { assessment: readAssessment(a), training: readTraining(t) };
}
/** Saves the answers and works the targets out. The same answers again write nothing. */
export const workOut = (token: string, answers: PlanAnswers) => call("POST", "/plan/assessment", { token, body: answers });
/** Makes the week from today's facts. The same facts again write nothing. */
export const makeWeek = (token: string) => call("POST", "/plan/training", { token });
/** Puts the user's own figures in place of the targets on screen, or refuses them. The same figures again write nothing. */
export const adjustTargets = (token: string, targets_id: string, chosen: Chosen) => call("POST", "/plan/targets/adjust", { token, body: { targets_id, ...chosen } });
/** Starts exactly the week and targets on screen, or nothing. The same call again starts nothing twice. */
export const startPlan = (token: string, plan_id: string, targets_id: string | null) => call("POST", "/plan/start", { token, body: { plan_id, targets_id } });

/** For the Food pages. tz: the profile's timezone, which decides the day a meal belongs to. held: setup isn't done, so Food waits;
 *  only the server's plain no says so. */
export async function foodUser(token: string): Promise<{ tz: string; held: boolean }> {
  const got = (await call("GET", "/me", { token })) as { timezone?: unknown; setup_done?: unknown } | null;
  if (!isZone(got?.timezone)) throw new UnreadableAnswer();
  return { tz: got.timezone, held: got.setup_done === false };
}

/** One day's meals and totals; without a date, today by the server's clock. In supportive mode every field for figures is absent; only some absent is not an answer. */
export async function day(token: string, date?: string): Promise<Day> {
  const got = (await call("GET", `/nutrition/day${onDay(date)}`, { token })) as Partial<Day> | null;
  const sent = got ? FIGURES.filter((k) => k in got).length : 0;
  if (typeof got?.date !== "string" || !Array.isArray(got.meals) || (sent !== 0 && sent !== FIGURES.length)) throw new UnreadableAnswer();
  return got as Day;
}

/** One day's meals with what editing needs. In supportive mode its names and notes can hold a figure the user typed: show day()'s. */
export async function foodLogs(token: string, date: string): Promise<LogMeal[]> {
  const got = (await call("GET", `/nutrition/food-logs${onDay(date)}`, { token })) as { meals?: LogMeal[] } | null;
  if (!Array.isArray(got?.meals)) throw new UnreadableAnswer();
  return got.meals;
}

export async function findFoods(token: string, q: string): Promise<FoodSearch> {
  const got = (await call("GET", `/nutrition/foods?q=${encodeURIComponent(q)}`, { token })) as FoodSearch | null;
  if (!Array.isArray(got?.foods) || !got.limits || !Array.isArray(got.custom_units)) throw new UnreadableAnswer();
  return got;
}

export const saveMeal = (token: string, { id, body }: MealRequest) =>
  call("PUT", `/nutrition/food-logs/${id}`, { token, body }) as Promise<SavedAnswer>;
export const deleteMeal = (token: string, id: string) => call("DELETE", `/nutrition/food-logs/${id}`, { token });

/** Logs a meal again as the slot held it on the last earlier day. The server saves it at once; the same request again answers the same. */
export async function copyMeal(token: string, body: CopyRequest): Promise<CopiedMeal> {
  const got = (await call("POST", "/nutrition/food-logs/copy", { token, body })) as CopiedMeal | null;
  if (typeof got?.id !== "string" || !isDay(got.copied_from_date) || !Array.isArray(got.items) || !Array.isArray(got.not_copied)) throw new UnreadableAnswer();
  return got;
}

/** The saved meals, the last used first. In supportive mode the server has already put a stand-in for a name with a figure. */
export async function savedMeals(token: string): Promise<SavedMeal[]> {
  const got = (await call("GET", "/nutrition/saved-meals", { token })) as { saved_meals?: SavedMeal[] } | null;
  if (!Array.isArray(got?.saved_meals) || !got.saved_meals.every((m) => typeof m?.name === "string" && Array.isArray(m.items))) throw new UnreadableAnswer();
  return got.saved_meals;
}

export async function putSaved(token: string, { id, body }: SavedRequest): Promise<SavedMeal & SavedAnswer> {
  const got = (await call("PUT", `/nutrition/saved-meals/${id}`, { token, body })) as (SavedMeal & SavedAnswer) | null;
  if (typeof got?.id !== "string" || typeof got.name !== "string") throw new UnreadableAnswer();
  return got;
}
export const deleteSaved = (token: string, id: string) => call("DELETE", `/nutrition/saved-meals/${id}`, { token });
