import Link from "next/link";
import css from "./Back.module.css";

/** The header of a page opened from another one (canvas, 23 Dec 2026): the way back, the title and, on the right, the moment it is about. */
export const Back = ({ href, title, when }: { href: string; title: string; when?: string }) => (
  <header className={css.head}>
    <Link className={css.back} href={href} aria-label="Back">
      <svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 4l-6 6 6 6" /></svg>
    </Link>
    <div className={css.words}><h1>{title}</h1>{when && <p>{when}</p>}</div>
  </header>
);
