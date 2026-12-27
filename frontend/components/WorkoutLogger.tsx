"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { clock, localAt, longDay, momentOf } from "../lib/day";
import { add, newOp, type Op, type Queue, sync, unsent } from "../lib/queue";
import { isLoggable, isTimed, kept, lastUnit, MAX_SETS, nextIndex, painLevel, setBody, stopFor, type Shown, type ShownExercise, type ShownSet, setWords, typedFrom, EMPTY } from "../lib/sets";
import type { Next, PainRules } from "../lib/types";
import { CardioList } from "./CardioList";
import { ExerciseList } from "./ExerciseList";
import { NoteCard } from "./NoteCard";
import { SetForm } from "./SetForm";
import { SwapPicker } from "./SwapPicker";
import { SyncMark } from "./SyncMark";
import css from "./Training.module.css";
import { Wrong } from "./Wrong";

const NOT_SAVED = "This device couldn't save that, so nothing changed. Your browser may be blocking storage, or it is full.";
const LONGEST_MS = 12 * 3_600_000; // the server takes no end time later than this after the start
/** The coach's one total for every set, in kg. Null when there is none to compare with: a swap, a weight in lb, or sets that differ. */
const coachKg = (n: Next | null) => (n && n.decision !== "swap" && n.load_unit === "kg" && !n.set_loads ? (n.load_kg ?? null) : null);
type Open = { exercise: string; set: string | null; what: "form" | "delete" };

