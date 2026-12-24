"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { CoachNoteCard } from "../components/CoachNoteCard";
import { FoodCard } from "../components/FoodCard";
import { ProgressCard } from "../components/ProgressCard";
import { ReadinessCard } from "../components/ReadinessCard";
import { SafetyBanner } from "../components/SafetyBanner";
import { Shell } from "../components/Shell";
import { TodayCard } from "../components/TodayCard";
import { dashboard } from "../lib/api";
import { useStop } from "../lib/useQueue";
import { useServer } from "../lib/useServer";
import css from "./page.module.css";

export default function TodayPage() {
  const page = useServer(dashboard);
  const { data, load } = page;
  const stop = useStop();
  const had = useRef(stop);
  useEffect(() => {
    if (had.current && !stop) void load(); // the server knows of it now: this page must show its pause
    had.current = stop;
  }); // load is new each time
  return (
    <Shell title="Today" day={data?.local_date} here="/" page={page}>
      {data && (
        <div className={css.cards}>
          {data.cards.safety && <SafetyBanner safety={data.cards.safety} />}
          <ReadinessCard readiness={data.cards.readiness} />
          <TodayCard today={data.cards.today} href="/workout" />
          <CoachNoteCard coach={data.cards.coach_note} />
          <FoodCard food={data.cards.food} href="/food" />
          <ProgressCard progress={data.cards.progress} today={data.local_date} />
          <Link className={css.log} href="/log">Log sleep, energy or weight</Link>
        </div>
      )}
    </Shell>
  );
}
