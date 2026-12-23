"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback } from "react";
import { MealForm } from "../../../components/MealForm";
import { Shell } from "../../../components/Shell";
import { day, findFoods, foodLogs, savedMeals, timezone } from "../../../lib/api";
import { chosenDay, foodHref } from "../../../lib/day";
import { type Draft, editDraft, isSupportive, newDraft } from "../../../lib/meal";
import { hiddenFoods, savedItems } from "../../../lib/saved";
import { useServer } from "../../../lib/useServer";

type Start = { date: string; today: string; units: string[]; limits: Awaited<ReturnType<typeof findFoods>>["limits"]; draft: Draft | null; hidden: number; chatText: string | null };

async function readStart(token: string, asked: string | null, edit: string | null, saved: string | null): Promise<Start> {
  const [{ foods, custom_units: units, limits }, now, tz] = await Promise.all([findFoods(token, ""), day(token), timezone(token)]);
  const date = !edit && saved ? now.date : chosenDay(asked, now.date); // a saved meal is logged on today only
  const start = { date, today: now.date, units, limits, hidden: 0, chatText: null };
  if (!edit && saved) {
    const from = (await savedMeals(token)).find((m) => m.id === saved);
    if (!from) return { ...start, draft: null };
    return { ...start, hidden: hiddenFoods(from), draft: { ...newDraft(date, now.date, tz), items: savedItems(from, foods), saved_meal_id: from.id } };
  }
  if (!edit) return { ...start, draft: newDraft(date, now.date, tz) };
  const [that, logs] = await Promise.all([date === now.date ? now : day(token, date), foodLogs(token, date)]);
  const shown = that.meals.find((m) => m.ref === edit);
  const log = logs.find((l) => l.id === edit);
  if (!shown || !log) return { ...start, draft: null };
  return { ...start, draft: editDraft(log, shown.foods, foods, isSupportive(that), tz), chatText: log.items.length ? null : (shown.text ?? "a meal") };
}

function LogMealPage() {
  const query = useSearchParams();
  const [asked, edit, saved] = [query.get("day"), query.get("edit"), query.get("saved")];
  const page = useServer(useCallback((token: string) => readStart(token, asked, edit, saved), [asked, edit, saved]), { once: true });
  const { data } = page;
  return (
    <Shell title={edit ? "Edit meal" : "Log a meal"} day={data?.date} lead="For " here="/food" page={page}>
      {data && (data.draft ? (
        <MealForm start={data.draft} units={data.units} limits={data.limits} chatText={data.chatText} hidden={data.hidden} ended={page.ended} />
      ) : !edit ? (
        <>
          <p>This saved meal isn&apos;t in your list any more. It may have been changed or removed.</p>
          <p><Link href="/food/saved">Back to saved meals</Link></p>
        </>
      ) : (
        <>
          <p>This meal isn&apos;t in this day&apos;s list any more. It may have been changed or deleted.</p>
          <p><Link href={foodHref(data.date, data.today)}>Back to Food</Link></p>
        </>
      ))}
    </Shell>
  );
}

export default function Page() {
  return <Suspense><LogMealPage /></Suspense>;
}
