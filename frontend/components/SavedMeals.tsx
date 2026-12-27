"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { amountText } from "../lib/meal";
import { foodHidden, hiddenFoods, lastUsed, nameHidden } from "../lib/saved";
import type { SavedItem, SavedMeal } from "../lib/types";
import { Assumed, Fact } from "./Provenance";
import css from "./SavedMeals.module.css";

function Amount({ item, supportive }: { item: SavedItem; supportive: boolean }) {
  const text = amountText({ ...item, quantity_provenance: item.amount_is === "yours" ? "user_fact" : "estimate" });
  // Supportive mode shows no totals, so nothing is said about being in them
  const how = [item.amount_is === "assumed" && "assumed", item.custom && !supportive && "not counted"].filter(Boolean).join(", ");
  const amount = text && (item.amount_is === "yours" ? <Fact>{text}</Fact> : <Assumed>{text}</Assumed>);
  return <span>{amount ?? (how ? "no amount given," : "no amount given")}{how && <span className={item.amount_is === "assumed" ? css.how : css.note}> {how}</span>}</span>;
}

/** One saved meal. Its names are shown as the server words them, and there is never a figure for calories or macros. */
export function SavedMealCard({ meal, today, tz, supportive, remove }: {
  meal: SavedMeal; today: string; tz: string; supportive: boolean; remove: (id: string) => Promise<string | null>;
}) {
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const name = nameHidden(meal) ? "A saved meal" : meal.name;
  const hidden = nameHidden(meal) || hiddenFoods(meal) > 0;

  async function yes() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(await remove(meal.id));
    sending.current = false;
    setBusy(false);
    setAsking(false);
  }

  return (
    <article className={css.meal} aria-label={name}>
      <div className={css.top}>
        <h2>{name}</h2>
        <span>{lastUsed(meal.last_used_at, today, tz)}</span>
      </div>
      <ul className={css.foods}>
        {meal.items.map((i, n) => (
          <li key={n}><span>{foodHidden(i) ? "A food you added" : i.name}</span><Amount item={i} supportive={supportive} /></li>
        ))}
      </ul>
      {hidden && <p className={css.note}>A name here is hidden right now, so this meal can&apos;t be edited. You can still log or remove it.</p>}
      {error && <p className={css.error} role="alert">{error}</p>}
      {asking ? (
        <div key="asking" className={css.does} role="group" aria-label={`Remove ${name}?`}>
          <p>Remove this saved meal? Meals you logged from it stay.</p>
          {/* "Keep it" comes first and both are new buttons: a double tap or a second Enter removes nothing */}
          <button key="keep" className="quiet" onClick={() => setAsking(false)} disabled={busy}>Keep it</button>
          <button key="yes" onClick={() => void yes()} disabled={busy}>Yes, remove</button>
        </div>
      ) : (
        <div key="does" className={css.does}>
          <Link className={css.log} href={`/food/log?saved=${meal.id}`}>Log this</Link>
          {!hidden && <Link href={`/food/saved?edit=${meal.id}`}>Edit</Link>}
          <button className="quiet" onClick={() => { setError(null); setAsking(true); }}>Remove</button>
        </div>
      )}
    </article>
  );
}
