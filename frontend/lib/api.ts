// The only file that talks to the API. The browser calls it directly, so health data never passes the Next.js server.
import type { Session } from "./session";
import type { Dashboard } from "./types";

const BASE = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "") + "/api/v1";
const TIMEOUT_MS = 15_000;

/** status 0: no answer (offline, server down, or an unexpected 500, which the browser reports as a CORS error). */
export class ApiError extends Error {
  constructor(readonly status: number, readonly detail: string = "") {
    super(`API ${status}`);
  }
}

async function call(method: string, path: string, { token, body }: { token?: string; body?: unknown } = {}): Promise<unknown> {
  let res: Response;
  try {
    res = await fetch(BASE + path, {
      method,
      headers: {
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      credentials: "omit",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new ApiError(0);
  }
  const data = res.status === 204 ? null : await res.json().catch(() => undefined);
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | undefined)?.detail;
    throw new ApiError(res.status, typeof detail === "string" ? detail : "");
  }
  if (data === undefined) throw new ApiError(0);
  return data;
}

export const requestCode = (email: string) => call("POST", "/auth/code", { body: { email } });
export const login = (email: string, code: string) => call("POST", "/auth/login", { body: { email, code } }) as Promise<Session>;
export const logout = (token: string) => call("POST", "/auth/logout", { token });

/** Thrown when the answer is not one this version can read. */
export class UnreadableAnswer extends Error {}

export async function dashboard(token: string): Promise<Dashboard> {
  const got = (await call("GET", "/dashboard", { token })) as Partial<Dashboard> | null;
  const c = got?.cards;
  // A missing safety card must never look like "no safety hold".
  if (typeof got?.local_date !== "string" || !c || !("safety" in c) || !c.today || !c.food) throw new UnreadableAnswer();
  return got as Dashboard;
}
