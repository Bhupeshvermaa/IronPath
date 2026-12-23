"use client";

import { useRef, useState } from "react";
import css from "./MealList.module.css";

/** One night or weight already logged. also: what else goes when it is removed. remove: null when it is gone, else what to say. */
export function BodyEntry({ title, value, at, also, edit, remove }: {
  title: string; value: string; at?: string; also?: string; edit: () => void; remove: () => Promise<string | null>;
}) {
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);

  async function yes() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(await remove());
    sending.current = false;
    setBusy(false);
    setAsking(false);
  }
  return (
    <article className={css.meal} aria-label={title}>
      <div className={css.top}>
        <h3>{title}</h3>
        {at && <time>{at}</time>}
      </div>
      <p>{value}</p>
      {error && <p className={css.error} role="alert">{error}</p>}
      {asking ? (
        <div key="asking" className={css.does} role="group" aria-label={`Remove this ${title.toLowerCase()} entry?`}>
          <p>Remove this entry?{also && ` ${also}`}</p>
          {/* "Keep it" comes first, where the buttons were, and both are new: a double tap removes nothing */}
          <button key="keep" className="quiet" onClick={() => setAsking(false)} disabled={busy}>Keep it</button>
          <button key="yes" onClick={() => void yes()} disabled={busy}>Yes, remove</button>
        </div>
      ) : (
        <div key="does" className={css.does}>
          <button className="quiet" onClick={edit}>Edit</button>
          <button className="quiet" onClick={() => { setError(null); setAsking(true); }}>Remove</button>
        </div>
      )}
    </article>
  );
}
