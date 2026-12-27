"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { BodyStageForm } from "../../components/BodyStageForm";
import { DoctorLink } from "../../components/DoctorLink";
import { FoodStageForm } from "../../components/FoodStageForm";
import { GoalForm } from "../../components/GoalForm";
import { HealthStageForm } from "../../components/HealthStageForm";
import { Shell } from "../../components/Shell";
import { TrainingStageForm } from "../../components/TrainingStageForm";
import { BLOCKED } from "../../components/TodayCard";
import { UpdateNeeded } from "../../components/UpdateNeeded";
import card from "../../components/card.module.css";
import { ApiError, profile, saveBodyStage, saveFood, saveGoal, saveHealth, saveTraining } from "../../lib/api";
import { readSession } from "../../lib/session";
import { type Body, BUDGETS, COOKS, dateWords, dayWords, DIETS, EXPERIENCE, type Food, fromChat, type Goal, GOALS, heightWords, IN_CHAT, isFoodDone, isKnownBody, isKnownFood, isKnownGoal, isKnownTraining, isTrainingDone, isWhole, kitName, PLACES, type Profile, readKit, SEX, size, SUCCESS, supplementWords, toldSupplements, type TrainingAnswers } from "../../lib/setup";
import { useServer } from "../../lib/useServer";
import css from "./page.module.css";

/** Setting up the plan, one step at a time (spec §3 Screen 1). Starting the plan itself is not here yet. */
export default function SetupPage() {
  const page = useServer(profile, { once: true });
  const { data } = page;
  return (
    <Shell title="Set up your plan" back="/" here="/setup" page={page}>
      {/* A new sign-in, or steps finished meanwhile, starts it again from what the server has. */}
      {data && <Steps key={String(isFinished(data))} first={data} ended={page.ended} reload={page.load} />}
    </Shell>
  );
}

const isFinished = (p: Profile) => p.onboarding_stage >= p.onboarding_stages;

function whyNot({ status, detail, code }: ApiError): string {
  if (code === "say_it_in_chat") return IN_CHAT;
  if (status === 0 || status >= 500) return "We got no answer, so we can't tell whether this was saved. Save it again: that never saves it twice.";
  if (status === 422 && detail.includes("target date")) return "The date must be after today. Pick a later one, or clear it.";
  if (status === 422 && detail.includes("onset_date")) return "A start date must be between your birth date and today. Change it, or clear it.";
  if (status === 409) return "Your answers were changed somewhere else at the same moment. Please save again.";
  return "This couldn't be saved. Please check your answers and try again.";
}

