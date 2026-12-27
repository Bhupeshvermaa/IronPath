import type { Range } from "../lib/types";
import css from "./RangeBar.module.css";

export const whole = (x: number) => x.toLocaleString("en-IN");

/** The day's calories against today's target (canvas, 23 Dec 2026): only shown beside a target. The figures are the server's, only their places are worked out here.
 *  The scale is 135% of the target, or wider when the range is, so a very high day is never cut off (decided 27 Dec). */
export function RangeBar({ kcal, target, partial }: { kcal: Range; target: number; partial: boolean }) {
  const full = Math.max(target * 1.35, kcal.high, 1);
  const at = (x: number) => `${(x / full) * 100}%`;
  return (
    <div className={css.bar} role="img"
      aria-label={`Likely ${whole(kcal.low)} to ${whole(kcal.high)} kcal eaten${partial ? ", plus what isn't counted" : ""}, against a target of ${whole(target)} kcal`}>
      <div className={partial ? `${css.scale} ${css.room}` : css.scale}>
        <i className={css.band} style={{ left: at(kcal.low), width: at(kcal.high - kcal.low) }} />
        {partial && <i className={css.more} style={{ left: at(kcal.high) }} />}
        <i className={css.mark} style={{ left: at(kcal.value) }} />
        <i className={css.tick} style={{ left: at(target) }} />
      </div>
    </div>
  );
}