/** targets: false when they may not be shown, such as on another day. more: what stands below the workout, above its footer. blocked: no new sets; what was logged can still be changed. */
export function WorkoutLogger({ user, view, queue, rules, blocked, targets, tz, more, ended, load }: {
  user: string; view: Shown; queue: Queue; rules: PainRules; blocked: boolean; targets: boolean; tz: string; more: ReactNode;
  ended: (e: unknown, token: string) => boolean; load: () => Promise<void>;
}) {
  const [open, setOpen] = useState<Open | null>(null); // one form at a time
  const [error, setError] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  const { session, starting, closing } = view;
  const left = unsent(queue).filter((o) => o.sid === session.id && o.kind !== "finish" && o.kind !== "abandon").length;
  const refused = queue.ops.some((o) => o.kind === "start" && o.sid === session.id && o.state === "refused");
  const still = closing !== null || refused; // nothing more is changed here

  function save(op: Op, words: string): boolean {
    const ok = add(user, op, kept(session));
    setError(ok ? null : NOT_SAVED);
    if (!ok) return false;
    setSaid(words);
    void sync();
    return true;
  }

  const show = targets && !blocked;
  const takenBy = (e: ShownExercise) => session.exercises.find((x) => x.substituted_for_id && x.substituted_for_id === e.exercise.id);

  function setsOf(e: ShownExercise) {
    const lift = e.exercise;
    const loggable = isLoggable(lift);
    const coach = show && !takenBy(e) ? coachKg(e.next) : null;
    let n = 0;
    const mine = open?.exercise === e.id ? open : null;
    const row = (s: ShownSet) => {
      const name = s.is_warmup ? "Warm-up" : `Set ${++n}`;
      const here = !still && mine?.set === s.id ? mine : null;
      return (
        <li key={s.id}>
          <p className={css.said}>{name}: {setWords(s, lift)}</p>
          <SyncMark mark={s.mark} />
          {here?.what === "form" ? (
            <SetForm user={user} lift={lift} coach={coach} rules={rules} start={typedFrom(s, lift)} name="Save change" cancel={() => setOpen(null)}
              save={(set) => {
                const ok = save({ ...newOp(session.id, { kind: "set", body: setBody(set, e.id, s.set_index, s.id) }), stop: stopFor(set.pain, rules, s) }, `${name} changed.`);
                if (ok) setOpen(null);
                return ok;
              }} />
          ) : here ? (
            <div key="asking" className={css.does} role="group" aria-label={`Delete ${name.toLowerCase()} of ${lift.name}?`}>
              <p>Delete this set?{s.pain && " The pain you told with it is deleted too."}{painLevel(s, rules) === "red" && " The pause on your training stays until a doctor has checked you."}</p>
              <button key="keep" className="quiet" onClick={() => setOpen(null)}>Keep it</button>
              <button key="yes" onClick={() => save(newOp(session.id, { kind: "delete", set_id: s.id }), `${name} deleted.`) && setOpen(null)}>Yes, delete</button>
            </div>
          ) : !still && s.mark !== "attention" && (
            <div key="does" className={css.does}>
              {loggable && <button className="quiet" aria-label={`Edit ${name.toLowerCase()} of ${lift.name}`} onClick={() => setOpen({ exercise: e.id, set: s.id, what: "form" })}>Edit</button>}
              <button className="quiet" aria-label={`Delete ${name.toLowerCase()} of ${lift.name}`} onClick={() => setOpen({ exercise: e.id, set: s.id, what: "delete" })}>Delete</button>
            </div>
          )}
        </li>
      );
    };
    const index = nextIndex(e.sets);
    const swap = e.next?.decision === "swap";
    const taken = takenBy(e);
    const going = queue.ops.find((o) => o.kind === "swap" && o.body.replaces === e.id && o.state !== "refused");
    const hurt = e.sets.filter((s) => s.pain).at(-1);
    return (
      <div className={css.sets}>
        {e.sets.length === 0 ? <p>No sets logged</p> : <ul className={css.rows} aria-label={`Sets of ${lift.name}`}>{e.sets.map(row)}</ul>}
        {!loggable && <p className={css.muted}>Update needed: this version of the app can&apos;t log this exercise.</p>}
        {!blocked && hurt && painLevel(hurt, rules) === "swap" && (
          <p role="status">{rules.relief_text}{hurt.mark === "device" && " Which exercises to leave out is checked once this set is sent."}</p>
        )}
        {!blocked && swap && (taken ? <p className={css.muted}>Swapped for {taken.exercise.name}.</p>
          : going?.kind === "swap" ? <p role="status" className={css.muted}>Swapping to {going.name}. You can log it once the swap is sent.</p>
            : still ? null
              : view.starting ? <p className={css.muted}>Leave this one out for now. It can be swapped once this workout is sent.</p>
                : <SwapPicker session={session.id} exercise={e.id} name={lift.name} ended={ended} refused={() => void load()} swap={(o) => {
                  const body = { id: crypto.randomUUID(), exercise_id: o.exercise_id, replaces: e.id, reason: "pain" as const };
                  return save(newOp(session.id, { kind: "swap", name: o.name, body }), `Swap saved: ${lift.name} for ${o.name}.`);
                }} />)}
        {!still && !blocked && !swap && loggable && index <= MAX_SETS && (mine?.set === null ? (
          <SetForm user={user} lift={lift} coach={coach} rules={rules} start={{ ...EMPTY, unit: lastUnit(e) }} name="Save set" cancel={() => setOpen(null)}
            save={(set) => save({ ...newOp(session.id, { kind: "set", body: setBody(set, e.id, index) }), stop: stopFor(set.pain, rules) }, `${isTimed(lift) ? "Hold" : "Set"} saved: ${lift.name}.`)} />
        ) : (
          <div><button aria-label={`Log a set of ${lift.name}`} onClick={() => setOpen({ exercise: e.id, set: null, what: "form" })}>Log a set</button></div>
        ))}
      </div>
    );
  }

  const count = session.exercises.reduce((all, e) => all + e.sets.length, 0);
  return (
    <>
      <div>
        <p className={css.muted}>Started {longDay(localAt(new Date(session.started_at), tz).day)}, {clock(session.started_at, tz)}</p>
        <p role="status" className={css.muted}>{said}</p>
      </div>
      {starting && !refused && (
        <p className={css.muted}>This workout isn&apos;t sent yet. Whether training is still OK for you today is checked once it is.</p>
      )}
      {error && <Wrong alert>{error}</Wrong>}
      <ExerciseList rows={session.exercises.map((e) => ({
        id: e.id, name: e.exercise.name, next: show && !takenBy(e) ? e.next : null, rest: e.target?.rest_seconds ?? null,
        last: show ? (e.last_time?.text ?? null) : null, sets: setsOf(e),
      }))} />
      <CardioList user={user} sid={session.id} entries={session.cardio} queue={queue} rules={rules} blocked={blocked} still={still} tz={tz} save={save} />
      <NoteCard session={session} still={still} number={rules.emergency_number} save={save} />
      {more}
      {closing ? (
        <p role="status" className={css.card}>
          {closing === "finish" ? "Finishing" : "Stopping"}{left > 0 ? `: ${left} ${left === 1 ? "change" : "changes"} still to send first.` : "…"}
        </p>
      ) : !refused && (
        <Close started={session.started_at} cardio={session.cardio.length > 0} count={count} tz={tz}
          close={(kind, at, effort) => save(newOp(session.id, kind === "finish" ? { kind, body: { finished_at: at!, ...(effort && { session_rpe: Number(effort) }) } } : { kind, body: at ? { abandoned_at: at } : {} }), "")} />
      )}
    </>
  );
}

