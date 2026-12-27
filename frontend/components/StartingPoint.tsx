"use client";

import Link from "next/link";
import { type ReactNode, useRef, useState } from "react";
import { adjustTargets, ApiError, makeWeek, startingPoint, startPlan, workOut } from "../lib/api";
import { longDay } from "../lib/day";
import { asChosen, type Assessment, ASSESSMENT_STATES, canStart, missingWords, type Start, type Targets, TRAINING_STATES } from "../lib/plan";
import { readSession } from "../lib/session";
import type { Range } from "../lib/types";
import { useServer } from "../lib/useServer";
import { ActivityForm } from "./ActivityForm";
import { AdjustForm } from "./AdjustForm";
import card from "./card.module.css";
import { DOCTOR_ENDS, DoctorLink } from "./DoctorLink";
import { PlanWeek } from "./PlanWeek";
import { CoachTag, Estimate } from "./Provenance";
import { whole } from "./RangeBar";
import css from "./StartingPoint.module.css";
import { BLOCKED } from "./TodayCard";
import { UpdateNeeded } from "./UpdateNeeded";

const TITLE = "Your starting point";
const UNSURE = "We got no answer, so we can't tell whether it worked. Try again: nothing is ever done twice.";
const NOT_SAVED = "Something changed since you opened this page, so your figures were not saved. This is what we have now.";
const CHANGED = "Something changed since you opened this page, so your plan was not started. This is what we have now.";

type At = "form" | "week" | "adjust" | "start";

/** Stage 6: estimates, suggested targets (or the user's own) and the training week, then starting them. The server decides what may be shown and started. */
export function StartingPoint() {
  const page = useServer(startingPoint);
  if (page.data) return <Loaded data={page.data} load={page.load} ended={page.ended} />;
  if (!page.problem) return <p role="status">Loading…</p>;
  return <div className={css.step} role="alert"><p>{page.problem}</p><div><button type="button" onClick={page.retry}>Try again</button></div></div>;
}

function Loaded({ data, load, ended }: { data: Start; load: () => Promise<void>; ended: (e: unknown, token: string) => boolean }) {
  const { assessment: a, training: t } = data;
  const [open, setOpen] = useState(false); // to change the answers
  const [adjusting, setAdjusting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ at: At; text: string } | null>(null); // said beside what was tapped
  const sending = useRef(false);
  const top = useRef<HTMLHeadingElement>(null);

  /** Sends, then shows what the server has. What it refused is loaded again too: the answer on screen is out of date. */
  async function send(at: At, what: (token: string) => Promise<unknown>, refused: string) {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    const token = readSession()?.token ?? "";
    let stays = false; // the button that was tapped is still the one to tap
    try {
      await what(token);
      setOpen(false);
      setAdjusting(false);
    } catch (e) {
      const { status, code, missing, range } = e instanceof ApiError ? e : new ApiError(0);
      const gone = ended(e, token);
      const say = (text: string) => setError({ at, text });
      stays = code === "missing_facts" || code === "busy" || range !== "" || status === 0 || status >= 500;
      if (code === "missing_facts") say(missingWords(missing));
      else if (code === "busy") say("The coach is still reading your last message. Try again in a moment.");
      else if (stays) say(range || UNSURE);
      else {
        setAdjusting(false); // what was typed was about figures that are gone
        if (!gone) say(refused);
      }
    }
    await load();
    if (!stays || (at === "adjust" && !adjusting)) top.current?.focus(); // what changed, or what is said, starts there and may be above the screen
    sending.current = false;
    setBusy(false);
  }

  if (!ASSESSMENT_STATES.includes(a.state)) return <UpdateNeeded title={TITLE} />;
  const started = a.state === "started" || t.state === "started" || t.started_on !== null;
  const quiet = a.state === "supportive"; // no figure of food at all, and nothing to work out
  const asks = !started && !quiet && (open || a.state === "not_started" || a.state === "outdated");
  const wait = a.state === "clearance_pending" || t.state === "clearance_pending";
  const blocked = Object.hasOwn(BLOCKED, t.state) ? t.state : wait ? "clearance_pending" : null;
  const can = !started && !asks && canStart(data);
  const editing = adjusting && can && !quiet;
  const ready = can && !editing; // never starts figures that are still being typed
  const wrong = (at: string) => error?.at === at && <p className={css.wrong} role="alert">{error.text}</p>;
  const week = (words: string) => <div className={css.step}>{wrong("week")}<div><button type="button" className="quiet" disabled={busy} onClick={() => void send("week", makeWeek, "This couldn't be done. Please try again.")}>{words}</button></div></div>;
  return (
    <div className={css.step}>
      <h2 ref={top} tabIndex={-1}>{TITLE}</h2>
      {!started && !ready && wrong("start")}
      {!editing && wrong("adjust")}
      {started && (
        <section className={card.card} aria-label="Your plan">
          <h2>Your plan</h2>
          <p className={card.main} role="status">Your plan has started</p>
          {t.started_on && <p className={card.line}>Since {longDay(t.started_on)}</p>}
          <Link className={card.open} href="/">Go to Today</Link>
        </section>
      )}
      {blocked && (
        <section className={card.card} aria-label="Before you train">
          <h2>Before you train</h2>
          <p className={card.main}>{BLOCKED[blocked]}</p>
          {/* Our own words while a doctor's OK is awaited: the server's promise a plan after it, and in pregnancy there is none. */}
          {blocked === "clearance_pending" ? <p className={card.line}>Because of your health answers, please see a doctor before you start training.</p>
            : t.notes.map((n) => <p key={n} className={card.line}>{n}</p>)}
          {DOCTOR_ENDS.includes(blocked) && <DoctorLink />}
        </section>
      )}
      {asks ? (
        <>
          {a.state === "outdated" && a.notes.map((n) => <p key={n}>{n}</p>)}
          <ActivityForm inputs={a.inputs} again={a.state !== "not_started"} own={Boolean(a.targets?.value.suggested)} error={error?.at === "form" ? error.text : null} busy={busy} cancel={open && a.state !== "outdated" && a.state !== "not_started" ? () => { setOpen(false); setError(null); } : undefined}
            save={(answers) => void send("form", async (token) => { await workOut(token, answers); await makeWeek(token); }, "This couldn't be worked out. Please try again.")} />
        </>
      ) : (
        <>
          {!quiet && <Estimates a={a} />}
          {!quiet && !started && <div><button type="button" className="quiet" disabled={busy} onClick={() => { setOpen(true); setAdjusting(false); setError(null); }}>Change how active your day is</button></div>}
          {!quiet && a.targets && <Suggested targets={a.targets} started={started} busy={busy}
            adjust={ready ? () => { setAdjusting(true); setError(null); } : undefined} back={ready && a.targets.value.suggested ? () => void send("adjust", (token) => adjustTargets(token, a.targets!.ref, asChosen(a.targets!.value.suggested!)), NOT_SAVED) : undefined}
            form={editing && <AdjustForm now={a.targets.value} error={error?.at === "adjust" ? error.text : null} busy={busy} cancel={() => { setAdjusting(false); setError(null); }}
              save={(chosen) => void send("adjust", (token) => adjustTargets(token, a.targets!.ref, chosen), NOT_SAVED)} />} />}
          {a.state !== "clearance_pending" && a.notes.map((n) => <p key={n}>{n}</p>)}
          {!TRAINING_STATES.includes(t.state) ? <UpdateNeeded title="Your training week" /> : !blocked && (
            t.state === "not_started" ? week("Make my training week")
              : t.state === "outdated" ? <>{t.notes.map((n) => <p key={n}>{n}</p>)}{week("Make it again")}</>
              : t.plan && <PlanWeek plan={t.plan} left_out={t.left_out} notes={t.notes} />
          )}
          {ready && wrong("start")}
          {ready && (
            <button type="button" className={css.start} disabled={busy}
              onClick={() => void send("start", (token) => startPlan(token, t.plan!.ref, quiet ? null : a.targets!.ref), CHANGED)}>Start my plan</button>
          )}
        </>
      )}
    </div>
  );
}

