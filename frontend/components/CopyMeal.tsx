"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import { clock, localAt, longDay } from "../lib/day";
import { SLOTS, slotWord } from "../lib/meal";
import type { DayMeal } from "../lib/types";
import type { Copy } from "../lib/useCopy";
import css from "./CopyMeal.module.css";
import { NoteMessage } from "./NoteMessage";

/** Choosing the meal to copy, on today only. Copying saves at once, so the words say so before the tap. */
export function CopyPanel({ copy, today, tz, meals }: { copy: Copy; today: string; tz: string; meals: DayMeal[] }) {
  if (copy.unsure) return null; // the same request is waiting above
  if (!copy.open) return <button className="quiet" onClick={copy.show}>Copy last meal</button>;
  const { slot, busy, refused } = copy;
  return (
    <section className={css.panel} aria-label="Copy last meal">
      <fieldset className={css.slots} disabled={busy}>
        <legend>Which meal do you want to copy?</legend>
        <div>
          {SLOTS.map(([k, name]) => (
            <label key={k}><input type="radio" name="copy" checked={slot === k} onChange={() => copy.choose(k)} />{name}</label>
          ))}
        </div>
      </fieldset>
      <p className={css.note}>This saves right away, with the time now. You can edit it after.</p>
      {slot && meals.some((m) => m.meal_slot === slot) && (
        <p className={css.note}>You&apos;ve already logged {slotWord(slot)} today. This adds another.</p>
      )}
      {refused && (
        <div role="alert">
          <p className={css.error}>{refused.text}</p>
          {refused.told.map((t, i) => <p key={i} className={css.note}>You told the coach: {t}</p>)}
        </div>
      )}
      <div className={css.does}>
        <button onClick={() => copy.start(today, tz)} disabled={busy}>
          {busy ? "Copying…" : slot ? `Copy last ${slotWord(slot)} now` : "Copy now"}
        </button>
        <button className="quiet" onClick={copy.hide} disabled={busy}>Cancel</button>
      </div>
    </section>
  );
}

/** What came of the last copy. It stays at the top of the page until it is dismissed. words: the user's own chat words may be
 *  shown; not in supportive mode, or while the page doesn't know, because they can hold a figure. */
export function CopyResult({ copy, words }: { copy: Copy; words: boolean }) {
  const router = useRouter();
  const box = useRef<HTMLElement>(null);
  const { done, unsure, busy, tz } = copy;
  useEffect(() => {
    if (done || unsure) box.current?.focus(); // it opens above where the user tapped
  }, [done, unsure]);

  if (unsure) {
    return (
      <section ref={box} tabIndex={-1} className={css.result} aria-label="Copying">
        <p className={css.error} role="alert">
          We got no answer, so your {slotWord(unsure.meal_slot)} may or may not be copied. Try again: it can&apos;t be copied twice.
        </p>
        <div className={css.does}><button onClick={copy.again} disabled={busy}>{busy ? "Copying…" : "Try again"}</button></div>
      </section>
    );
  }
  if (!done) return null;
  const effect = done.note_effect;
  const left = done.not_copied;
  return (
    <section ref={box} tabIndex={-1} className={css.result} aria-label="Copied">
      <div role="status">
        <h2>Copied from your {slotWord(done.meal_slot)} on {longDay(done.copied_from_date)}</h2>
        {done.items.some((i) => i.amount_is === "assumed") && (
          <p className={css.note}>Amounts we assumed then are still marked ≈ until you change them.</p>
        )}
        <p className={css.note}>Saved at {clock(done.eaten_at, tz)}. Notes aren&apos;t copied.</p>
      </div>
      {left.length > 0 && (
        <div>
          <p>Not copied, because {left.length === 1 ? "it was" : "they were"} only told to the coach in chat:</p>
          <ul>
            {words ? left.map((m) => <li key={m.ref}>{m.text ?? "A meal"}</li>)
              : <li>{left.length === 1 ? "1 meal" : `${left.length} meals`}</li>}
          </ul>
        </div>
      )}
      {effect && <NoteMessage effect={effect} />}
      <div className={css.does}>
        <Link href={`/food/log?day=${localAt(new Date(done.eaten_at), tz).day}&edit=${done.id}`}>Edit</Link>
        {effect?.level === "red"
          ? <button onClick={() => { copy.dismiss(); router.push("/"); }}>Go to Today</button>
          : <button className="quiet" onClick={copy.dismiss}>OK</button>}
      </div>
    </section>
  );
}
