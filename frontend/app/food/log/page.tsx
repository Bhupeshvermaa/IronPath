"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback } from "react";
import { MealForm } from "../../../components/MealForm";
import { Shell } from "../../../components/Shell";
import { day, findFoods, foodLogs } from "../../../lib/api";
import { type Draft, editDraft, isSupportive, newDraft } from "../../../lib/meal";
import { useServer } from "../../../lib/useServer";

type Start = { units: string[]; limits: Awaited<ReturnType<typeof findFoods>>["limits"]; draft: Draft | null; chatText: string | null };

async function readStart(token: string, edit: string | null): Promise<Start> {
  if (!edit) {
    const { custom_units: units, limits } = await findFoods(token, "");
    return { units, limits, draft: newDraft(), chatText: null };
  }
  const [{ foods, custom_units: units, limits }, today, logs] = await Promise.all([findFoods(token, ""), day(token), foodLogs(token)]);
  const shown = today.meals.find((m) => m.ref === edit);
  const log = logs.find((l) => l.id === edit);
  if (!shown || !log) return { units, limits, draft: null, chatText: null };
  return { units, limits, draft: editDraft(log, shown.foods, foods, isSupportive(today)), chatText: log.items.length ? null : (shown.text ?? "a meal") };
}

function LogMealPage() {
  const edit = useSearchParams().get("edit");
  const page = useServer(useCallback((token: string) => readStart(token, edit), [edit]), { once: true });
  const { data } = page;
  return (
    <Shell title={edit ? "Edit meal" : "Log a meal"} here="/food" page={page}>
      {data && (data.draft ? (
        <MealForm start={data.draft} units={data.units} limits={data.limits} chatText={data.chatText} ended={page.ended} />
      ) : (
        <>
          <p>This meal isn&apos;t in today&apos;s list any more. It may have been changed or deleted.</p>
          <p><Link href="/food">Back to Food</Link></p>
        </>
      ))}
    </Shell>
  );
}

export default function Page() {
  return <Suspense><LogMealPage /></Suspense>;
}
