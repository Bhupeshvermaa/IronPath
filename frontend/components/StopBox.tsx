"use client";

import { useEffect, useRef } from "react";
import type { Stop } from "../lib/queue";
import css from "./card.module.css";

/** The server's words for a pain that stops the workout, shown the moment it is saved here, also without signal.
 *  The set that told it can be far down the page, so this takes the focus: that brings it into view. */
export function StopBox({ stop }: { stop: Stop }) {
  const box = useRef<HTMLElement>(null);
  useEffect(() => box.current?.focus(), []);
  return (
    <section ref={box} tabIndex={-1} className={`${css.card} ${css.safety}`} role="alert" aria-label="Stop">
      <h2>Stop now</h2>
      <p>{stop.text}</p>
      <a className={css.call} href={`tel:${stop.number}`}>Call {stop.number}</a>
    </section>
  );
}
