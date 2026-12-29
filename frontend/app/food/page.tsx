"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback } from "react";
import { CopyPanel, CopyResult } from "../../components/CopyMeal";
import { DayNav } from "../../components/DayNav";
import { Eaten } from "../../components/Eaten";
import { MealItemCard } from "../../components/MealList";
import { NotCounted } from "../../components/NotCounted";
import { SetupFirst } from "../../components/SetupFirst";
import { Shell } from "../../components/Shell";
import { ApiError, day, deleteMeal, foodLogs, foodUser } from "../../lib/api";
import { chosenDay } from "../../lib/day";
import { isSupportive } from "../../lib/meal";
import { readSession } from "../../lib/session";
import { useCopy } from "../../lib/useCopy";
import { useNews } from "../../lib/useQueue";
import { useServer } from "../../lib/useServer";
import css from "./page.module.css";

/** The server says which day is today; only then is it known whether the day asked for can be shown. */
async function readFood(token: string, asked: string | null) {
  const [now, { tz, held }] = await Promise.all([day(token), foodUser(token)]);
  const date = chosenDay(asked, now.date);
  const [shown, logs] = await Promise.all([date === now.date ? now : day(token, date), foodLogs(token, date)]);
  return { today: now.date, tz, held, shown, logs };
}

function FoodPage() {
  const asked = useSearchParams().get("day");
  const page = useServer(useCallback((token: string) => readFood(token, asked), [asked]));
  useNews(page);
  const copy = useCopy(page);
  const { data } = page;
  const uncounted = data && "uncounted" in data.shown ? data.shown.uncounted : [];
  const past = data !== null && data.shown.date !== data.today;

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
    <Shell title="Food" here="/food" page={page} action={data && !data.held && <Link className={css.add} href={`/food/log?day=${data.shown.date}`}>Log a meal</Link>}
      top={<CopyResult copy={copy} words={data !== null && !isSupportive(data.shown)} />}>
      {data && (data.held ? <SetupFirst name="Food" /> : (
        <div className={css.all}>
          <DayNav day={data.shown.date} today={data.today} />
          <Eaten day={data.shown} past={past} />
          {uncounted.length > 0 && <NotCounted list={uncounted} day={data.shown.date} canEdit={(meal) => data.logs.some((l) => l.id === meal)} />}
          {(!past || data.shown.meals.length > 0 || isSupportive(data.shown)) && <h2 className={css.title}>{past ? "Meals that day" : "Meals"}</h2>}
          {!past && (
            <div className={css.hooks}>
              <CopyPanel copy={copy} today={data.today} tz={data.tz} meals={data.shown.meals} />
              <Link className={css.saved} href="/food/saved">Saved meals</Link>
            </div>
          )}
          {/* On a day with figures the server's own note says this above */}
          {isSupportive(data.shown) && data.shown.meals.length === 0 && <p className={css.empty}>Nothing is logged for this day yet.</p>}
          {data.shown.meals.map((m) => (
            <MealItemCard key={m.ref} meal={m} log={data.logs.find((l) => l.id === m.ref)} supportive={isSupportive(data.shown)}
              day={data.shown.date} tz={data.tz} uncounted={uncounted.map((u) => u.ref)} remove={remove} />
          ))}
        </div>
      ))}
    </Shell>
  );
}

export default function Page() {
  return <Suspense><FoodPage /></Suspense>;
}