function Steps({ first, ended, reload }: { first: Profile; ended: (e: unknown, token: string) => boolean; reload: () => Promise<void> }) {
  const [now, setNow] = useState(first); // what the server has
  const [goalOpen, setGoalOpen] = useState(!first.goal); // its form is shown, and step 2 waits behind it with what was typed
  const [bodyOpen, setBodyOpen] = useState(!isWhole(first.body));
  const [trainingOpen, setTrainingOpen] = useState(false); // to change it: unanswered, it is always open
  const [foodOpen, setFoodOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false);
  const { goal, body, training, food, onboarding_stages: of } = now;

  async function save(send: (token: string) => Promise<Profile>, close: (open: boolean) => void) {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    const token = readSession()?.token ?? "";
    try {
      setNow(await send(token));
      close(false);
    } catch (e) {
      const why = e instanceof ApiError ? e : new ApiError(0);
      if (why.status === 409 && why.detail.includes("finished")) await reload();
      else if (!ended(e, token)) setError(whyNot(why));
    }
    sending.current = false;
    setBusy(false);
  }
  const show = (set: (open: boolean) => void, open: boolean) => {
    set(open);
    setError(null);
  };

  if (goal && !isKnownGoal(goal)) return <UpdateNeeded title="Your goal" />;
  if (isFinished(now)) {
    return (
      <div className={css.step}>
        <p role="status">You&apos;ve answered all {of} steps. The coach can change your goal now.</p>
        {now.health?.needs_doctor_clearance ? (
          <section className={card.card} aria-label="Before you train">
            <h2>Before you train</h2>
            <p className={card.main}>{BLOCKED.clearance_pending}</p>
            <p className={card.line}>Because of your health answers, please see a doctor before you start training.</p>
            <DoctorLink />
          </section>
        ) : <p>Starting your plan isn&apos;t in the app yet.</p>}
        {goal && <SavedGoal goal={goal} />}
        <Link className={card.open} href="/coach">Open the coach</Link>
      </div>
    );
  }
  return (
    <>
      {goalOpen && (
        <div className={css.step}>
          <h2>Step 1 of {of}: Your goal</h2>
          <GoalForm goal={goal} error={error} busy={busy} save={(g) => void save((token) => saveGoal(token, g), setGoalOpen)} cancel={goal ? () => show(setGoalOpen, false) : undefined} />
        </div>
      )}
      {goal && (
        <div hidden={goalOpen} className={goalOpen ? undefined : css.step}>
          <SavedGoal goal={goal} busy={busy} change={() => show(setGoalOpen, true)} />
          {body && !isKnownBody(body) ? <UpdateNeeded title="Your body" /> : bodyOpen || !isWhole(body) ? (
            <>
              <h2>Step 2 of {of}: Your body</h2>
              <BodyStageForm body={body} error={error} busy={busy} save={(answers) => void save((token) => saveBodyStage(token, answers), setBodyOpen)}
                cancel={isWhole(body) ? () => show(setBodyOpen, false) : undefined} />
            </>
          ) : (
            <SavedBody body={body} busy={busy} change={() => show(setBodyOpen, true)} />
          )}
          {/* Hidden while an earlier step is changed, so what was typed here stays */}
          {body && isKnownBody(body) && isWhole(body) && (
            <div hidden={bodyOpen} className={bodyOpen ? undefined : css.step}>
              {training && !isKnownTraining(training) ? <UpdateNeeded title="Your training" /> : trainingOpen || !isTrainingDone(now) ? (
                <>
                  <h2>Step 3 of {of}: Your training</h2>
                  <TrainingStageForm training={training} done={isTrainingDone(now)} error={goalOpen || bodyOpen ? null : error} busy={busy}
                    save={(answers) => void save((token) => saveTraining(token, answers), setTrainingOpen)} cancel={isTrainingDone(now) ? () => show(setTrainingOpen, false) : undefined} />
                </>
              ) : (
                <SavedTraining training={now.training} busy={busy} change={() => show(setTrainingOpen, true)} />
              )}
              {isTrainingDone(now) && isKnownTraining(now.training) && (
                <div hidden={trainingOpen} className={trainingOpen ? undefined : css.step}>
                  {food && !isKnownFood(food) ? <UpdateNeeded title="Your food" /> : foodOpen || !isFoodDone(now) ? (
                    <>
                      <h2>Step 4 of {of}: Your food</h2>
                      <FoodStageForm food={food} done={isFoodDone(now)} quiet={body.weight_hidden === true} error={goalOpen || bodyOpen || trainingOpen ? null : error} busy={busy}
                        save={(answers) => void save((token) => saveFood(token, answers), setFoodOpen)} cancel={isFoodDone(now) ? () => show(setFoodOpen, false) : undefined} />
                    </>
                  ) : (
                    <>
                      <SavedFood food={now.food} quiet={body.weight_hidden === true} busy={busy} change={() => show(setFoodOpen, true)} />
                    </>
                  )}
                  {isFoodDone(now) && isKnownFood(now.food) && (
                    <div hidden={foodOpen} className={foodOpen ? undefined : css.step}>
                      <h2>Step 5 of {of}: Your health</h2>
                      <HealthStageForm asksPregnant={body.sex_for_energy !== "male"} error={goalOpen || bodyOpen || trainingOpen || foodOpen ? null : error} busy={busy}
                        save={(answers) => void save((token) => saveHealth(token, answers), () => {})} />
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </>
  );
}

function SavedGoal({ goal, busy, change }: { goal: Goal; busy?: boolean; change?: () => void }) {
  const list = (keys: string[], said: Record<string, string>) => keys.map((k) => said[k]).join(", ");
  return (
    <section className={card.card} aria-label="Your goal">
      <h2>Your goal</h2>
      <p className={card.main}>{GOALS[goal.primary_goal]}</p>
      {goal.secondary_goals.length > 0 && <p className={card.line}>Also: {list(goal.secondary_goals, GOALS)}</p>}
      {goal.success.length > 0 && <p className={card.line}>Success: {list(goal.success, SUCCESS)}</p>}
      {goal.target_date && <p className={card.line}>Working towards: {dateWords(goal.target_date)}</p>}
      {change && <div className={css.change}><button type="button" className="quiet" disabled={busy} onClick={change}>Change your goal</button></div>}
    </section>
  );
}

function SavedBody({ body, busy, change }: { body: Body; busy: boolean; change: () => void }) {
  return (
    <section className={card.card} aria-label="Your body">
      <h2>Your body</h2>
      <p className={card.line}>Height: {heightWords(body.height_cm!)}</p>
      <p className={card.line}>Weight: {body.weight_kg === null ? "saved" : `${size(body.weight_kg, "kg")}${body.weighed === "morning_before_food" ? ", in the morning before food" : ""}`}</p>
      {body.waist_cm !== null && <p className={card.line}>Waist: {size(body.waist_cm, "cm")}</p>}
      <p className={card.line}>Formula for energy needs: {SEX[body.sex_for_energy!]}</p>
      <div className={css.change}><button type="button" className="quiet" disabled={busy} onClick={change}>Change your answers</button></div>
    </section>
  );
}

function SavedTraining({ training: t, busy, change }: { training: TrainingAnswers; busy: boolean; change: () => void }) {
  const kit = readKit(t.equipment).known.map((k) => kitName(k).toLowerCase());
  return (
    <section className={card.card} aria-label="Your training">
      <h2>Your training</h2>
      <p className={card.main}>{t.training_days} {t.training_days === 1 ? "day" : "days"} a week, {t.session_minutes} minutes each</p>
      <p className={card.line}>Experience: {EXPERIENCE[t.experience][0]}</p>
      <p className={card.line}>Where: {t.training_location === "both" ? "Gym and home" : PLACES[t.training_location]}</p>
      {t.training_location !== "gym" && <p className={card.line}>At home: {kit.length ? kit.join(", ") : "no equipment"}</p>}
      <div className={css.change}><button type="button" className="quiet" disabled={busy} onClick={change}>Change your training</button></div>
    </section>
  );
}

function SavedFood({ food: f, quiet, busy, change }: { food: Food & { diet_pattern: string }; quiet: boolean; busy: boolean; change: () => void }) {
  const chat = fromChat(f);
  const told = quiet ? [] : toldSupplements(f, f.supplements);
  return (
    <section className={card.card} aria-label="Your food">
      <h2>Your food</h2>
      <p className={card.main}>{DIETS[f.diet_pattern]}</p>
      {f.weekday_rules.map((r) => <p key={r.pattern} className={card.line}>{DIETS[r.pattern]} on {dayWords(r.weekdays)}</p>)}
      <p className={card.line}>Allergies: {f.allergies.length ? f.allergies.join(", ") : f.from_chat.allergies.length ? "none added here" : "none"}</p>
      {f.excluded_foods.length > 0 && <p className={card.line}>You don&apos;t eat: {f.excluded_foods.join(", ")}</p>}
      {f.who_cooks && <p className={card.line}>Who cooks: {COOKS[f.who_cooks]}</p>}
      {f.meals_per_day && <p className={card.line}>Meals a day: {f.meals_per_day}</p>}
      {f.food_budget && <p className={card.line}>Food budget: {BUDGETS[f.food_budget]}</p>}
      {f.supplements.map((s) => <p key={s.product_name} className={card.line}>You take: {supplementWords(s)}</p>)}
      {chat.length > 0 && <p className={card.line}>From your chat: {chat.join("; ")}</p>}
      {told.length > 0 && <p className={card.line}>Supplements you told the coach: {told.join(", ")}</p>}
      <div className={css.change}><button type="button" className="quiet" disabled={busy} onClick={change}>Change your food</button></div>
    </section>
  );
}
