"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { ApiError, login, requestCode } from "../../lib/api";
import { readSession, saveSession, takeNotice } from "../../lib/session";
import css from "./page.module.css";

const NO_ANSWER = "We couldn't reach Iron Path. Check your connection and try again.";

function whyNot(e: unknown, step: "email" | "code"): string {
  const { status, detail } = e instanceof ApiError ? e : new ApiError(0);
  if (status === 429 && detail.includes("wrong codes")) return "Too many wrong codes for this email. Please try again tomorrow.";
  if (status === 429) return "Too many codes requested. Please try again later.";
  if (step === "email" && status === 503) return "We couldn't send the code. Please try again in a minute.";
  if (step === "email" && status === 422) return "That doesn't look like an email address. Please check it.";
  if (step === "code" && status === 404) return "There's no account with this email. Check the spelling. You can't sign up in this app yet.";
  if (step === "code" && status === 401) return "That code is wrong or has expired. Check it, or ask for a new one.";
  if (step === "code" && status === 422) return "The code is 6 digits.";
  return NO_ANSWER;
}

export default function SignInPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (readSession()) router.replace("/");
    const left = takeNotice();
    if (left) setNotice(left);
  }, [router]);

  async function run(step: "email" | "code", work: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await work();
    } catch (e) {
      setError(whyNot(e, step));
    }
    setBusy(false);
  }

  const send = (to: string) =>
    run("email", async () => {
      await requestCode(to);
      setSentTo(to);
      setCode("");
      setNotice(`We've sent a 6-digit code to ${to}.`);
    });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (sentTo === null) return void send(email.trim());
    void run("code", async () => {
      if (!saveSession(await login(sentTo, code.trim()))) {
        setError("Your browser is blocking storage for this site, so we can't keep you signed in.");
        return;
      }
      router.replace("/");
    });
  }

  return (
    <main className={css.page}>
      <h1>Sign in to Iron Path</h1>
      {notice && <p className={css.notice} role="status">{notice}</p>}
      <form className={css.form} onSubmit={submit}>
        {sentTo === null ? (
          <>
            <label htmlFor="email">Email</label>
            <input id="email" type="email" autoComplete="email" required maxLength={254} value={email}
              onChange={(e) => setEmail(e.target.value)} />
          </>
        ) : (
          <>
            <label htmlFor="code">6-digit code</label>
            <input id="code" className={css.code} inputMode="numeric" autoComplete="one-time-code" required pattern="\s*[0-9]{6}\s*"
              title="6 digits" autoFocus value={code} onChange={(e) => setCode(e.target.value)} />
          </>
        )}
        {error && <p className={css.error} role="alert">{error}</p>}
        <button type="submit" disabled={busy}>{sentTo === null ? "Send me a code" : "Sign in"}</button>
      </form>
      {sentTo !== null && (
        <div className={css.form}>
          <div className={css.more}>
            <button type="button" className="quiet" disabled={busy} onClick={() => void send(sentTo)}>Send a new code</button>
            <button type="button" className="quiet" disabled={busy}
              onClick={() => { setSentTo(null); setError(null); setNotice(null); }}>Use another email</button>
          </div>
        </div>
      )}
    </main>
  );
}
