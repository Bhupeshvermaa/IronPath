import { shortDay } from "../lib/day";
import type { Progress } from "../lib/types";
import css from "./card.module.css";
import { UpdateNeeded } from "./UpdateNeeded";

const TITLE = "Progress";
const SERIES: Record<string, { name: string; reading: string }> = {
  morning_fasted: { name: "Morning weight", reading: "morning" },
  post_workout: { name: "Post-workout weight", reading: "post-workout" },
};
const KIND: Record<string, string> = { morning_fasted: "morning, ", post_workout: "post-workout, ", evening: "evening, ", unspecified: "" };
const count = (n: number, what: string) => `${n} ${what}${n === 1 ? "" : "s"}`;

/** The weight trend in words, or null for a state this version does not know. Falling or rising is never called good or bad. */
function weightLines(w: Progress["weight"], today: string): { main: string; line: string | null } | null {
  if (w.state === "no_readings") return { main: "No recent morning or post-workout weigh-ins", line: null };
  const series = w.series !== null && Object.hasOwn(SERIES, w.series) ? SERIES[w.series] : null;
  if (!series || w.readings === null) return null;
  if (w.state === "insufficient_data" && w.days_covered !== null && w.readings_needed !== null && w.days_needed !== null) {
    return {
      main: "Not enough weigh-ins for a trend yet",
      line: `${count(w.readings, `${series.reading} reading`)} over ${count(w.days_covered, "day")}. A trend needs at least ${w.readings_needed} over at least ${w.days_needed} days.`,
    };
  }
  if (w.state !== "ok" || w.trend === null || w.trend.unit !== "%/week") return null;
  const size = Math.abs(w.trend.value).toFixed(1);
  return {
    main: size === "0.0" ? "About level" : `${w.trend.value < 0 ? "Falling" : "Rising"} about ${size}% a week`,
    line: `${series.name}, ${count(w.readings, "reading")}, latest ${shortDay(w.trend.as_of, today)}`,
  };
}

export function ProgressCard({ progress, today }: { progress?: Progress; today: string }) {
  if (!progress?.weight) return <UpdateNeeded title={TITLE} />;
  const { weight, waist } = progress;
  const girth = waist && `Waist ${waist.value.toLocaleString("en-IN")} ${waist.unit}, ${shortDay(waist.as_of, today)}`;
  // First, and on its own: in supportive mode nothing about weight is ever looked at.
  if (weight.state === "withheld") {
    return girth ? (
      <section className={`${css.card} ${css.titled}`} aria-label={TITLE}>
        <h2>{TITLE}</h2>
        <p className={css.main}>{girth}</p>
      </section>
    ) : null;
  }
  const last = weight.latest;
  const known = last && last.unit === "kg" && Object.hasOwn(KIND, last.series);
  const said = weightLines(weight, today);
  if (!said) return <UpdateNeeded title={TITLE} />;
  return (
    <section className={`${css.card} ${css.titled}`} aria-label={TITLE}>
      <h2>{TITLE}</h2>
      <p className={css.main}>{said.main}</p>
      {said.line && <p className={css.line}>{said.line}</p>}
      {known && <p className={css.line}>Latest: {last.value.toLocaleString("en-IN")} kg, {KIND[last.series]}{shortDay(last.as_of, today)}</p>}
      {girth && <p className={css.line}>{girth}</p>}
    </section>
  );
}
