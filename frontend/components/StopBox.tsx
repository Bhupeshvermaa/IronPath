"use client";

import { useEffect, useRef } from "react";
import type { Stop } from "../lib/queue";
import css from "./card.module.css";

/** The server's words for a pain or a note that stops the workout; for a pain shown the moment it is saved here, also without signal.
 *  The set that told it can be far down the page, so this takes the focus: that brings it into view. ok: takes it away once read; the pause itself stays. */
export function StopBox({ stop, more, ok }: { stop: Stop; more?: string | null; ok?: () => void }) {
  const box = useRef<HTMLElement>(null);
  useEffect(() => box.current?.focus(), []);
  return (
    <section ref={box} tabIndex={-1} className={`${css.card} ${css.safety}`} role="alert" aria-label="Stop">
      <h2>Stop now</h2>
      <p>{stop.text}</p>
      {more && <p className={`${css.line} ${css.asWritten}`}>{more}</p>}
      <a className={css.call} href={`tel:${stop.number}`}>Call {stop.number}</a>
      {ok && <div className={css.line}><button className="quiet" onClick={ok}>OK</button></div>}
    </section>
  );
}
