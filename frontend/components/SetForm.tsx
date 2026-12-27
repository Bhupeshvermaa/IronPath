"use client";

import { type FormEvent, useId, useRef, useState } from "react";
import { EMPTY, hands, isTimed, readSet, readWeight, type Typed } from "../lib/sets";
import type { Lift, PainRules } from "../lib/types";
import { PainFields } from "./PainFields";
import css from "./Training.module.css";
import { Wrong } from "./Wrong";

const NOT_SAVED = "This device couldn't save it, so nothing was logged. Your browser may be blocking storage, or it is full.";
const MARKS: Record<string, string> = { kg: "kg", lb: "lb", slab: "Numbered slabs" };

/** One set. Its numbers start empty: the coach's target is shown above and never filled in. start: the set being edited, or only its unit.
 *  save: false when this device could not store it. */
export function SetForm({ lift, rules, start, name, save, cancel }: {
  lift: Lift; rules: PainRules; start: Typed; name: string; save: (set: Exclude<ReturnType<typeof readSet>, string>) => boolean; cancel: () => void;
}) {
  const id = useId();
  const first = useRef<HTMLInputElement>(null);
  const [typed, setTyped] = useState(start);
  const [error, setError] = useState<string | null>(null);
  const put = (over: Partial<Typed>) => setTyped((t) => ({ ...t, ...over }));
  const two = hands(lift) > 1;
  const total = two ? readWeight(typed, lift) : "";
  const slab = typed.unit === "slab";

  function submit(e: FormEvent) {
    e.preventDefault();
    const set = readSet(typed, lift);
    if (typeof set === "string") return setError(set);
    if (!save(set)) return setError(NOT_SAVED);
    setError(null);
    setTyped({ ...EMPTY, unit: typed.unit });
    first.current?.focus();
  }
  return (
    <form className={css.form} onSubmit={submit} noValidate aria-label={`${name}: ${lift.name}`}>
      {lift.load_mode !== null && (
        <fieldset className={css.choices}>
          <legend>{lift.load_mode === "stack" ? "How is the stack marked?" : "Weight in"}</legend>
          <div>
            {(lift.load_mode === "stack" ? ["kg", "lb", "slab"] : ["kg", "lb"]).map((u) => (
              <label key={u}><input type="radio" name={`${id}-unit`} checked={typed.unit === u} onChange={() => put({ unit: u, weight: "" })} />{MARKS[u]}</label>
            ))}
          </div>
        </fieldset>
      )}
      <div className={css.cells}>
        {lift.load_mode !== null && (
          <div className={css.field}>
            <label htmlFor={`${id}-weight`}>{slab ? "Slab number" : `${two ? "Weight in each hand" : lift.load_mode === "barbell" ? "Weight, bar included" : "Weight"}${typed.unit && ` (${typed.unit})`}`}</label>
            <input id={`${id}-weight`} ref={first} inputMode={slab ? "numeric" : "decimal"} autoComplete="off" value={typed.weight} onChange={(e) => put({ weight: e.target.value })} />
          </div>
        )}
        <div className={css.field}>
          <label htmlFor={`${id}-count`}>{isTimed(lift) ? "Seconds" : "Reps"}{lift.per_side && " on each side"}</label>
          <input id={`${id}-count`} ref={lift.load_mode === null ? first : undefined} inputMode="numeric" autoComplete="off" value={typed.count} onChange={(e) => put({ count: e.target.value })} />
        </div>
        {!isTimed(lift) && (
          <div className={css.field}>
            <label htmlFor={`${id}-rir`}>Reps left in you (optional)</label>
            <select id={`${id}-rir`} value={typed.rir} onChange={(e) => put({ rir: e.target.value })}>
              <option value="">Not sure</option>
              {[0, 1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n === 5 ? "5 or more" : n}</option>)}
            </select>
          </div>
        )}
      </div>
      {typeof total !== "string" && <p className={css.muted}>{total.load} {total.load_unit} in total</p>}
      <label className={css.tick}><input type="checkbox" checked={typed.warmup} onChange={(e) => put({ warmup: e.target.checked })} />Warm-up set</label>
      <PainFields id={id} pain={typed.pain} rules={rules} had={start.pain !== null} put={(pain) => put({ pain })} />
      {error && <Wrong alert>{error}</Wrong>}
      <div className={css.does}>
        <button type="submit" className={css.go}>{name}</button>
        <button type="button" className="quiet" onClick={cancel}>Close</button>
      </div>
    </form>
  );
}
