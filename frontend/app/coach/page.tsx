"use client";

import { useSearchParams } from "next/navigation";
import { type FormEvent, Suspense, useEffect, useRef, useState } from "react";
import card from "../../components/card.module.css";
import { ConfirmCard } from "../../components/ConfirmCard";
import { DOCTOR_ENDS } from "../../components/DoctorLink";
import { OlderMessages } from "../../components/OlderMessages";
import { SafetyBanner } from "../../components/SafetyBanner";
import { SetupFirst } from "../../components/SetupFirst";
import { Shell } from "../../components/Shell";
import { TodayCard } from "../../components/TodayCard";
import { Wrong } from "../../components/Wrong";
import { ApiError, confirmCard, dashboard, openCards, UnreadableAnswer } from "../../lib/api";
import { converse, dropMessage, keepMessage, type Message, NoReply, waitingMessage } from "../../lib/chat";
import { heardOfPause } from "../../lib/copy";
import { dismiss, messages } from "../../lib/queue";
import { onSessionChange, readSession } from "../../lib/session";
import type { Card, Reply } from "../../lib/types";
import { useNews } from "../../lib/useQueue";
import { useServer } from "../../lib/useServer";
import css from "./page.module.css";

const MESSAGE_MAX = 4000; // the server's own
const STEPS: Record<string, string> = {
  received: "Reading your message…", facts_logged: "Checking your day…", context_ready: "Checking your day…", decided: "Writing your reply…", writing: "Writing your reply…",
};
const LOST = "We couldn't get the reply. Check your connection, then send it again: nothing is recorded twice.";
const UNREADABLE = "The coach has answered, but this version of the app can't show it. Reload the page, then send it again.";

async function readCoach(token: string) {
  const [board, cards] = await Promise.all([dashboard(token), openCards(token)]);
  return { safety: board.cards.safety, today: board.cards.today, cards, unready: board.setup_done === false };
}
const KEEP = { saved: () => null }; // no answer leaves a pause on screen: only the server can end it

