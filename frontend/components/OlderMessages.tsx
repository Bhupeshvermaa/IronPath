"use client";

import { type RefObject, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import css from "../app/coach/page.module.css";
import { chatHistory } from "../lib/api";
import { dayName, localAt, longDay } from "../lib/day";
import { readSession } from "../lib/session";
import type { OldMessage } from "../lib/types";

const PAGE = 20;
const MOST = 50; // the server's own, for one request
type Got = { tz: string; list: OldMessage[]; before: string | null };

/** The newest messages; back to the one with this id when some were already shown. */
async function read(token: string, back: string | null): Promise<Got> {
  let got = await chatHistory(token, back ? MOST : PAGE);
  let list = got.messages;
  while (back && got.next && !list.some((m) => m.id === back)) {
    got = await chatHistory(token, MOST, got.next);
    list = [...got.messages, ...list];
  }
  const at = list.findIndex((m) => m.id === back); // no more than were shown
  return at > 0 ? { tz: got.timezone, list: list.slice(at), before: back } : { tz: got.timezone, list, before: got.next };
}

/** What was said before, as the server lets it be read today: words only. Only what holds now may pause training or offer a card, so an old
 *  warning is no alert and an old card has no button.
 *  asOf: read again whenever this changes, because figures may have been switched off since. shown: the keys and event ids the page itself shows.
 *  busy: something was sent already, so the page stays where the user is. now: where the present begins; it stays in place while messages come in above it. hidden: the ones that may not be read any more. */
export function OlderMessages({ asOf, shown, now, busy, ended, hidden }: {
  asOf: unknown; shown: string[]; now: RefObject<HTMLElement | null>; busy: boolean; ended: (e: unknown, token: string) => boolean; hidden: (ids: string[]) => void;
}) {
  const [got, setGot] = useState<Got | null>(null);
  const [state, setState] = useState<"loading" | "more" | "failed" | null>("loading");
  const latest = useRef(0);
  const oldest = useRef<string | null>(null);
  const place = useRef<number | null>(null); // where the present stood on the screen
  const opened = useRef(false);
  const list = useRef<HTMLElement>(null);
  const tell = useRef({ ended, hidden, busy });
  tell.current = { ended, hidden, busy };

  const load = useCallback(async (more: string | null) => {
    const mine = ++latest.current;
    const token = readSession()?.token;
    if (!token) return;
    setState(more ? "more" : "loading");
    try {
      const next = more ? await chatHistory(token, PAGE, more) : null;
      const all = next ? null : await read(token, oldest.current);
      if (mine !== latest.current) return;
      place.current = now.current?.getBoundingClientRect().top ?? null;
      setGot((g) => all ?? (g && next && { tz: next.timezone, list: [...next.messages, ...g.list], before: next.next }));
      const first = (all?.list ?? next!.messages)[0];
      if (first) oldest.current = first.id;
      if (all) tell.current.hidden(all.list.filter((m) => m.hidden).map((m) => (m.from === "user" ? m.key : m.event_id)).filter((x) => x !== null));
      setState(null);
    } catch (e) {
      if (mine !== latest.current || tell.current.ended(e, token)) return;
      place.current = now.current?.getBoundingClientRect().top ?? null;
      if (!more) setGot(null); // it can't be checked whether they may still be read
      setState("failed");
    }
  }, [now]);
  useEffect(() => {
    void load(null);
    return () => void latest.current++;
  }, [load, asOf]);

  useLayoutEffect(() => {
    if (!got && !opened.current) return;
    const first = !opened.current;
    opened.current = true;
    if (first && !tell.current.busy) { if (got?.list.length) now.current?.scrollIntoView?.({ block: "start" }); } // the page opens at the present, with any warning in view
    else if (place.current !== null && now.current) window.scrollBy?.(0, now.current.getBoundingClientRect().top - place.current);
    place.current = null;
  }, [got, now]);

  const old = got?.list.filter((m) => !shown.includes((m.from === "user" ? m.key : m.event_id) ?? "")) ?? [];
  const dayOf = (m: OldMessage) => localAt(new Date(m.created_at), got!.tz).day;
  const days = [...new Set(old.map(dayOf))];
  const today = got ? localAt(new Date(), got.tz).day : "";
  if (!got && state === "loading") return null; // the page itself says that it loads
  if (state !== "failed" && old.length === 0 && !got?.before) return null;
  return (
    <section ref={list} tabIndex={-1} className={css.older} aria-label="Earlier messages">
      {state === "failed" ? (
        <div className={css.box} role="alert">
          <p>We couldn&apos;t load your earlier messages. You can still write to the coach.</p>
          <button className="quiet" onClick={() => void load(got ? got.before : null)}>Try again</button>
        </div>
      ) : got?.before && (
        <button className="quiet" disabled={state !== null} onClick={() => { void load(got.before); list.current?.focus({ preventScroll: true }); }}>{state === "more" ? "Loading…" : "Show earlier messages"}</button>
      )}
      {days.map((day) => (
        <div key={day} className={css.day}>
          <h2>{[dayName(day, today), longDay(day), day.slice(0, 4) !== today.slice(0, 4) && day.slice(0, 4)].filter(Boolean).join(", ")}</h2>
          {old.filter((m) => dayOf(m) === day).map((m) => <Old key={m.id} said={m} />)}
        </div>
      ))}
    </section>
  );
}

function Old({ said: m }: { said: OldMessage }) {
  const words = m.hidden ? <p className={css.note}>This message is hidden for now.</p> : <p>{m.from === "user" ? m.text : m.text!.replaceAll("**", "")}</p>;
  if (m.from === "user") return m.hidden ? <div className={css.gone} role="group" aria-label="You">{words}</div> : <div className={css.you} role="group" aria-label="You">{words}</div>;
  return (
    <div className={css.reply} role="group" aria-label="Coach">
      {m.receipts.length > 0 && <ul className={css.saved}>{m.receipts.map((r, i) => <li key={i}><span>Saved: {r.summary}</span></li>)}</ul>}
      {words}
      {m.support && <p>{m.support.text}</p>}
      {m.relief && <p>{m.relief.text}</p>}
      {m.question && <p>{m.question}</p>}
    </div>
  );
}
