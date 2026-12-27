"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Attention } from "../../components/Attention";
import { ExerciseList } from "../../components/ExerciseList";
import { Shell } from "../../components/Shell";
import { StopBox } from "../../components/StopBox";
import { isKnown, TodayCard } from "../../components/TodayCard";
import { Unchecked } from "../../components/Unchecked";
import { WorkoutLogger } from "../../components/WorkoutLogger";
import { WorkoutSummary } from "../../components/WorkoutSummary";
import { localAt, longDay } from "../../lib/day";
import { add, ALONE, forgetFinished, type LocalSession, newKey, newOp, read as readQueue, sync } from "../../lib/queue";
import { liftOf, painLevel, shown } from "../../lib/sets";
import { usePageQueue } from "../../lib/useQueue";
import { useServer } from "../../lib/useServer";
import { readDay, savedDay, type WorkoutDay } from "../../lib/workoutDay";
import css from "../../components/Training.module.css";
import { Wrong } from "../../components/Wrong";
import shared from "../page.module.css";

const OFFLINE = { saved: savedDay }; // the page works without signal

/** Today's workout: start it, log its sets, finish it. Every change is saved on this device first (lib/queue.ts). */
export default function WorkoutPage() {
  const page = useServer(readDay, OFFLINE);
  const { data, unchecked, waiting } = page;
  return (
    <Shell title="Workout" back="/" when={data && (unchecked === null || localAt(new Date(), data.tz).day === data.today.local_date) ? longDay(data.today.local_date) : undefined} here="/workout" page={page}>
      {data && <Day key={data.user} data={data} unchecked={unchecked} waiting={waiting} load={page.load} ended={page.ended} />}
    </Shell>
  );
}

function Day({ data, unchecked, waiting, load, ended }: { data: WorkoutDay; unchecked: Date | null; waiting: boolean; load: () => Promise<void>; ended: (e: unknown, token: string) => boolean }) {
  const { user, tz, today, summary, sent } = data;
  const queue = usePageQueue(user, sent, load, (sid) => sid !== ALONE);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const { finished: last } = readQueue(user);
    if (last && localAt(new Date(last.at), tz).day !== today.local_date) forgetFinished(user);
  }, [user, tz, today]);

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
  const cardio = <Link className={shared.log} href="/workout/cardio">{view ? "Log cardio outside this workout" : "Log cardio"}</Link>;
  return (
    <div className={css.page}>
      {unchecked && <Unchecked at={unchecked} tz={tz} waiting={waiting} goOn={view !== null && !told && blocked === null} />}
      {paused && !queue.ops.some((o) => o.stop && o.state !== "sent") && <StopBox stop={{ text: rules.stop_text, number: rules.emergency_number }} />}
      <Attention user={user} queue={queue} rules={rules} view={view} tz={tz} />
      {(view || !old) && <TodayCard today={top} />}
      {error && <Wrong alert>{error}</Wrong>}
      {known && view && <WorkoutLogger key={view.session.id} user={user} view={view} queue={queue} rules={rules} blocked={blocked !== null || told !== undefined} targets={!old} tz={tz} more={cardio} ended={ended} load={load} />}
      {ready && planned && (
        <>
          <button onClick={start}>Start workout</button>
          <ExerciseList rows={planned.exercises.map((e) => ({ id: e.plan_exercise_id, name: e.name, next: e.next, rest: e.rest_seconds, last: e.last_time?.text ?? null }))} />
        </>
      )}
      {summary && !view && <WorkoutSummary done={summary} />}
      {summary && !view && state !== "ready" && <p className={css.muted}>A finished workout can&apos;t be changed here.</p>}
      {!(known && view) && cardio}
    </div>
  );
}
