"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { FoodCard } from "../components/FoodCard";
import { SafetyBanner } from "../components/SafetyBanner";
import { TodayCard } from "../components/TodayCard";
import { ApiError, dashboard, logout, UnreadableAnswer } from "../lib/api";
import { clearSession, leaveNotice, onSessionChange, readSession } from "../lib/session";
import type { Dashboard } from "../lib/types";
import css from "./page.module.css";

const NO_ANSWER = "We couldn't reach Iron Path. Check your connection and try again.";
const UNREADABLE = "This version of the app can't read the answer. Reload the page to get the newest one.";
const day = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-IN", { timeZone: "UTC", weekday: "long", day: "numeric", month: "long" });

export default function TodayPage() {
  const router = useRouter();
  const [data, setData] = useState<Dashboard | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [leaving, setLeaving] = useState(false);
  const latest = useRef(0); // only the newest load may change the page

  const load = useCallback(async () => {
    const mine = ++latest.current;
    const session = readSession();
    if (!session) {
      setData(null);
      router.replace("/signin");
      return;
    }
    try {
      const got = await dashboard(session.token);
      if (mine !== latest.current) return;
      setData(got);
      setProblem(null);
    } catch (e) {
      if (mine !== latest.current) return;
      setData(null); // old figures are never left on screen as if they were today's
      if (e instanceof ApiError && e.status === 401) {
        clearSession(session.token);
        leaveNotice("You've been signed out. Please sign in again.");
        router.replace("/signin");
      } else setProblem(e instanceof UnreadableAnswer ? UNREADABLE : NO_ANSWER);
    }
  }, [router]);

  useEffect(() => {
    void load();
    const seen = () => {
      if (document.visibilityState === "visible") void load();
    };
    document.addEventListener("visibilitychange", seen); // coming back later, or on another day
    const stop = onSessionChange(() => {
      setData(null); // another tab signed out, or someone else in
      void load();
    });
    return () => {
      latest.current++;
      document.removeEventListener("visibilitychange", seen);
      stop();
    };
  }, [load]);

  async function signOut() {
    setLeaving(true);
    latest.current++;
    const token = readSession()?.token;
    try {
      if (token) await logout(token);
    } catch {
      leaveNotice("You're signed out on this device, but we couldn't reach the server to end the sign-in there.");
    }
    clearSession();
    setData(null);
    router.replace("/signin");
  }

  return (
    <main>
      <header className={css.head}>
        <div>
          <h1>Today</h1>
          {data && <p>{day(data.local_date)}</p>}
        </div>
        <button className="quiet" onClick={signOut} disabled={leaving}>Sign out</button>
      </header>
      {data ? (
        <div className={css.cards}>
          {data.cards.safety && <SafetyBanner safety={data.cards.safety} />}
          <TodayCard today={data.cards.today} />
          <FoodCard food={data.cards.food} />
        </div>
      ) : problem ? (
        <div className={css.problem} role="alert">
          <p>{problem}</p>
          <button onClick={() => { setProblem(null); void load(); }}>Try again</button>
        </div>
      ) : (
        <p role="status">Loading your day…</p>
      )}
    </main>
  );
}
