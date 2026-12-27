"use client";

import { useState } from "react";
import { cardioAsLogged, cardioBody, cardioWords, typedCardio } from "../lib/cardio";
import { again, chain, deletes, drop, fix, type Op, type Queue, refusedOp, replaces, sync } from "../lib/queue";
import { asLogged, nextIndex, setBody, type Shown, setWords, stopFor, typedFrom } from "../lib/sets";
import type { PainRules } from "../lib/types";
import { CardioForm } from "./CardioForm";
import { SetForm } from "./SetForm";
import { BLOCKED } from "./TodayCard";
import css from "./Training.module.css";
import { Wrong } from "./Wrong";

const GONE = ["session_closed", "session_unknown"];

function why({ kind, code }: Op): string {
  if (code === "session_closed") return "This workout was already closed somewhere else, so these changes couldn't be added to it.";
  if (code === "session_unknown") return "This workout is no longer there, so these changes couldn't be added to it.";
  if (kind === "start") {
    if (code === "session_open") return "This workout can't be added while another one is open. Finish or stop the open one first.";
    if (Object.hasOwn(BLOCKED, code)) return `This workout couldn't be started: ${BLOCKED[code].charAt(0).toLowerCase()}${BLOCKED[code].slice(1)}.`;
    if (["not_started", "not_in_plan", "exercises_differ"].includes(code)) return "Your plan has changed, so this workout couldn't be started.";
    if (code === "bad_time") return "This workout couldn't be started, because its time looks wrong. Check your device's clock.";
    return "This workout couldn't be started.";
  }
  if (kind === "set") {
    if (code === "set_number_taken") return "Another set was logged in its place, maybe on another device. Send this one as an extra set, or remove it.";
    if (code.startsWith("replaces_")) return "The set you edited was changed or removed somewhere else, so your edit couldn't be saved.";
    return "This set couldn't be saved. Check it and send it again, or remove it.";
  }
  if (code === "notes_unavailable") return "Notes can't be saved right now. Your other changes wait until you send this again without a note, or remove it.";
  if (kind === "cardio") {
    if (code.startsWith("replaces_")) return "The cardio you edited was changed or removed somewhere else, so your edit couldn't be saved.";
    if (code === "bad_time") return "This cardio couldn't be saved, because its start time is too long ago or hasn't come yet. Check it and send it again.";
    return "This cardio couldn't be saved. Check it and send it again, or remove it.";
  }
  if (kind === "cardio_delete") return "This cardio couldn't be deleted.";
  if (kind === "note") return "Your note couldn't be saved.";
  if (kind === "swap") {
    if (Object.hasOwn(BLOCKED, code)) return `The exercise wasn't swapped: ${BLOCKED[code].charAt(0).toLowerCase()}${BLOCKED[code].slice(1)}.`;
    if (code === "not_allowed") return "The exercise wasn't swapped, because the one you chose isn't safe for you now. Choose another.";
    if (code === "exercise_unknown") return "The exercise was already swapped or removed somewhere else.";
    return "The exercise couldn't be swapped.";
  }
  if (kind === "delete") return "This set couldn't be deleted.";
  if (code === "no_sets") return "There are no sets in this workout, so it can't be finished. You can stop without finishing instead.";
  if (code === "bad_time") return "This workout couldn't be closed, because the time looks wrong. Check your device's clock, then go back and close it again.";
  return "This workout couldn't be closed.";
}

