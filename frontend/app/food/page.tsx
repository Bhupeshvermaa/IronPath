"use client";

import Link from "next/link";
import { FoodCard } from "../../components/FoodCard";
import { MealItemCard } from "../../components/MealList";
import { Shell } from "../../components/Shell";
import { ApiError, day, deleteMeal, foodLogs } from "../../lib/api";
import { cardOf, isSupportive } from "../../lib/meal";
import { readSession } from "../../lib/session";
import { useServer } from "../../lib/useServer";
import css from "./page.module.css";

async function readFood(token: string) {
  const [today, logs] = await Promise.all([day(token), foodLogs(token)]);
  return { today, logs };
}

export default function FoodPage() {
  const page = useServer(readFood);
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
    <Shell title="Food" day={data?.today.date} here="/food" page={page}>
      {data && (
        <div className={css.all}>
          <Link className={css.add} href="/food/log">Log a meal</Link>
          <FoodCard food={cardOf(data.today)} />
          {"uncounted" in data.today && data.today.uncounted.length > 0 && (
            <>
              <h2 id="missed">Not counted</h2>
              <ul className={css.missed} aria-labelledby="missed">
                {data.today.uncounted.map((u) => (
                  <li key={u.ref}>{u.name ?? "A meal"}<span>{u.why}</span></li>
                ))}
              </ul>
            </>
          )}
          {data.today.meals.length > 0 && <h2>Meals</h2>}
          {data.today.meals.map((m) => (
            <MealItemCard key={m.ref} meal={m} log={data.logs.find((l) => l.id === m.ref)} supportive={isSupportive(data.today)} remove={remove} />
          ))}
        </div>
      )}
    </Shell>
  );
}
