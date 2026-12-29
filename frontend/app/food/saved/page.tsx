"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback } from "react";
import { SavedMealForm } from "../../../components/SavedMealForm";
import { SavedMealCard } from "../../../components/SavedMeals";
import css from "../../../components/SavedMeals.module.css";
import { SetupFirst } from "../../../components/SetupFirst";
import { Shell } from "../../../components/Shell";
import { ApiError, day, deleteSaved, findFoods, foodUser, savedMeals } from "../../../lib/api";
import { isSupportive } from "../../../lib/meal";
import { hiddenFoods, nameHidden } from "../../../lib/saved";
import { readSession } from "../../../lib/session";
import { useNews } from "../../../lib/useQueue";
import { useServer } from "../../../lib/useServer";

async function readList(token: string) {
  const [meals, now, { tz, held }] = await Promise.all([savedMeals(token), day(token), foodUser(token)]);
  return { meals, today: now.date, supportive: isSupportive(now), tz, held };
}

function SavedList() {
  const page = useServer(readList);
  useNews(page);
  const { data } = page;

  /** Null when it is gone, also when it already was; else what to say. */
  async function remove(id: string): Promise<string | null> {
    const token = readSession()?.token;
    if (token) {
      try {
        await deleteSaved(token, id);
      } catch (e) {
        if (page.ended(e, token)) return null;
        if (!(e instanceof ApiError && e.status === 404)) return "We couldn't remove this saved meal. Check your connection and try again.";
      }
    }
    await page.load();
    return null;
  }

  return (
    <Shell title="Saved meals" back="/food" here="/food" page={page}>
      {data && (data.held ? <SetupFirst name="Food" /> : (
        <div className={css.all}>
          {data.meals.length > 0
            ? <p className={css.note}>Most recently used first. Pick one to log it today.</p>
            : <p>You have no saved meals yet. When you log a meal, choose “Save as a meal” to keep it here.</p>}
          {data.meals.map((m) => <SavedMealCard key={m.id} meal={m} today={data.today} tz={data.tz} supportive={data.supportive} remove={remove} />)}
        </div>
      ))}
    </Shell>
  );
}

function EditSaved({ id }: { id: string }) {
  const page = useServer(useCallback(async (token: string) => {
    const [meals, table, now, { held }] = await Promise.all([savedMeals(token), findFoods(token, ""), day(token), foodUser(token)]);
    return { meal: meals.find((m) => m.id === id) ?? null, table, held, supportive: isSupportive(now) };
  }, [id]), { once: true });
  const { data } = page;
  const why = data && (!data.meal ? "This saved meal isn't in your list any more. It may have been changed or removed."
    : nameHidden(data.meal) || hiddenFoods(data.meal) ? "A name in this saved meal is hidden right now, so it can't be edited." : null);
  return (
    <Shell title="Edit saved meal" back="/food/saved" here="/food" page={page}>
      {data && (data.held ? <SetupFirst name="Food" /> : why || !data.meal ? (
        <div className={css.all}>
          <p>{why}</p>
          <p><Link href="/food/saved">Back to saved meals</Link></p>
        </div>
      ) : <SavedMealForm meal={data.meal} table={data.table} supportive={data.supportive} ended={page.ended} />)}
    </Shell>
  );
}

function SavedPage() {
  const edit = useSearchParams().get("edit");
  return edit ? <EditSaved key={edit} id={edit} /> : <SavedList />;
}

export default function Page() {
  return <Suspense><SavedPage /></Suspense>;
}
