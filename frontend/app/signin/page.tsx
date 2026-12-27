"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { EMPTY_ACCOUNT, SignUpForm } from "../../components/SignUpForm";
import { ApiError, login, requestCode, signUp } from "../../lib/api";
import { readSession, saveSession, takeNotice } from "../../lib/session";
import css from "./page.module.css";

const NO_ANSWER = "We couldn't reach Iron Path. Check your connection and try again.";

function whyNot(e: unknown, step: "email" | "code"): string {
  const { status, detail } = e instanceof ApiError ? e : new ApiError(0);
  if (status === 429 && detail.includes("wrong codes")) return "Too many wrong codes for this email. Please try again tomorrow.";
  if (status === 429) return "Too many codes requested. Please try again later.";
  if (step === "email" && status === 503) return "We couldn't send the code. Please try again in a minute.";
  if (step === "email" && status === 422) return "That doesn't look like an email address. Please check it.";
  if (step === "code" && status === 401) return "That code is wrong or has expired. Check it, or ask for a new one.";
  if (step === "code" && status === 422) return "The code is 6 digits.";
  return NO_ANSWER;
}

const BLOCKED = "Your browser is blocking storage for this site, so we can't keep you signed in.";
const CODE_GONE = "That code is wrong or has expired. Check it, or ask for a new one. The rest of the form is kept.";
/** Why an account wasn't made. signIn: the way on is to sign in. */
function whyNoAccount({ status, detail }: ApiError): { text: string; signIn?: true } {
  if (status === 0 || status >= 500) return { signIn: true, text: "We got no answer, so we can't tell whether your account was created. Get a new code and sign in: if there's no account yet, you can go on from there." };
  if (status === 409 && detail.includes("being deleted")) return { text: "The account with this email is being deleted. Until that's finished, the email can't be used for a new one." };
  if (status === 409) return { signIn: true, text: "There's already an account with this email. Get a new code and sign in." };
  if (status === 403 && detail.includes("invite")) return { text: "That invite code is unknown, already used or expired. Please check it." };
  if (status === 403) return { text: "Iron Path is for adults only: you must be 18 or older." };
  if (status === 422 && detail.includes("birth date")) return { text: "That birth date is in the future or more than 100 years ago. Please check it." };
  if (status === 401) return { text: CODE_GONE };
  if (status === 429) return { text: "Too many wrong codes for this email. Please try again tomorrow." };
  return { text: "We couldn't create the account. Please check the invite code, the birth date and the 6-digit code." };
}

/** Email, code, Today. An email with no account goes on to sign up here, with the same code; nothing of that form is kept on the device. */
export default function SignInPage() {
  const router = useRouter();
  const [step, setStep] = useState<"email" | "code" | "none" | "form">("email"); // none: no account with this email
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [form, setForm] = useState(EMPTY_ACCOUNT); // kept while the code is asked for again
  const [askCode, setAskCode] = useState(false); // in the form: the one typed before is no good
  const [toSignIn, setToSignIn] = useState(false); // the account is there, or may be
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const running = useRef(false);
  const to = email.trim();

  useEffect(() => {
    if (readSession()) router.replace("/");
    const left = takeNotice();
    if (left) setNotice(left);
  }, [router]);

  async function run(work: () => Promise<void>, failed: (e: ApiError) => void) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await work();
    } catch (e) {
      failed(e instanceof ApiError ? e : new ApiError(0));
    }
    running.current = false;
    setBusy(false);
  }

  /** next: where the new code is typed. */
  const send = (next: "code" | "form") =>
    run(async () => {
      await requestCode(to);
      setStep(next);
      setToSignIn(false);
      setCode("");
      setNotice(`We've sent a 6-digit code to ${to}.`);
    }, (e) => setError(whyNot(e, "email")));

  function submit(e: FormEvent) {
    e.preventDefault();
    if (step === "email") return void send("code");
    void run(async () => {
      if (saveSession(await login(to, code.trim()))) router.replace("/");
      else setError(BLOCKED);
    }, (e) => (e.status === 404 ? setStep("none") : setError(whyNot(e, "code"))));
  }

  function create() {
    if (!form.consent) return;
    void run(async () => {
      const made = await signUp({ email: to, code: code.trim(), invite_code: form.invite.trim(), birth_date: form.birth, timezone: form.tz, health_data_consent: true });
      setForm(EMPTY_ACCOUNT);
      if (saveSession(made)) return router.replace("/");
      setStep("email");
      setError(`Your account was created. ${BLOCKED} Allow it, then sign in.`);
    }, (e) => {
      const { text, signIn = false } = whyNoAccount(e);
      setError(text);
      setToSignIn(signIn);
      if (e.status === 401) {
        setAskCode(true);
        setCode("");
      }
    });
  }

  function restart() {
    setStep("email");
    setAskCode(false);
    setToSignIn(false);
    setForm(EMPTY_ACCOUNT);
    setCode("");
    setError(null);
    setNotice(null);
  }

  const another = <button type="button" className="quiet" disabled={busy} onClick={restart}>Use another email</button>;
  return (
    <main className={css.page}>
      <h1>{step === "form" ? "Create your account" : step === "none" ? "No account yet" : "Sign in to Iron Path"}</h1>
      {notice && <p className={css.notice} role="status">{notice}</p>}
      {step === "none" && (
        <div className={css.form}>
          <p role="status">There&apos;s no account for {to}. Check the spelling. To create one, you need an invite code.</p>
          <div className={css.more}>
            <button type="button" onClick={() => { setAskCode(false); setStep("form"); }}>Create an account</button>
            {another}
          </div>
        </div>
      )}
      {step === "form" && (toSignIn ? (
        <div className={css.form}>
          <p className={css.error} role="alert">{error}</p>
          <div className={css.more}>
            <button type="button" disabled={busy} onClick={() => void send("code")}>Get a new code and sign in</button>
            {another}
          </div>
        </div>
      ) : (
        <>
          <SignUpForm email={to} form={form} set={setForm} code={askCode ? code : null} setCode={setCode} error={error} busy={busy} submit={create} />
          <div className={css.form}>
            <div className={css.more}>
              {askCode && <button type="button" className="quiet" disabled={busy} onClick={() => void send("form")}>Send a new code</button>}
              {another}
            </div>
          </div>
        </>
      ))}
      {(step === "email" || step === "code") && (
        <form className={css.form} onSubmit={submit}>
          {step === "email" ? (
            <>
              <label htmlFor="email">Email</label>
              <input id="email" type="email" autoComplete="email" required maxLength={254} value={email}
                onChange={(e) => setEmail(e.target.value)} />
              <p>New here? You need an invite code.</p>
            </>
          ) : (
            <>
              <label htmlFor="code">6-digit code</label>
              <input id="code" className={css.code} inputMode="numeric" autoComplete="one-time-code" required pattern="\s*[0-9]{6}\s*"
                title="6 digits" autoFocus value={code} onChange={(e) => setCode(e.target.value)} />
            </>
          )}
          {error && <p className={css.error} role="alert">{error}</p>}
          <button type="submit" disabled={busy}>{step === "email" ? "Send me a code" : "Sign in"}</button>
        </form>
      )}
      {step === "code" && (
        <div className={css.form}>
          <div className={css.more}>
            <button type="button" className="quiet" disabled={busy} onClick={() => void send("code")}>Send a new code</button>
            {another}
          </div>
        </div>
      )}
    </main>
  );
}
