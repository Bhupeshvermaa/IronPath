"use client";

import { type FormEvent, useState } from "react";
import { newOp, type Op } from "../lib/queue";
import type { Shown } from "../lib/sets";
import { SyncMark } from "./SyncMark";
import css from "./Training.module.css";
import { Wrong } from "./Wrong";

export const NOTE_MAX = 1000; // the server's own
export const NOTE_HELP = "Notes are checked for warning signs when they're sent, but they aren't saved as pain reports. If something hurt, use Something hurt? on the set or cardio, or tell the coach.";

/** The workout's one note. Its words are shown in its form alone: they are the user's own and can hold figures the app keeps off the screen. */
export function NoteCard({ session, still, number, save }: { session: Shown["session"]; still: boolean; number: string; save: (op: Op, words: string) => boolean }) {
  const { note } = session;
  const [text, setText] = useState<string | null>(null); // null: the form is closed
  const [error, setError] = useState<string | null>(null);

  function close() {
    setText(null);
    setError(null);
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    const said = (text ?? "").trim();
    if (!said) return setError(note ? "A saved note can't be emptied, only changed." : "Write something first.");
    if (said === note?.text) return close(); // nothing new to send, or for the server to answer again
    if (!save({ ...newOp(session.id, { kind: "note", body: { text: said } }), number }, "Note saved.")) return;
    close();
  }
  if (still && !note) return null;
  return (
    <section className={css.card} aria-label="Note">
      <h2>Note</h2>
      {text !== null && !still ? (
        <form className={css.form} onSubmit={submit} noValidate aria-label="Workout note">
          <div className={css.field}>
            <label htmlFor="workout-note">Note about this workout</label>
            <textarea id="workout-note" rows={3} maxLength={NOTE_MAX} value={text} onChange={(e) => setText(e.target.value)} />
            <p className={css.muted}>{NOTE_HELP} Put how hard the workout was in its own field when you finish.</p>
          </div>
          {error && <Wrong alert>{error}</Wrong>}
          <div className={css.does}>
            <button type="submit" className={css.go}>Save note</button>
            <button type="button" className="quiet" onClick={close}>Close</button>
          </div>
        </form>
      ) : (
        <div className={css.form}>
          {note && <div><p>Your note is saved.</p><SyncMark mark={note.mark} /></div>}
          {!still && note?.mark !== "attention" && <div><button className="quiet" onClick={() => setText(note?.text ?? "")}>{note ? "Edit note" : "Add a note"}</button></div>}
        </div>
      )}
    </section>
  );
}