/** Chat with the coach, and the only place where a pause is lifted: by a card the user confirms. */
function CoachPage() {
  const sent = useSearchParams().has("ask"); // by a text in the app that says to tell the coach
  const page = useServer(readCoach, KEEP);
  const { data, ended, load } = page;
  useNews(page);
  const [log, setLog] = useState<{ key: string; text: string; reply: Reply }[]>([]);
  const [waiting, setWaiting] = useState<Message | null>(null); // sent, and not answered yet
  const [step, setStep] = useState<string | null>(null); // null: nothing is on its way
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [offered, setOffered] = useState<Card[]>([]); // from the last reply, until the server lists them
  const [later, setLater] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [said, setSaid] = useState<{ words: string; wrong: boolean } | null>(null);
  const [box, setBox] = useState(false); // the form works only once the device's own message is read
  const [open, setOpen] = useState(false); // the chat was needed once: it stays until the page is left
  const [round, setRound] = useState(0); // a new one takes the older messages away at once
  const now = useRef<HTMLDivElement>(null); // the present: what is above it was said before
  const turn = useRef<HTMLDivElement>(null); // the message without a reply
  const line = useRef<AbortController | null>(null);
  const confirming = useRef(false);
  const lifted = useRef<ReturnType<typeof messages> | null>(null); // what was said to notes when a hold was lifted

  useEffect(() => {
    setWaiting(waitingMessage());
    setBox(true);
    const stop = onSessionChange(() => { // someone else may be in: nothing of this conversation is theirs
      line.current?.abort();
      line.current = null;
      setLog([]);
      setOffered([]);
      setWaiting(waitingMessage());
      setStep(null);
      setError(null);
      setDraft("");
      setSaid(null);
      setOpen(false);
    });
    return () => {
      line.current?.abort();
      line.current = null;
      stop();
    };
  }, []);
  useEffect(() => {
    if (!data) return;
    setOffered([]);
    if (data.today.blocked) heardOfPause(data.today.blocked);
    const old = lifted.current;
    // "Training is paused", said to a note, is out of date only once the server has no hold left.
    if (old && !data.safety) old.said.filter((m) => m.level === "red").forEach((m) => dismiss(old.user, m.id));
  }, [data]);

  const busy = step !== null;
  useEffect(() => { // sent, or given up: never left under the box to write in
    turn.current?.scrollIntoView?.({ block: "nearest" }); // returns nothing to React: in the newest Chrome this gives a promise
  }, [busy]);

  async function send(m: Message) {
    if (line.current) return;
    const token = readSession()?.token ?? "";
    const mine = (line.current = new AbortController());
    const here = () => line.current === mine;
    keepMessage(m);
    setWaiting(m);
    setError(null);
    setSaid(null);
    setStep("Sending…");
    try {
      const reply = await converse(token, m, (name) => here() && STEPS[name] && setStep(STEPS[name]), mine.signal);
      if (!here()) return; // the page was left: the message stays, and its reply can be asked for again
      dropMessage(m.key);
      setWaiting(null);
      const said = { key: m.key, text: m.text, reply };
      setLog((l) => (reply.support ? [said] : [...l, said])); // supportive mode has begun: earlier words may hold figures, so the server sends them again
      if (reply.support) setRound((n) => n + 1);
      setOffered(reply.confirmations);
      if (reply.degraded) setDraft(m.text); // answered, but nothing was read: it needs a new key
      void load();
    } catch (e) {
      if (!here() || ended(e, token)) return;
      if (e instanceof ApiError && [400, 413, 422].includes(e.status)) { // refused before it was stored
        dropMessage(m.key);
        setWaiting(null);
        setDraft(m.text);
        setError("This message couldn't be sent. Please change it and try again.");
      } else setError(e instanceof NoReply && e.words ? e.words : e instanceof UnreadableAnswer ? UNREADABLE : LOST);
    } finally {
      if (here()) {
        line.current = null;
        setStep(null);
      }
    }
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    const text = draft.trim();
    if (!text || waiting) return;
    const other = waitingMessage(); // from another tab
    if (other) return setWaiting(other);
    setDraft("");
    void send({ text, key: crypto.randomUUID() });
  }
  function takeAway(m: Message) {
    dropMessage(m.key);
    setWaiting(null);
    setError(null);
  }

  async function confirm(c: Card) {
    if (confirming.current) return;
    confirming.current = true;
    setSaving(true);
    setSaid(null);
    const token = readSession()?.token ?? "";
    try {
      await confirmCard(token, c.confirm_id);
      if (c.kind === "lift_hold") lifted.current = messages();
      setOffered([]);
      setLater((l) => [...l, c.confirm_id]);
      setSaid({ words: "Saved.", wrong: false });
    } catch (e) {
      if (!ended(e, token)) {
        const status = e instanceof ApiError ? e.status : 0;
        const over = status === 410 || status === 409;
        if (over) setLater((l) => [...l, c.confirm_id]);
        setSaid({ wrong: true, words: status === 410 ? "This card was already used or has expired." : status === 409 ? "This card no longer applies. Nothing was changed."
          : "We couldn't tell whether that was saved. If the card is still here once you have a signal, confirm it again." });
      }
    }
    await load(); // what holds now is the server's to say, whatever came of it
    confirming.current = false;
    setSaving(false);
  }

  const known = data?.cards ?? [];
  const cards = [...known, ...offered.filter((o) => !known.some((k) => k.confirm_id === o.confirm_id))].filter((c) => !later.includes(c.confirm_id));
  const blocked = data?.today.blocked ?? null;
  // Before setup is done the chat waits behind a button, never for someone it is needed for: only here is a pause lifted.
  const needed = sent || page.problem !== null || blocked !== null || Boolean(data?.safety) || cards.length > 0 || waiting !== null || log.length > 0;
  useEffect(() => {
    if (needed) setOpen(true);
  }, [needed]);
  if (data?.unready && !needed && !open) {
    return (
      <Shell title="Coach" here="/coach" page={page}>
        <SetupFirst name="Coach"><button className="quiet" onClick={() => setOpen(true)}>Something wrong with your health? Tell the coach</button></SetupFirst>
      </Shell>
    );
  }
  return (
    <Shell title="Coach" here="/coach" page={page}>
      <div className={css.all}>
        {!data && !page.problem && <p role="status">Loading…</p>}
        {data && !page.problem && (
          <OlderMessages key={round} asOf={data} now={now} busy={busy || log.length > 0} ended={ended}
            shown={[...log.flatMap((t) => [t.key, t.reply.event_id ?? t.key]), ...(waiting ? [waiting.key] : [])]}
            hidden={(ids) => setLog((l) => (l.some((t) => ids.includes(t.key) || ids.includes(t.reply.event_id ?? "")) ? l.filter((t) => !ids.includes(t.key) && !ids.includes(t.reply.event_id ?? "")) : l))} />
        )}
        <div ref={now} className={css.now} />
        {data?.safety && <SafetyBanner safety={data.safety} here />}
        {data && blocked !== null && !data.safety && <TodayCard today={{ state: blocked, blocked, planned: null, notes: data.today.notes }} here />}
        {blocked !== null && DOCTOR_ENDS.includes(blocked) && <p className={css.box}>If a doctor has checked you, tell the coach here. The coach can then offer a card to confirm.</p>}
        {page.problem && (
          <div className={css.box} role="alert">
            <Wrong>{page.problem}</Wrong>
            <button className="quiet" onClick={page.retry}>Try again</button>
          </div>
        )}
        {log.map((t) => <Turn key={t.key} text={t.text} reply={t.reply} />)}
        {waiting && (
          <div ref={turn} className={css.turn}>
            <p className={css.you}>{waiting.text}</p>
            {step ? <p role="status" className={css.step}>{step}</p> : (
              <div className={css.box} role="group" aria-label="No reply yet">
                {error ? <Wrong alert>{error}</Wrong> : <p>This message has no reply yet. Send it again to get it: nothing is recorded twice.</p>}
                <div className={css.does}>
                  <button onClick={() => void send(waiting)}>Send again</button>
                  <button className="quiet" onClick={() => takeAway(waiting)}>Remove from this page</button>
                </div>
                <p className={css.note}>Removing it doesn&apos;t undo anything the coach already saved from it.</p>
              </div>
            )}
          </div>
        )}
        {cards.map((c) => <ConfirmCard key={c.confirm_id} card={c} busy={saving} yes={() => void confirm(c)} no={() => { setLater((l) => [...l, c.confirm_id]); setSaid({ words: "Nothing was changed.", wrong: false }); }} />)}
        <div role="status">{said && (said.wrong ? <Wrong>{said.words}</Wrong> : <p className={css.note}>{said.words}</p>)}</div>
        <form className={css.foot} onSubmit={submit} noValidate aria-label="Message the coach">
          {!waiting && error && <Wrong alert>{error}</Wrong>}
          <div className={css.write}>
            <textarea aria-label="Message the coach" autoFocus={open && !needed /* the button for it was tapped */} onFocus={() => setOpen(true)} placeholder="English or Hinglish" rows={3} maxLength={MESSAGE_MAX} value={draft} onChange={(e) => setDraft(e.target.value)} />
            <button type="submit" disabled={!box || waiting !== null || !draft.trim()}>Send</button>
          </div>
        </form>
      </div>
    </Shell>
  );
}

export default function Page() {
  return <Suspense><CoachPage /></Suspense>;
}

/** What was sent and what came back. Text only: a reply can never run as code. */
function Turn({ text, reply }: { text: string; reply: Reply }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => box.current?.focus(), []); // brings the reply into view
  const red = reply.safety_level === "red";
  const words = <p>{reply.message_markdown.replaceAll("**", "")}</p>;
  return (
    <div className={css.turn}>
      <p className={css.you}>{text}</p>
      <div ref={box} tabIndex={-1} className={red ? `${card.card} ${card.safety} ${css.reply}` : css.reply} role={red ? "alert" : "status"} aria-label="Coach">
        {red && words /* what to do now comes before what was saved */}
        {reply.receipts.length > 0 && <ul className={css.saved}>{reply.receipts.map((r, i) => <li key={i}><span>Saved: {r.summary}</span></li>)}</ul>}
        {!red && words}
        {reply.support && <p>{reply.support.text}</p>}
        {reply.relief && <p>{reply.relief.text}</p>}
        {reply.question && <p>{reply.question}</p>}
      </div>
    </div>
  );
}
