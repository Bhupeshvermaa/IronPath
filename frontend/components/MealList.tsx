"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { clock } from "../lib/day";
import { amountText, dietNotes, slotName } from "../lib/meal";
import type { DayMeal, LogMeal } from "../lib/types";
import { Info } from "./Info";
import css from "./MealList.module.css";
import { Assumed, Fact } from "./Provenance";

/** meal: from GET /day, the only one whose words are shown as they are. log: the same meal from GET /food-logs. uncounted: the foods the day's total leaves out. */
export function MealItemCard({ meal, log, supportive, day, tz, uncounted = [], remove }: {
  meal: DayMeal; log: LogMeal | undefined; supportive: boolean; day: string; tz: string; uncounted?: string[]; remove: (id: string) => Promise<string | null>;
}) {
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const told = meal.foods.length === 0; // told to the coach in chat: words, no foods
  const name = slotName(meal.meal_slot);

  /** Beside the amount: where it comes from. It is drawn from data-how, so the row's own text stays the name and the amount. */
  const how = (f: DayMeal["foods"][number]) =>
    uncounted.includes(f.ref) ? "not counted" : f.quantity === null ? undefined : f.quantity_provenance === "user_fact" ? "you set" : "assumed";

  async function yes() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(await remove(meal.ref));
    sending.current = false;
    setBusy(false);
    setAsking(false);
  }

  return (
    <article className={css.meal} aria-label={name}>
      <div className={css.top}>
        <h3>{name}</h3>
        <time dateTime={meal.eaten_at}>{clock(meal.eaten_at, tz)}</time>
      </div>
      {told ? (
        <p className={css.note}>Told the coach: {meal.text ? `“${meal.text}”` : "a meal"}</p>
      ) : (
        <ul className={css.foods}>
          {meal.foods.map((f) => (
            <li key={f.ref}>
              <span>{f.name}</span>
              <span data-how={how(f)}>{f.quantity === null ? "no amount given" : f.quantity_provenance === "user_fact" ? <Fact>{amountText(f)}</Fact> : <Assumed>{amountText(f)}</Assumed>}</span>
            </li>
          ))}
        </ul>
      )}
      {[...new Set(dietNotes(log, meal.foods))].map((n) => (
        <div key={n} className={css.diet}><Info>{n}</Info></div>
      ))}
      {log?.notes && <p className={css.note}>{supportive ? "You added a note." : `Your note: ${log.notes}`}</p>}
      {error && <p className={css.error} role="alert">{error}</p>}
      {asking ? (
        <div key="asking" className={css.does} role="group" aria-label={`Delete this ${name.toLowerCase()}?`}>
          <p>Delete this meal?</p>
          {/* "Keep it" comes first, where Delete was, and both are new buttons: a double tap or a second Enter deletes nothing */}
          <button key="keep" className="quiet" onClick={() => setAsking(false)} disabled={busy}>Keep it</button>
          <button key="yes" onClick={() => void yes()} disabled={busy}>Yes, delete</button>
        </div>
      ) : (
        <div key="does" className={css.does}>
          {log && <Link className={css.edit} href={`/food/log?day=${day}&edit=${meal.ref}`}>{told ? "List its foods" : "Edit"}</Link>}
          <button className="quiet" onClick={() => { setError(null); setAsking(true); }}>Delete</button>
        </div>
      )}
    </article>
  );
}
