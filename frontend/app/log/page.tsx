"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { BodyEntry } from "../../components/BodyEntry";
import { FeelingForm, type Page as FormPage, SleepForm, WeightForm } from "../../components/BodyForms";
import { DayNav } from "../../components/DayNav";
import { Shell } from "../../components/Shell";
import { ApiError, bodyDay, removeAnswer, removeBody } from "../../lib/api";
import { amount, hours, weightName } from "../../lib/body";
import { chosenDay, clock, localAt, shortDay } from "../../lib/day";
import { readSession } from "../../lib/session";
import type { BodyDay, BodyRequest } from "../../lib/types";
import { useServer } from "../../lib/useServer";
import css from "../food/page.module.css";

/** The server says which day is today; only then is it known whether the day asked for can be shown. */
async function readDay(token: string, asked: string | null): Promise<BodyDay> {
  const now = await bodyDay(token);
  const date = chosenDay(asked, now.today);
  return date === now.date ? now : bodyDay(token, date);
}

const CHANGED = "That entry was changed or removed in the meantime. This is what's saved now.";
type What = BodyRequest["what"];
const list = new Intl.ListFormat("en", { type: "conjunction" });

function LogPage() {
  const asked = useSearchParams().get("day");
  // once: coming back to the tab must not clear what is being written, except on a new day (below)
  const page = useServer(useCallback((token: string) => readDay(token, asked), [asked]), { once: true });
  const [editing, setEditing] = useState<string | null>(null);
  const [round, setRound] = useState({ sleep: 0, feeling: 0, weight: 0 }); // a new number is a new, empty form
  const [said, setSaid] = useState<{ asked: string | null; text: string } | null>(null);
  const { data, load } = page;

  // A tab left open overnight would file this morning's sleep under yesterday. The device's clock only asks; the server says the day.
  useEffect(() => {
    if (!data) return;
    const seen = () => {
      if (document.visibilityState === "visible" && localAt(new Date(), data.timezone).day !== data.today) void load();
    };
    document.addEventListener("visibilitychange", seen);
    return () => document.removeEventListener("visibilitychange", seen);
  });

  /** Closes one form and loads the day. The other forms keep what is written in it. */
  const close = (what: What, text: string | null) => {
    setSaid(text === null ? null : { asked, text });
    setEditing(null);
    setRound((r) => ({ ...r, [what]: r[what] + 1 }));
    void page.load();
  };
  const forms = (what: What, day: BodyDay): FormPage => ({
    day, ended: page.ended,
    saved: () => close(what, `Saved for ${shortDay(day.date, day.today)}.`), // names the day: after midnight the page shows the new one
    moved: () => close(what, CHANGED),
    leave: () => close(what, null),
  });

  async function remove(gone: (token: string) => Promise<unknown>): Promise<string | null> {
    const token = readSession()?.token;
    setSaid(null);
    if (token) {
      try {
        await gone(token);
      } catch (e) {
        if (page.ended(e, token)) return null;
        if (!(e instanceof ApiError && e.status === 404)) return "We couldn't remove this. Check your connection and try again.";
      }
    }
    await page.load();
    return null;
  }

  return (
    <Shell title="Sleep and weight" back="/" here="/" page={page} top={said?.asked === asked && <p role="status" className={css.told}>{said.text}</p>}>
      {data && (
        <div className={css.all} key={data.date}>
          <DayNav day={data.date} today={data.today} page="/log" />
          <h2>Sleep</h2>
          {data.sleep.map((n) => (n.id === editing ? (
            <SleepForm key={n.id} page={forms("sleep", data)} old={n} cancel={() => setEditing(null)} />
          ) : (
            <BodyEntry key={n.id} title="Sleep" value={hours(n.hours)} edit={() => setEditing(n.id)} remove={() => remove((t) => removeBody(t, "sleep", n.id))}
              also={n.told_with.length ? `What you told the coach with it about ${list.format(n.told_with)} goes too.` : undefined} />
          )))}
          {data.sleep.length === 0 && <SleepForm key={`new-sleep-${round.sleep}`} page={forms("sleep", data)} />}
          <h2>How you feel</h2>
          <FeelingForm key={`feeling-${round.feeling}`} page={forms("feeling", data)} remove={(id, name) => remove((t) => removeAnswer(t, id, name))} />
          <h2>Weight</h2>
          {data.weights.map((w) => (w.id === editing ? (
            <WeightForm key={w.id} page={forms("weight", data)} old={w} cancel={() => setEditing(null)} />
          ) : (
            <BodyEntry key={w.id} title={weightName(w.series)} value={w.kg === undefined ? "Logged" : `${amount(w.kg)} kg`} at={clock(w.measured_at, data.timezone)}
              edit={() => setEditing(w.id)} remove={() => remove((t) => removeBody(t, "weight", w.id))} />
          )))}
          {!data.weights.some((w) => w.id === editing) && <WeightForm key={`new-weight-${round.weight}`} page={forms("weight", data)} />}
        </div>
      )}
    </Shell>
  );
}

export default function Page() {
  return <Suspense><LogPage /></Suspense>;
}
