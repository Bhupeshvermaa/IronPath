"use client";

import { useRef, useState } from "react";
import { ApiError, saveBody } from "./api";
import { inPlaceOf } from "./body";
import { readSession } from "./session";
import type { BodyRequest, Existing } from "./types";

const REFUSED: Record<string, string> = {
  bad_time: "That time hasn't come yet, or is too long ago. Please check it.",
};

/** Saving one night, weight or set of answers. saved: it is stored. moved: what it was about has changed, so the day must be loaded again. */
export function useSend({ ended, saved, moved }: { ended: (e: unknown, token: string) => boolean; saved: () => void; moved: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unsure, setUnsure] = useState<BodyRequest | null>(null); // sent with no answer: only this same request may go again
  const [taken, setTaken] = useState<{ request: BodyRequest; existing: Existing } | null>(null); // one is already logged: the user is asked
  const sending = useRef(false);

  async function send(request: BodyRequest) {
    if (sending.current) return;
    const token = readSession()?.token ?? "";
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      const got = await saveBody(token, request);
      setUnsure(null);
      setTaken(null);
      (got?.voided ? moved : saved)();
    } catch (e) {
      if (!ended(e, token)) {
        const { status, code, existing } = e instanceof ApiError ? e : new ApiError(0);
        const lost = status === 0 || (status >= 500 && !code);
        setUnsure(lost ? request : null);
        if (!lost) {
          setTaken(null);
          if (code === "replaces_gone" || code === "replaces_unknown") moved();
          else if (code !== "already_logged" || !existing) setError(REFUSED[code] ?? "This couldn't be saved. Please check it and try again.");
          else if ("replaces_id" in request.body) setError("You already logged one of that kind for this day. Remove that one first, or choose another kind.");
          else setTaken({ request, existing });
        }
      }
    }
    sending.current = false;
    setBusy(false);
  }
  const replace = () => taken && void send(inPlaceOf(taken.request, taken.existing.id));
  return { busy, error, setError, unsure, taken, send, replace, locked: busy || unsure !== null || taken !== null };
}
export type Sending = ReturnType<typeof useSend>;
