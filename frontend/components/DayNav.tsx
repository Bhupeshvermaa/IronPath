import Link from "next/link";
import { DAYS_BACK, dayHref, dayName, longDay, shiftDay } from "../lib/day";
import css from "./DayNav.module.css";

/** The day on screen, and the way to the days beside it: today and the 6 days before it. */
export function DayNav({ day, today, page = "/food" }: { day: string; today: string; page?: string }) {
  const name = dayName(day, today);
  return (
    <nav className={css.days} aria-label="Days">
      {day > shiftDay(today, -DAYS_BACK) ? <Link href={dayHref(page, shiftDay(day, -1), today)} aria-label="Previous day">Previous</Link> : <i />}
      <div>
        {name && <strong>{name}</strong>}
        <span>{longDay(day)}</span>
      </div>
      {day < today ? <Link href={dayHref(page, shiftDay(day, 1), today)} aria-label="Next day">Next</Link> : <i />}
    </nav>
  );
}
