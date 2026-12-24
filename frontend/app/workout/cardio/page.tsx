"use client";

import Link from "next/link";
import { useState } from "react";
import { Attention } from "../../../components/Attention";
import { CardioList } from "../../../components/CardioList";
import { Shell } from "../../../components/Shell";
import { StopBox } from "../../../components/StopBox";
import { TodayCard } from "../../../components/TodayCard";
import { cardioWeek, me, workout } from "../../../lib/api";
import { clock, dayName, localAt, longDay } from "../../../lib/day";
import { add, ALONE, type Op, read as readQueue, remember, sync } from "../../../lib/queue";
import { painLevel, shown, shownCardio, type ShownCardio } from "../../../lib/sets";
import type { LoggedCardio, Workout } from "../../../lib/types";
import { usePageQueue } from "../../../lib/useQueue";
import { useServer } from "../../../lib/useServer";
import card from "../../../components/card.module.css";
import css from "../../page.module.css";

const NOT_SAVED = "This device couldn't save that, so nothing changed. Your browser may be blocking storage, or it is full.";

/** sent: the changes the server already had when this was read. */
type Page = { user: string; tz: string; today: Workout; entries: LoggedCardio[]; sent: string[] };

async function readPage(token: string): Promise<Page> {
  const { user_id: user, timezone: tz } = await me(token);
  remember(token, user);
  const sent = readQueue(user).ops.filter((o) => o.state === "sent").map((o) => o.id);
  const [today, entries] = await Promise.all([workout(token), cardioWeek(token)]);
  return { user, tz, today, entries, sent };
}

const OFFLINE = { once: false, keep: true }; // an open page keeps working without signal

/** Cardio outside a workout, on any day: with or without a plan, and while training is paused. It never starts a workout. */
export default function CardioPage() {
  const page = useServer(readPage, OFFLINE);
  const { data, checked, problem } = page;
  return (
    <Shell title="Cardio" day={data?.today.local_date} here="/workout/cardio" page={page}>
      {data && <Week key={data.user} data={data} unchecked={problem === null ? null : checked} load={page.load} />}
    </Shell>
  );
}

const isAlone = (sid: string) => sid === ALONE;

function Week({ data, unchecked, load }: { data: Page; unchecked: Date | null; load: () => Promise<void> }) {
  const { user, tz, today, sent } = data;
  const queue = usePageQueue(user, sent, load, isAlone);
  const [error, setError] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  const { blocked, local_date: date, pain_rules: rules } = today;
  const view = shown(today, queue);
  const entries = shownCardio(data.entries, queue.ops.filter((o) => isAlone(o.sid))).reverse(); // newest first
  const dayOf = (c: LoggedCardio) => localAt(new Date(c.started_at), tz).day;

  const told = queue.ops.some((o) => o.stop);
  // Having no safe exercises stops no walk; anything else that blocks training, known or not, is a pause.
  const paused = told || (blocked !== null && blocked !== "no_safe_exercises");
  const red = told || (blocked === "on_hold" && entries.some((c) => dayOf(c) === date && painLevel(c, rules) === "red"));
  const days = [...new Set(entries.map(dayOf))].map((day) => {
    const name = unchecked ? null : dayName(day, date); // without an answer it may be another day by now
    return { key: day, name: name ? `${name}, ${longDay(day)}` : longDay(day), entries: entries.filter((c) => dayOf(c) === day) };
  });

  function save(op: Op, words: string): boolean {
    const ok = add(user, op);
    setError(ok ? null : NOT_SAVED);
    if (!ok) return false;
    setSaid(words);
    void sync();
    return true;
  }
  const inWorkout = (c: ShownCardio) => Boolean(c.workout_session_id);
  const about = (c: ShownCardio) => (
    <p className={card.mark}>
      Started {clock(c.started_at, tz)}{inWorkout(c) ? ". Part of a workout" : c.capture_method && c.capture_method !== "form" ? ". Told in chat" : ""}
    </p>
  );
  return (
    <div className={css.cards}>
      {unchecked && <p role="status">No signal: not checked since {clock(unchecked.toISOString(), tz)}. You can go on logging. Reloading this page needs a signal.</p>}
      {red && !queue.ops.some((o) => o.stop && o.state !== "sent") && <StopBox stop={{ text: rules.stop_text, number: rules.emergency_number }} />}
      <Attention user={user} queue={queue} rules={rules} view={view} tz={tz} />
      {blocked !== null && blocked !== "no_safe_exercises" && <TodayCard today={{ state: blocked, blocked, planned: null, notes: today.notes }} />}
      {view && <p>You have a workout open. Cardio logged here is kept apart from it. To add cardio to the workout, go back to it.</p>}
      <p role="status" className={card.note}>{said}</p>
      {error && <p role="alert">{error}</p>}
      <CardioList user={user} sid={ALONE} entries={entries} days={days} about={about} fixed={inWorkout} queue={queue} rules={rules} blocked={paused} still={false} tz={tz} save={save} />
      <p className={card.note}>{entries.length ? "This is your cardio of the last 7 days, with what you told the coach in chat." : "No cardio in the last 7 days."}</p>
      <Link className={css.log} href="/workout">{view ? "Back to the workout" : "Back to today's session"}</Link>
    </div>
  );
}
