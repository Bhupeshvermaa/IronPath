"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import type { DraftItem } from "../lib/meal";
import { NAME_MAX, nameHidden, savedProblem, savedRequest } from "../lib/saved";
import type { Limits } from "../lib/types";
import { type Saving, UNSURE_SAVED } from "../lib/useSaved";
import { NoteMessage } from "./NoteMessage";
import css from "./SavedMeals.module.css";

/** Keeps the foods being written under a name, next to the meal form. It logs nothing. locked: the meal itself is being saved. */
export function SaveAsMeal({ saving, items, limits, locked }: { saving: Saving; items: DraftItem[]; limits: Limits; locked: boolean }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const box = useRef<HTMLElement>(null);
  const { busy, error, unsure, done } = saving;
  useEffect(() => {
    if (done) box.current?.focus(); // the button that was pressed is gone
  }, [done]);

  function submit(e: FormEvent) {
    e.preventDefault();
    if (locked) return;
    if (unsure) return void saving.send(unsure);
    const wrong = savedProblem(name, items, limits);
    if (wrong) return saving.fail(wrong);
    void saving.send(savedRequest(name, items, null));
  }
  function close() {
    setOpen(false);
    setName("");
    saving.fail(null);
    saving.dismiss();
  }

  if (done) {
    return (
      <section ref={box} tabIndex={-1} className={css.panel} aria-label="Saved meal">
        <p role="status">{nameHidden(done) ? "Saved." : `Saved as “${done.name}”.`} This meal isn&apos;t logged yet.</p>
        {done.note_effect && <NoteMessage effect={done.note_effect} />}
        <div className={css.does}><button className="quiet" onClick={close}>OK</button></div>
      </section>
    );
  }
  if (!open) return <button className={`quiet ${css.alone}`} onClick={() => setOpen(true)} disabled={locked}>Save as a meal</button>;
  return (
    <form className={css.panel} onSubmit={submit} noValidate aria-label="Save as a meal">
      <div className={css.field}>
        <label htmlFor="saved-name">Name for this meal</label>
        <input id="saved-name" autoComplete="off" maxLength={NAME_MAX} value={name} onChange={(e) => setName(e.target.value)} disabled={busy || unsure !== null} />
      </div>
      <p className={css.note}>Keeps these foods and amounts to use again. It doesn&apos;t log the meal.</p>
      {(unsure || error) && <p className={css.error} role="alert">{unsure ? UNSURE_SAVED : error}</p>}
      <div className={css.does}>
        <button type="submit" disabled={busy || locked}>{busy ? "Saving…" : unsure ? "Try again" : "Save to saved meals"}</button>
        {!unsure && <button type="button" className="quiet" onClick={close} disabled={busy}>Not now</button>}
      </div>
    </form>
  );
}
