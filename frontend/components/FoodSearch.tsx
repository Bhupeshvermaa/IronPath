"use client";

import { useEffect, useState } from "react";
import { findFoods } from "../lib/api";
import { type DraftItem, fromTable, typedFood } from "../lib/meal";
import { readSession } from "../lib/session";
import type { FoundFood } from "../lib/types";
import form from "./MealForm.module.css";
import css from "./MealRows.module.css";

const WAIT_MS = 200;
const NAME_MAX = 80;

/** Finds a food by its English or Hinglish name. The server does the matching, so every client finds the same foods. A whole meal typed at once gives each food in it.
 * totals: false in supportive mode. */
export function FoodSearch({ add, failed, totals }: { totals: boolean; add: (item: DraftItem) => void; failed: (e: unknown, token: string) => boolean }) {
  const [q, setQ] = useState("");
  const [all, setAll] = useState(false); // the whole food list is open
  const [found, setFound] = useState<{ q: string; several: boolean; foods: FoundFood[] | null } | null>(null); // foods null: the search failed
  const [added, setAdded] = useState<FoundFood[]>([]); // picked from what is on screen now
  const typed = q.trim().replace(/\s+/g, " ");
  const on = typed !== "" || all;

  useEffect(() => {
    setAdded([]);
    if (!on) return setFound(null);
    let old = false;
    const timer = setTimeout(async () => {
      const token = readSession()?.token ?? "";
      try {
        const { foods, several } = await findFoods(token, typed.slice(0, 60));
        if (!old) setFound({ q: typed, several: several === true, foods });
      } catch (e) {
        if (!old && !failed(e, token)) setFound({ q: typed, several: false, foods: null });
      }
    }, typed ? WAIT_MS : 0);
    return () => {
      old = true; // a slow answer never replaces a newer one
      clearTimeout(timer);
    };
  }, [typed, on, failed]);

  const now = found?.q === typed ? found : null;
  const many = !typed || now?.several === true; // more than one may be picked, so the list stays
  // From a meal typed at once each food is offered once; from the whole list any can be added again.
  const left = now?.foods?.filter((f) => !typed || !added.includes(f)) ?? [];
  const pick = (f: FoundFood) => {
    add(fromTable(f));
    if (many && !(typed && left.length === 1)) setAdded((a) => [...a, f]);
    else setQ("");
  };
  const said = !now ? "Searching…" : now.foods === null ? "We couldn't search just now." : now.foods.length === 0 ? "Not in our food list."
    : added.length ? `Added: ${added.at(-1)!.name}.` : typed && many ? "Tap each food you ate." : "";
  return (
    <div className={css.find}>
      <label htmlFor="food">Find a food</label>
      <input id="food" type="search" autoComplete="off" maxLength={NAME_MAX} placeholder="roti, dal, paneer, chole…" value={q}
        onChange={(e) => { setQ(e.target.value); setAll(false); }} onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }} />
      {!typed && <button type="button" className="quiet" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Close the list" : "Show all foods"}</button>}
      {on && (
        <>
          {left.length > 0 && (
            <ul className={form.found} aria-label="Foods found">
              {left.map((f) => (
                <li key={f.id}><button type="button" className="quiet" onClick={() => pick(f)}>{f.name}</button></li>
              ))}
            </ul>
          )}
          <p className={form.hint} role="status">{said}</p>
        </>
      )}
      {typed && (
        <>
          <button type="button" className="quiet" onClick={() => { add(typedFood(typed)); setQ(""); }}>Add “{typed}” as typed</button>
          {totals && <p className={form.hint}>A typed food is saved, but it isn&apos;t in your totals.</p>}
        </>
      )}
    </div>
  );
}
