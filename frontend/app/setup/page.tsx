"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { GoalForm } from "../../components/GoalForm";
import { Shell } from "../../components/Shell";
import { UpdateNeeded } from "../../components/UpdateNeeded";
import card from "../../components/card.module.css";
import { ApiError, profile, saveGoal } from "../../lib/api";
import { readSession } from "../../lib/session";
import { dateWords, type Goal, GOALS, isKnownGoal, type Profile, SUCCESS } from "../../lib/setup";
import { useServer } from "../../lib/useServer";
import css from "./page.module.css";

/** Setting up the plan, one step at a time (spec §3 Screen 1). Only the first of the five is here so far. */
export default function SetupPage() {
  const page = useServer(profile, { once: true });
  const { data } = page;
  return (
    <Shell title="Set up your plan" here="/setup" page={page}>
      {/* A new sign-in, or steps finished meanwhile, starts it again from what the server has. */}
      {data && <GoalStep key={String(isFinished(data))} first={data} ended={page.ended} reload={page.load} />}
    </Shell>
  );
}

const isFinished = (p: Profile) => p.onboarding_stage >= p.onboarding_stages;

function whyNot({ status, detail }: ApiError): string {
  if (status === 0 || status >= 500) return "We got no answer, so we can't tell whether this was saved. Save it again: that never saves it twice.";
  if (status === 422 && detail.includes("target date")) return "The date must be after today. Pick a later one, or clear it.";
  if (status === 409) return "Your answers were changed somewhere else at the same moment. Please save again.";
  return "This couldn't be saved. Please check your answers and try again.";
}

function GoalStep({ first, ended, reload }: { first: Profile; ended: (e: unknown, token: string) => boolean; reload: () => Promise<void> }) {
  const [now, setNow] = useState(first); // what the server has
  const [changing, setChanging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false);
  const { goal } = now;

  async function save(wanted: Goal) {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    const token = readSession()?.token ?? "";
    try {
      setNow(await saveGoal(token, wanted));
      setChanging(false);
    } catch (e) {
      const why = e instanceof ApiError ? e : new ApiError(0);
      if (why.status === 409 && why.detail.includes("finished")) await reload();
      else if (!ended(e, token)) setError(whyNot(why));
    }
    sending.current = false;
    setBusy(false);
  }

  if (goal && !isKnownGoal(goal)) return <UpdateNeeded title="Your goal" />;
  if (isFinished(now)) {
    return (
      <div className={css.step}>
        <p role="status">You&apos;ve answered all {now.onboarding_stages} steps. The coach can change your goal now.</p>
        {goal && <Saved goal={goal} />}
        <Link className={card.open} href="/coach">Open the coach</Link>
      </div>
    );
  }
  return (
    <div className={css.step}>
      <h2>Step 1 of {now.onboarding_stages}: Your goal</h2>
      {goal && !changing ? (
        <>
          <Saved goal={goal} />
          <div><button type="button" className="quiet" onClick={() => setChanging(true)}>Change</button></div>
          <p role="status">Your goal is saved. The next step isn&apos;t in the app yet.</p>
        </>
      ) : (
        <GoalForm goal={goal} error={error} busy={busy} save={(g) => void save(g)}
          cancel={goal ? () => { setChanging(false); setError(null); } : undefined} />
      )}
    </div>
  );
}

function Saved({ goal }: { goal: Goal }) {
  const list = (keys: string[], said: Record<string, string>) => keys.map((k) => said[k]).join(", ");
  return (
    <section className={card.card} aria-label="Your goal">
      <h2>Your goal</h2>
      <p className={card.main}>{GOALS[goal.primary_goal]}</p>
      {goal.secondary_goals.length > 0 && <p className={card.line}>Also: {list(goal.secondary_goals, GOALS)}</p>}
      {goal.success.length > 0 && <p className={card.line}>Success: {list(goal.success, SUCCESS)}</p>}
      {goal.target_date && <p className={card.line}>Working towards: {dateWords(goal.target_date)}</p>}
    </section>
  );
}
