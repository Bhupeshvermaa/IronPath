"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useState } from "react";
import type { DraftItem } from "../lib/meal";
import { NAME_MAX, savedItems, savedProblem, savedRequest } from "../lib/saved";
import type { FoodSearch as Foods, SavedMeal } from "../lib/types";
import { UNSURE_SAVED, useSaved } from "../lib/useSaved";
import { FoodSearch } from "./FoodSearch";
import css from "./MealForm.module.css";
import { MealItems } from "./MealItems";
import { NoteMessage } from "./NoteMessage";

/** Changing a saved meal: its name and foods only. Meals already logged from it stay as they are. */
export function SavedMealForm({ meal, table, ended }: { meal: SavedMeal; table: Foods; ended: (e: unknown, token: string) => boolean }) {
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
      <div className={css.said}>
        <p role="status">Your changes are saved.</p>
        {done.note_effect && <NoteMessage effect={done.note_effect} />}
        <button onClick={() => router.push("/food/saved")}>OK</button>
      </div>
    );
  }
  return (
    <form onSubmit={submit} noValidate>
      <fieldset className={css.form} disabled={busy || unsure !== null}>
        <div className={css.field}>
          <label htmlFor="saved-name">Name for this meal</label>
          <input id="saved-name" autoComplete="off" maxLength={NAME_MAX} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <FoodSearch add={add} failed={ended} />
        <MealItems items={items} units={table.custom_units} limits={table.limits} checked={checked} set={setItems} />
      </fieldset>
      <div className={css.form} style={{ marginTop: 20 }}>
        {(unsure || error) && <p className={css.error} role="alert">{unsure ? UNSURE_SAVED : error}</p>}
        <div className={css.does}>
          <button type="submit" disabled={busy}>{busy ? "Saving…" : unsure ? "Try again" : "Save changes"}</button>
          <Link href="/food/saved">{unsure ? "Go back and check" : "Cancel"}</Link>
        </div>
      </div>
    </form>
  );
}
