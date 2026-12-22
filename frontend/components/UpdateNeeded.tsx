import css from "./card.module.css";

/** Shown in place of anything this version does not know. It never guesses. */
export function UpdateNeeded({ title }: { title: string }) {
  return (
    <section className={css.card} aria-label={title}>
      <h2>{title}</h2>
      <p className={css.main}>Update needed</p>
      <p className={css.note}>This version of the app can&apos;t show this. Reload the page to get the newest one.</p>
    </section>
  );
}
