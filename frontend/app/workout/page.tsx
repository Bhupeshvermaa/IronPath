"use client";

import { useEffect, useRef, useState } from "react";
import { Attention } from "../../components/Attention";
import { ExerciseList } from "../../components/ExerciseList";
import { Shell } from "../../components/Shell";
import { StopBox } from "../../components/StopBox";
import { isKnown, TodayCard } from "../../components/TodayCard";
import { WorkoutLogger } from "../../components/WorkoutLogger";
import { WorkoutSummary } from "../../components/WorkoutSummary";
import { finished, me, workout } from "../../lib/api";
import { clock, localAt } from "../../lib/day";
import { add, forget, forgetFinished, type LocalSession, newKey, newOp, type Queue, read as readQueue, remember, sync } from "../../lib/queue";
import { liftOf, painLevel, shown } from "../../lib/sets";
import type { Finished, Workout } from "../../lib/types";
import { useQueue } from "../../lib/useQueue";
import { useServer } from "../../lib/useServer";
import card from "../../components/card.module.css";
import css from "../page.module.css";

/** sent: the changes the server already had when this was read, so this device needs them no longer. */
type Page = { user: string; tz: string; today: Workout; summary: Finished | null; sent: string[] };

async function readPage(token: string): Promise<Page> {
  const { user_id: user, timezone: tz } = await me(token);
  remember(token, user);
  const sent = readQueue(user).ops.filter((o) => o.state === "sent").map((o) => o.id);
  const today = await workout(token);
  // The last one finished here today, also when it was started yesterday; else the last one started and finished today.
  const here = readQueue(user).finished;
  const id = here && localAt(new Date(here.at), tz).day === today.local_date ? here.id : today.today_sessions.filter((s) => s.status === "completed").at(-1)?.id;
  return { user, tz, today, sent, summary: id ? await finished(token, id) : null };
}

const OFFLINE = { once: false, keep: true }; // an open page keeps working without signal

/** Today's workout: start it, log its sets, finish it. Every change is saved on this device first (lib/queue.ts). */
export default function WorkoutPage() {
  const page = useServer(readPage, OFFLINE);
  const { data, checked, problem } = page;
  return (
    <Shell title="Workout" day={data?.today.local_date} here="/workout" page={page}>
      {data && <Day key={data.user} data={data} unchecked={problem === null ? null : checked} load={page.load} ended={page.ended} />}
    </Shell>
  );
}

function Day({ data, unchecked, load, ended }: { data: Page; unchecked: Date | null; load: () => Promise<void>; ended: (e: unknown, token: string) => boolean }) {
  const { user, tz, today, summary, sent } = data;
  const all = useQueue(user);
  const queue: Queue = { ...all, ops: all.ops.filter((o) => !sent.includes(o.id)) };
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    forget(user, sent);
    const { finished: last } = readQueue(user);
    if (last && localAt(new Date(last.at), tz).day !== today.local_date) forgetFinished(user);
  }, [user, sent, tz, today]);
  // Once nothing more can be sent, the page shows what the server stored.
  const head = queue.ops.find((o) => o.state !== "sent");
  const news = !head || head.state === "refused" ? queue.ops.filter((o) => o.state === "sent" || o === head).map((o) => o.id + o.state).join() : "";
  const reload = useRef(load);
  reload.current = load;
  useEffect(() => {
    if (news) void reload.current();
  }, [news]);

  const isToday = () => localAt(new Date(), tz).day === today.local_date;
  const old = unchecked !== null && !isToday(); // yesterday's plan is never shown as today's
  const view = shown(today, queue);
  const { state, blocked, planned } = today;
  const rules = today.pain_rules;
  // A pain that stops the workout counts from the moment it is saved here; later the server's hold does.
  const told = queue.ops.find((o) => o.stop);
  const paused = told !== undefined || (blocked === "on_hold" && (view?.session.exercises.some((e) => e.sets.some((s) => painLevel(s, rules) === "red")) || view?.session.cardio.some((c) => painLevel(c, rules) === "red")));
  const known = isKnown({ state, blocked, planned });

  function start() {
    if (!planned) return;
    if (!isToday()) {
      setError("The day has changed, or your device's clock is wrong. Check today's session and try again.");
      return void load();
    }
    const session: LocalSession = {
      id: crypto.randomUUID(), plan_session_id: planned.plan_session_id, name: planned.name, started_at: new Date().toISOString(),
      exercises: planned.exercises.map((e) => ({ ...liftOf(e), id: crypto.randomUUID(), plan_exercise_id: e.plan_exercise_id })),
    };
    const { id, plan_session_id, started_at } = session;
    const body = { id, idempotency_key: newKey(), plan_session_id, started_at, exercises: session.exercises.map((e) => ({ id: e.id, plan_exercise_id: e.plan_exercise_id! })) };
    if (!add(user, newOp(id, { kind: "start", body }), session)) {
      return setError("This device couldn't save it, so the workout didn't start. Your browser may be blocking storage, or it is full.");
    }
    setError(null);
    void sync();
  }

  // Today's plan is not named beside an open session: that one can be from another day.
  const top = view ? { ...today, state: known ? "in_progress" : state, planned: null } : {
    ...today, planned: planned && { ref: "", name: planned.name, est_minutes: planned.est_minutes, exercise_count: planned.exercises.length },
  };
  const ready = known && !told && !view && !old && state === "ready";
  return (
    <div className={css.cards}>
      {unchecked && <p role="status">No signal: not checked since {clock(unchecked.toISOString(), tz)}. {view && "You can go on logging. "}Reloading this page needs a signal.</p>}
      {paused && !queue.ops.some((o) => o.stop && o.state !== "sent") && <StopBox stop={{ text: rules.stop_text, number: rules.emergency_number }} />}
      <Attention user={user} queue={queue} rules={rules} view={view} tz={tz} />
      {(view || !old) && <TodayCard today={top} />}
      {error && <p role="alert">{error}</p>}
      {known && view && <WorkoutLogger key={view.session.id} user={user} view={view} queue={queue} rules={rules} blocked={blocked !== null || told !== undefined} targets={!old} tz={tz} ended={ended} load={load} />}
      {ready && planned && (
        <>
          <button onClick={start}>Start workout</button>
          <ExerciseList rows={planned.exercises.map((e) => ({ id: e.plan_exercise_id, name: e.name, next: e.next, rest: e.rest_seconds, last: e.last_time?.text ?? null }))} />
        </>
      )}
      {summary && !view && <WorkoutSummary done={summary} />}
      {summary && !view && state !== "ready" && <p className={card.note}>A finished workout can&apos;t be changed here.</p>}
    </div>
  );
}
