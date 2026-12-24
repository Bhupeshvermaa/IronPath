"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback } from "react";
import { CopyPanel, CopyResult } from "../../components/CopyMeal";
import { DayNav } from "../../components/DayNav";
import { FoodCard } from "../../components/FoodCard";
import { MealItemCard } from "../../components/MealList";
import { Shell } from "../../components/Shell";
import { ApiError, day, deleteMeal, foodLogs, timezone } from "../../lib/api";
import { chosenDay } from "../../lib/day";
import { cardOf, isSupportive } from "../../lib/meal";
import { readSession } from "../../lib/session";
import { useCopy } from "../../lib/useCopy";
import { useNews } from "../../lib/useQueue";
import { useServer } from "../../lib/useServer";
import css from "./page.module.css";

/** The server says which day is today; only then is it known whether the day asked for can be shown. */
async function readFood(token: string, asked: string | null) {
  const [now, tz] = await Promise.all([day(token), timezone(token)]);
  const date = chosenDay(asked, now.date);
  const [shown, logs] = await Promise.all([date === now.date ? now : day(token, date), foodLogs(token, date)]);
  return { today: now.date, tz, shown, logs };
}

function FoodPage() {
  const asked = useSearchParams().get("day");
  const page = useServer(useCallback((token: string) => readFood(token, asked), [asked]));
  useNews(page);
  const copy = useCopy(page);
  const { data } = page;

  /** Null when it is gone, also when it already was; else what to say. */
  async function remove(id: string): Promise<string | null> {
    const token = readSession()?.token;
    if (token) {
      try {
        await deleteMeal(token, id);
      } catch (e) {
        if (page.ended(e, token)) return null;
        if (!(e instanceof ApiError && e.status === 404)) return "We couldn't delete this meal. Check your connection and try again.";
      }
    }
    await page.load();
    return null;
  }

  return (
    <Shell title="Food" here="/food" page={page}
      top={<CopyResult copy={copy} words={data !== null && !isSupportive(data.shown)} />}>
      {data && (
        <div className={css.all}>
          <DayNav day={data.shown.date} today={data.today} />
          <Link className={css.add} href={`/food/log?day=${data.shown.date}`}>Log a meal</Link>
          <FoodCard food={cardOf(data.shown)} past={data.shown.date !== data.today} />
          {"uncounted" in data.shown && data.shown.uncounted.length > 0 && (
            <>
              <h2 id="missed">Not counted</h2>
              <ul className={css.missed} aria-labelledby="missed">
                {data.shown.uncounted.map((u) => (
                  <li key={u.ref}>{u.name ?? "A meal"}<span>{u.why}</span></li>
                ))}
              </ul>
            </>
          )}
          {data.shown.date === data.today && (
            <>
              <CopyPanel copy={copy} today={data.today} tz={data.tz} meals={data.shown.meals} />
              <Link className={css.saved} href="/food/saved">Saved meals</Link>
            </>
          )}
          {data.shown.meals.length > 0 && <h2>Meals</h2>}
          {data.shown.meals.map((m) => (
            <MealItemCard key={m.ref} meal={m} log={data.logs.find((l) => l.id === m.ref)} supportive={isSupportive(data.shown)}
              day={data.shown.date} tz={data.tz} remove={remove} />
          ))}
        </div>
      )}
    </Shell>
  );
}

export default function Page() {
  return <Suspense><FoodPage /></Suspense>;
}