function Estimates({ a: { estimates: { tdee, bmr } } }: { a: Assessment }) {
  if (!tdee || !bmr) return null;
  const full = tdee.value.high / 0.88; // both on one scale, so resting is seen to be the smaller part (canvas, 23 Dec 2026)
  return (
    <section className={css.estimates} aria-label="Your estimates">
      <p>Worked out from your height, weight, age and activity.</p>
      <Bar name="You use" range={tdee.value} full={full} />
      <Bar name="At rest" range={bmr.value} full={full} />
    </section>
  );
}

function Bar({ name, range: { value, low, high }, full }: { name: string; range: Range; full: number }) {
  const at = (x: number) => `${(x / full) * 100}%`;
  return (
    <div className={css.estimate}>
      <p className={css.row}><span>{name}</span> <span className={css.big}><Estimate>≈ {whole(value)}</Estimate> <small>kcal a day</small></span></p>
      <div className={css.bar} aria-hidden="true"><i className={css.band} style={{ left: at(low), width: at(high - low) }} /><i className={css.mark} style={{ left: at(value) }} /></div>
      <p className={css.muted}>Likely between {whole(low)} and {whole(high)}</p>
    </div>
  );
}

function Suggested({ targets: { value: t }, started, busy, adjust, back, form }: {
  targets: Targets; started: boolean; busy: boolean; adjust?: () => void; back?: () => void; form: ReactNode;
}) {
  const macros = ([["Protein", t.protein_g], ["Carbs", t.carbs_g], ["Fat", t.fat_g]] as const).filter(([, g]) => g !== null);
  const own = t.suggested !== null; // set by the user, so not the coach's
  return (
    <section className={css.targets} aria-label="Daily targets">
      <div className={css.head}>{!own && <CoachTag />}<h3>{own ? "Your own daily targets" : started ? "Your daily targets" : "Suggested daily targets"}</h3>{adjust && <button type="button" className={css.adjust} disabled={busy} onClick={adjust}>Adjust</button>}</div>
      {form || <>
      <p className={css.kcal}>{whole(t.kcal)} <small>kcal</small></p>
      {macros.length > 0 && <ul className={css.macros}>{macros.map(([name, g]) => <li key={name}><strong>{whole(g!)} g</strong> <span className={css.muted}>{name}</span></li>)}</ul>}
      {own ? <p>{t.rationale}</p> : <details className={card.more}><summary>How this was worked out</summary><p>{t.rationale}</p></details>}
      {back && <div><button type="button" className="quiet" disabled={busy} onClick={back}>Use the coach&apos;s figures</button></div>}
      </>}
    </section>
  );
}