/** The first change the server refused. Everything after it waits until the user fixes or removes it: nothing is dropped unseen. */
export function Attention({ user, queue, rules, view, tz }: { user: string; queue: Queue; rules: PainRules; view: Shown | null; tz: string }) {
  const [open, setOpen] = useState<"edit" | "remove" | null>(null);
  const [failed, setFailed] = useState(false);
  const op = refusedOp(queue);
  if (!op) return null;
  const whole = op.kind === "start" || GONE.includes(op.code);
  const { ids, last } = chain(queue.ops, op);
  const red = queue.ops.some((o) => o.stop && o.state !== "sent" && (whole ? o.sid === op.sid : ids.has(o.id)));
  const names = new Map((queue.session?.id === op.sid ? queue.session.exercises : []).map((e) => [e.id, e]));
  const replaced = new Set(queue.ops.flatMap((o) => replaces(o) ?? deletes(o) ?? []));
  const lost = queue.ops.filter((o) => o.state !== "sent" && (whole ? o.sid === op.sid && !replaced.has(o.id) : o === last));
  const said = lost.flatMap((o) => (o.kind === "set" ? [{ id: o.id, words: setLine(o) }] : o.kind === "cardio" ? [{ id: o.id, words: cardioWords(cardioAsLogged(o)) }]
    : o.kind === "note" ? [{ id: o.id, words: "Your note about this workout" }] : []));
  // Only the server reads a note for warning signs, so one that is taken away here was never checked.
  const noted = queue.ops.some((o) => o.state !== "sent" && (whole ? o.sid === op.sid : ids.has(o.id)) && (o.kind === "note" || (o.kind === "cardio" && o.body.notes)));
  const lift = last.kind === "set" ? names.get(last.body.session_exercise_id) : undefined;
  const own = op.kind === "set" || op.kind === "cardio" || op.kind === "note"; // something the user wrote, which removing loses
  const redo = op.kind === "cardio" && last.kind === "cardio" && !whole && !op.code.startsWith("replaces_");
  const editable = op.kind === "set" && last.kind === "set" && !whole && !op.code.startsWith("replaces_") && lift;

  function setLine(o: Extract<Op, { kind: "set" }>) {
    const e = names.get(o.body.session_exercise_id);
    return e ? `${e.name}: ${setWords(asLogged(o), e)}` : "A set";
  }
  function done(ok: boolean) {
    setFailed(!ok);
    if (!ok) return false;
    setOpen(null);
    void sync();
    return true;
  }
  const inPlace = view?.session.exercises.find((e) => last.kind === "set" && e.id === last.body.session_exercise_id)?.sets ?? [];
  return (
    <section className={css.needs} aria-label="Needs attention">
      <h2>Needs attention</h2>
      <Wrong alert>{why(op)}</Wrong>
      {said.length > 0 && <ul>{said.map((s) => <li key={s.id}>{s.words}</li>)}</ul>}
      {failed && <Wrong alert>This device couldn&apos;t save that. Please try again.</Wrong>}
      {open === "edit" && editable ? (
        <SetForm key={op.id} user={user} lift={lift} rules={rules} start={typedFrom(asLogged(last), lift)} name="Send again" cancel={() => setOpen(null)}
          save={(set) => done(fix(user, op, setBody(set, op.body.session_exercise_id,
            op.code === "set_number_taken" ? nextIndex(inPlace) : op.body.set_index, op.body.replaces_set_id), stopFor(set.pain, rules)))} />
      ) : open === "edit" && redo ? (
        <CardioForm key={op.id} rules={rules} tz={tz} start={typedCardio(cardioAsLogged(last), tz)} old={cardioAsLogged(last)} name="Send again" cancel={() => setOpen(null)}
          save={(it) => done(fix(user, op, cardioBody(it, op.sid, op.body.replaces_id), stopFor(it.pain, rules)))} />
      ) : open === "remove" ? (
        <div key="ask" className={css.does} role="group" aria-label="Remove from this device?">
          <p>{whole ? `Remove this workout's changes from this device?${said.length ? " What is listed here will be lost." : ""}` : `Remove this ${op.kind === "note" ? "note" : op.kind === "cardio" ? "cardio" : "set"} from this device? It will be lost.`}{red && " The strong pain you told with it will be lost too, and won't pause your training here. Don't exercise until a doctor has checked it."}{noted && " Its note was never checked for warning signs. If it was about a symptom, ask a doctor before you exercise."}</p>
          <button key="keep" className="quiet" onClick={() => setOpen(null)}>Keep it</button>
          <button key="yes" onClick={() => done(drop(user, op, whole))}>Yes, remove</button>
        </div>
      ) : (
        <div key="does" className={css.does}>
          {(editable || redo) && <button onClick={() => setOpen("edit")}>Check and send again</button>}
          {(op.kind === "start" || op.kind === "note" || deletes(op)) && !GONE.includes(op.code) && <button onClick={() => done(again(user, op))}>Try again</button>}
          {own || whole ? <button className="quiet" onClick={() => setOpen("remove")}>Remove</button>
            : <button className="quiet" onClick={() => done(drop(user, op))}>{op.kind === "delete" ? "Keep the set" : op.kind === "cardio_delete" ? "Keep the cardio" : "Go back to the workout"}</button>}
        </div>
      )}
      {ids.size < queue.ops.filter((o) => o.state !== "sent").length && !whole && <p className={css.muted}>Your later changes wait on this device until this is settled.</p>}
    </section>
  );
}
