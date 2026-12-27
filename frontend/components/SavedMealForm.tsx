"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useState } from "react";
import type { DraftItem } from "../lib/meal";
import { NAME_MAX, savedItems, savedProblem, savedRequest } from "../lib/saved";
import type { FoodSearch as Foods, SavedMeal } from "../lib/types";
import { UNSURE_SAVED, useSaved } from "../lib/useSaved";
import { FoodSearch } from "./FoodSearch";
import form from "./MealForm.module.css";
import { MealItems } from "./MealItems";
import css from "./MealRows.module.css";
import { NoteMessage } from "./NoteMessage";

/** Changing a saved meal: its name and foods only. Meals already logged from it stay as they are. */
export function SavedMealForm({ meal, table, supportive, ended }: { supportive: boolean; meal: SavedMeal; table: Foods; ended: (e: unknown, token: string) => boolean }) {
  const router = useRouter();
  const [name, setName] = useState(meal.name);
  const [items, setItems] = useState(() => savedItems(meal, table.foods));
  const [checked, setChecked] = useState(false);
  const saving = useSaved(ended, () => {});
  const { busy, error, unsure, done } = saving;
  const add = useCallback((item: DraftItem) => setItems((all) => [...all, item]), []);

  function submit(e: FormEvent) {
    e.preventDefault();
    if (unsure) return void saving.send(unsure);
    setChecked(true);
    const wrong = savedProblem(name, items, table.limits);
    if (wrong) return saving.fail(wrong);
    void saving.send(savedRequest(name, items, meal.id));
  }

  if (done) {
    return (
      <div className={form.said}>
        <p role="status">Your changes are saved.</p>
        {done.note_effect && <NoteMessage effect={done.note_effect} />}
        <button onClick={() => router.push("/food/saved")}>OK</button>
      </div>
    );
  }
  return (
    <div className={css.all}>
      <form id="saved" onSubmit={submit} noValidate>
        <fieldset className={form.form} disabled={busy || unsure !== null}>
          <div className={form.field}>
            <label htmlFor="saved-name">Name for this meal</label>
            <input id="saved-name" autoComplete="off" maxLength={NAME_MAX} value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <FoodSearch add={add} failed={ended} totals={!supportive} />
          <MealItems items={items} units={table.custom_units} limits={table.limits} checked={checked} totals={!supportive} set={setItems} />
        </fieldset>
      </form>
      <div className={css.foot}>
        {(unsure || error) && <p className={form.error} role="alert">{unsure ? UNSURE_SAVED : error}</p>}
        <div><button type="submit" form="saved" className={css.main} disabled={busy}>{busy ? "Saving…" : unsure ? "Try again" : "Save changes"}</button></div>
        {unsure && <Link href="/food/saved">Go back and check</Link>}
      </div>
    </div>
  );
}
