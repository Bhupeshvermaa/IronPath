"use client";

import Link from "next/link";
import { useEffect } from "react";
import { CoachNoteCard } from "../components/CoachNoteCard";
import { FoodCard } from "../components/FoodCard";
import { ProgressCard } from "../components/ProgressCard";
import { ReadinessCard } from "../components/ReadinessCard";
import { SafetyBanner } from "../components/SafetyBanner";
import { Shell } from "../components/Shell";
import { TodayCard } from "../components/TodayCard";
import { dashboard } from "../lib/api";
import { heardOfPause } from "../lib/copy";
import { readSession } from "../lib/session";
import { useNews } from "../lib/useQueue";
import { useServer } from "../lib/useServer";
import { readDay, savedDay } from "../lib/workoutDay";
import css from "./page.module.css";

export default function TodayPage() {
  const page = useServer(dashboard);
  const { data } = page;
  useNews(page);
  useEffect(() => {
    if (!data) return;
    const { blocked } = data.cards.today;
    if (blocked) heardOfPause(blocked); // at once: the request below may get no answer
    const token = readSession()?.token;
    if (token) readDay(token).catch(() => {}); // saves today's workout, so it opens later without signal
  }, [data]);
  return (
    <Shell title="Today" day={data?.local_date} here="/" page={page}
      top={page.problem && savedDay() && <Link className={css.log} href="/workout">Open workout</Link>}>
      {data && (
        <div className={css.cards}>
          {data.cards.safety && <SafetyBanner safety={data.cards.safety} />}
          <ReadinessCard readiness={data.cards.readiness} />
          <TodayCard today={data.cards.today} href="/workout" raised />
          <CoachNoteCard coach={data.cards.coach_note} />
          {data.setup_done !== false && <FoodCard food={data.cards.food} href="/food" log={`/food/log?day=${data.local_date}`} />}
          <ProgressCard progress={data.cards.progress} today={data.local_date} />
          <Link className={css.log} href="/log">Log sleep, energy or weight</Link>
        </div>
      )}
    </Shell>
  );
}
