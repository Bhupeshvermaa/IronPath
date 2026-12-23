"use client";

import { useRef, useState } from "react";
import { ApiError, putSaved } from "./api";
import { readSession } from "./session";
import type { SavedAnswer, SavedMeal, SavedRequest } from "./types";

const GONE = "This saved meal was already changed or removed, maybe in another tab. Go back to your saved meals to see it as it is now.";
const REFUSED: Record<string, string> = {
  replaces_gone: GONE,
  replaces_unknown: GONE,
  id_conflict: "This couldn't be saved. Check whether it's already in your saved meals.",
  food_unknown: "One of these foods is no longer in our list. Remove it and add it again.",
  no_portion: "One of these foods needs its weight in grams.",
  notes_unavailable: "This can't be saved right now. Please try again later.",
};

/** Storing a saved meal, new or edited. stored: called with its id once the server has it. */
export function useSaved(ended: (e: unknown, token: string) => boolean, stored: (id: string) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unsure, setUnsure] = useState<SavedRequest | null>(null); // sent with no answer: only this same request may go again
  const [done, setDone] = useState<(SavedMeal & SavedAnswer) | null>(null);
  const sending = useRef(false);

  async function send(request: SavedRequest) {
    if (sending.current) return;
    const token = readSession()?.token ?? "";
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      const saved = await putSaved(token, request);
      setUnsure(null);
      setDone(saved);
      stored(request.id);
    } catch (e) {
      if (!ended(e, token)) {
        const { status, code } = e instanceof ApiError ? e : new ApiError(0);
        const lost = status === 0 || (status >= 500 && !code);
        setUnsure(lost ? request : null);
        if (!lost) setError(REFUSED[code] ?? "This couldn't be saved. Please check the name, foods and amounts.");
      }
    }
    sending.current = false;
    setBusy(false);
  }
  return { busy, error, unsure, done, send, fail: setError, dismiss: () => setDone(null) };
}
export type Saving = ReturnType<typeof useSaved>;
export const UNSURE_SAVED = "We got no answer, so this may or may not be saved. Try again: it can't be saved twice.";
