import type { ReactNode } from "react";

/** Training pages are always dark ("Gym night"). It is in the page itself, so a page opened without signal starts dark too. */
export default function Layout({ children }: { children: ReactNode }) {
  return <div className="night">{children}</div>;
}
