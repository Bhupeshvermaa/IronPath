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

/** Finds a food by its English or Hinglish name. The server does the matching, so every client finds the same foods. totals: false in supportive mode. */
export function FoodSearch({ add, failed, totals }: { totals: boolean; add: (item: DraftItem) => void; failed: (e: unknown, token: string) => boolean }) {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<{ q: string; foods: FoundFood[] | null } | null>(null); // foods null: the search failed
  const typed = q.trim().replace(/\s+/g, " ");

  useEffect(() => {
    if (!typed) return setFound(null);
    let old = false;
    const timer = setTimeout(async () => {
      const token = readSession()?.token ?? "";
      try {
        const { foods } = await findFoods(token, typed.slice(0, 60));
        if (!old) setFound({ q: typed, foods });
      } catch (e) {
        if (!old && !failed(e, token)) setFound({ q: typed, foods: null });
      }
    }, WAIT_MS);
    return () => {
      old = true; // a slow answer never replaces a newer one
      clearTimeout(timer);
    };
  }, [typed, failed]);

  const pick = (item: DraftItem) => {
    add(item);
    setQ("");
  };
  const now = found?.q === typed ? found : null;
  return (
    <div className={css.find}>
      <label htmlFor="food">Find a food</label>
      <input id="food" type="search" autoComplete="off" maxLength={NAME_MAX} placeholder="roti, dal, paneer, chole…" value={q}
        onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }} />
      {typed && (
        <>
          {now?.foods && now.foods.length > 0 && (
            <ul className={form.found} aria-label="Foods found">
              {now.foods.map((f) => (
                <li key={f.id}><button type="button" className="quiet" onClick={() => pick(fromTable(f))}>{f.name}</button></li>
              ))}
            </ul>
          )}
          <p className={form.hint} role="status">
            {!now ? "Searching…" : now.foods === null ? "We couldn't search just now." : now.foods.length === 0 ? "Not in our food list." : ""}
          </p>
          <button type="button" className="quiet" onClick={() => pick(typedFood(typed))}>Add “{typed}” as typed</button>
          {totals && <p className={form.hint}>A typed food is saved, but it isn&apos;t in your totals.</p>}
        </>
      )}
    </div>
  );
}