/** Finishing or stopping, each asked once. A workout left open over 12 hours needs the time it ended: it is never guessed. */
function Close({ started, cardio, count, tz, close }: {
  started: string; cardio: boolean; count: number; tz: string; close: (kind: "finish" | "abandon", at: string | null, effort: string) => boolean;
}) {
  const [asking, setAsking] = useState<"finish" | "abandon" | null>(null);
  const [ended, setEnded] = useState("");
  const [effort, setEffort] = useState(""); // nothing is chosen for the user
  const empty = count === 0 && !cardio;
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => box.current?.focus(), [asking]); // the question stands at the end of the page: this brings it into view
  const begun = Date.parse(started);
  const long = Date.now() - begun > LONGEST_MS;

  function finish() {
    const now = Date.now();
    if (now - begun <= LONGEST_MS) return void close("finish", new Date(Math.max(now, begun)).toISOString(), effort);
    const [day, time] = ended.split("T");
    if (!day || !time) return setError("Add the day and time you finished.");
    const at = momentOf(day, time, tz).getTime();
    if (at < begun || at > begun + LONGEST_MS || at > now) return setError("Use a time after you started, and at most 12 hours later.");
    close("finish", new Date(at).toISOString(), effort);
  }
  const back = () => {
    setAsking(null);
    setError(null);
  };
  if (asking === "finish") {
    return (
      <div key="finish" ref={box} tabIndex={-1} className={`${css.card} ${css.ask}`} role="group" aria-label="Finish this workout?">
        <p>{empty ? "No sets are logged, so there's nothing to finish. You can stop without finishing instead." : `Finish this workout? You can't change it afterwards.${count === 0 ? " Only cardio is logged, and finishing still counts this as the planned workout done." : ""}`}</p>
        {long && !empty && (
          <div className={css.field}>
            <label htmlFor="ended">When did you finish?</label>
            <input id="ended" type="datetime-local" value={ended} onChange={(e) => setEnded(e.target.value)} />
          </div>
        )}
        {!empty && (
          <fieldset className={`${css.choices} ${css.ten} ${css.hard}`}>
            <legend>How hard was the whole workout? 1 is very easy, 10 is the hardest. (optional)</legend>
            <div>
              {Array.from({ length: 10 }, (_, i) => String(i + 1)).map((n) => (
                <label key={n}><input type="radio" name="effort" checked={effort === n} onChange={() => setEffort(n)} onClick={() => effort === n && setEffort("")} />{n}</label>
              ))}
            </div>
          </fieldset>
        )}
        {error && <Wrong alert>{error}</Wrong>}
        <div className={css.does}>
          <button key="back" className="quiet" onClick={back}>Keep going</button>
          {empty ? <button key="stop" onClick={() => setAsking("abandon")}>Stop without finishing</button> : <button key="yes" onClick={finish}>Yes, finish</button>}
        </div>
      </div>
    );
  }
  if (asking === "abandon") {
    return (
      <div key="abandon" ref={box} tabIndex={-1} className={`${css.card} ${css.ask}`} role="group" aria-label="Stop without finishing?">
        <p>Stop without finishing? {count > 0 && `${count === 1 ? "Your set stays" : `Your ${count} sets stay`} saved. `}{cardio && "Your cardio stays saved. "}This workout won&apos;t count as a finished one.</p>
        <div className={css.does}>
          <button key="back" className="quiet" onClick={back}>Keep going</button>
          <button key="yes" onClick={() => close("abandon", long ? null : new Date(Math.max(Date.now(), begun)).toISOString(), "")}>Yes, stop</button>
        </div>
      </div>
    );
  }
  return (
    <div key="does" className={css.foot}>
      <div>
        <button onClick={() => setAsking("finish")}>Finish workout</button>
        <button className={`quiet ${css.quiet}`} onClick={() => setAsking("abandon")}>Stop without finishing</button>
      </div>
    </div>
  );
}
