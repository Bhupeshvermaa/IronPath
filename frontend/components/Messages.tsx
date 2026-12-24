"use client";

import { useEffect, useRef } from "react";
import { dismiss, type Said } from "../lib/queue";
import { useMessages } from "../lib/useQueue";
import css from "./card.module.css";
import { StopBox } from "./StopBox";

/** What the server said to a note, on every signed-in page and after a reload, until the user dismisses it. Only its own words. */
export function Messages() {
  const { user, said } = useMessages();
  return said.map((m) => <Message key={m.id} said={m} ok={() => dismiss(user, m.id)} />);
}

function Message({ said: { level, text, support, number }, ok }: { said: Said; ok: () => void }) {
  const box = useRef<HTMLElement>(null);
  useEffect(() => box.current?.focus(), []); // brings it into view, wherever the note was written
  if (level === "red") return <StopBox stop={{ text, number }} more={support} ok={ok} />;
  return (
    <section ref={box} tabIndex={-1} className={`${css.card} ${css.ask}`} role="status" aria-label="Support">
      <p>{text}</p>
      {support && <p className={css.asWritten}>{support}</p>}
      <button className="quiet" onClick={ok}>OK</button>
    </section>
  );
}
