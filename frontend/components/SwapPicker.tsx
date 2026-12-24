"use client";

import { useState } from "react";
import { ApiError, swapOptions } from "../lib/api";
import { readSession } from "../lib/session";
import type { SwapOption } from "../lib/types";
import card from "./card.module.css";
import css from "./MealForm.module.css";

const NO_SIGNAL = "The list needs a signal, because what is safe for you is checked each time. Try again when you have one.";

/** What may take the place of an exercise the user's pain rules out. The list is the server's, asked for each time.
 *  swap: false when this device could not store it. refused: the server allows no swap now, so the page is out of date. */
export function SwapPicker({ session, exercise, name, swap, ended, refused }: {
  session: string; exercise: string; name: string; swap: (o: SwapOption) => boolean; ended: (e: unknown, token: string) => boolean; refused: () => void;
}) {
  const [options, setOptions] = useState<SwapOption[] | null>(null);
  const [picked, setPicked] = useState("");
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function ask() {
    const token = readSession()?.token ?? "";
    setAsking(true);
    setError(null);
    try {
      setOptions(await swapOptions(token, session, exercise));
    } catch (e) {
      if (ended(e, token)) return;
      if (e instanceof ApiError && e.status >= 400 && e.status < 500) {
        setError("This exercise can't be swapped right now.");
        refused();
      } else setError(NO_SIGNAL);
    } finally {
      setAsking(false);
    }
  }
  if (options?.length === 0) return <p role="status" className={card.note}>Nothing else here is safe for you right now, so leave this one out today.</p>;
  if (options === null) {
    return (
      <div className={css.field}>
        {error && <p role="alert">{error}</p>}
        <div><button onClick={() => void ask()} disabled={asking} aria-label={`Swap ${name}`}>{asking ? "Loading…" : "Swap this exercise"}</button></div>
      </div>
    );
  }
  function save() {
    const o = options!.find((x) => x.exercise_id === picked);
    if (!o) return setError("Choose an exercise.");
    setError(null);
    swap(o);
  }
  return (
    <div className={css.form}>
      <fieldset className={css.slots}>
        <legend>Swap {name} for</legend>
        <div>
          {options.map((o) => (
            <label key={o.exercise_id}><input type="radio" name={`swap-${exercise}`} checked={picked === o.exercise_id} onChange={() => setPicked(o.exercise_id)} />{o.name}</label>
          ))}
        </div>
      </fieldset>
      {error && <p className={css.error} role="alert">{error}</p>}
      <div className={css.does}>
        <button onClick={save}>Swap</button>
        <button className="quiet" onClick={() => { setOptions(null); setPicked(""); setError(null); }}>Close</button>
      </div>
    </div>
  );
}
