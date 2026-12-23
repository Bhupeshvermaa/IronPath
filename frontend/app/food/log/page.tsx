"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback } from "react";
import { MealForm } from "../../../components/MealForm";
import { Shell } from "../../../components/Shell";
import { day, findFoods, foodLogs, timezone } from "../../../lib/api";
import { chosenDay, foodHref } from "../../../lib/day";
import { type Draft, editDraft, isSupportive, newDraft } from "../../../lib/meal";
import { useServer } from "../../../lib/useServer";

type Start = { date: string; today: string; units: string[]; limits: Awaited<ReturnType<typeof findFoods>>["limits"]; draft: Draft | null; chatText: string | null };

async function readStart(token: string, asked: string | null, edit: string | null): Promise<Start> {
  const [{ foods, custom_units: units, limits }, now, tz] = await Promise.all([findFoods(token, ""), day(token), timezone(token)]);
  const date = chosenDay(asked, now.date);
  const start = { date, today: now.date, units, limits, chatText: null };
  if (!edit) return { ...start, draft: newDraft(date, now.date, tz) };
  const [that, logs] = await Promise.all([date === now.date ? now : day(token, date), foodLogs(token, date)]);
  const shown = that.meals.find((m) => m.ref === edit);
  const log = logs.find((l) => l.id === edit);
  if (!shown || !log) return { ...start, draft: null };
  return { ...start, draft: editDraft(log, shown.foods, foods, isSupportive(that), tz), chatText: log.items.length ? null : (shown.text ?? "a meal") };
}

function LogMealPage() {
  const query = useSearchParams();
  const [asked, edit] = [query.get("day"), query.get("edit")];
  const page = useServer(useCallback((token: string) => readStart(token, asked, edit), [asked, edit]), { once: true });
  const { data } = page;
  return (
    <Shell title={edit ? "Edit meal" : "Log a meal"} day={data?.date} lead="For " here="/food" page={page}>
      {data && (data.draft ? (
        <MealForm start={data.draft} units={data.units} limits={data.limits} chatText={data.chatText} ended={page.ended} />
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
