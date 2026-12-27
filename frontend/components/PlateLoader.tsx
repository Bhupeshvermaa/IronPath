import { BARS, canAdd, MOST, PLATES, sideOf, withPlate } from "../lib/plates";
import { said } from "../lib/sets";
import css from "./PlateLoader.module.css";

/** plates: on each side, heaviest first. counted: false until the user loads a plate or says it is just the bar, so an untouched bar is never a weight. */
export type Loaded = { bar: number; plates: number[]; counted: boolean };
export const totalOf = ({ bar, plates, counted }: Loaded) => (counted ? bar + 2 * sideOf(plates) : null);

/** This weight beside the coach's, both in kg and both in total. It only informs. */
export function CoachLine({ kg, coach }: { kg: number; coach: number }) {
  const off = kg - coach;
  return <p className={off > 0 ? `${css.beside} ${css.over}` : css.beside}>{off === 0 ? "Same as coach" : `${said(Math.abs(off))} kg ${off > 0 ? "over" : "under"} coach`}</p>;
}

/** A barbell the user loads by tapping plates. coach: the total to compare with, or null when there is none to show. */
export function PlateLoader({ loaded, coach, put }: { loaded: Loaded; coach: number | null; put: (l: Loaded) => void }) {
  const { bar, plates, counted } = loaded;
  const total = totalOf(loaded);
  const each = !counted ? "Tap a plate, or Just the bar" : plates.length ? `${said(sideOf(plates))} kg on each side` : "Empty bar";
  const other = BARS.find((b) => b !== bar)!;
  return (
    <div className={css.loader} role="group" aria-label="Load the bar">
      <div className={`${css.head} ${css.top}`}>
        <div aria-live="polite" className={css.words}>
          {total === null ? <p className={css.none}>Nothing loaded</p> : <p className={css.total}>{said(total)} <span>kg</span></p>}
          <p className={css.muted}>{each}</p>
          {total !== null && coach !== null && <CoachLine kg={total} coach={coach} />}
        </div>
        <button type="button" className={css.link} aria-label={`${bar} kg bar, change to ${other} kg`} onClick={() => put({ ...loaded, bar: other })}>{bar} kg bar, change</button>
      </div>
      <Bar plates={plates} label={counted ? `${bar} kg bar, ${plates.length ? each : "empty"}` : `${bar} kg bar, nothing loaded yet`} />
      <div className={css.head}>
        <p className={css.muted}>Tap a plate to add it to both sides</p>
        <button type="button" className={css.link} aria-label="Take one off: remove the lightest pair" disabled={!plates.length}
          onClick={() => put({ ...loaded, plates: plates.slice(0, -1), counted: plates.length > 1 })}>Take one off</button>
      </div>
      <div className={css.rack}>
        {PLATES.map((p) => (
          <button key={p} type="button" aria-label={`Add ${p} kg to each side`} disabled={!canAdd(plates, p)} onClick={() => put({ bar, plates: withPlate(plates, p), counted: true })}>{p}</button>
        ))}
      </div>
      {!plates.length && <button type="button" className="quiet" aria-pressed={counted} onClick={() => put({ ...loaded, counted: !counted })}>Just the bar</button>}
      {PLATES.some((p) => !canAdd(plates, p)) && <p className={css.muted}>At most {MOST.plates} plates and {MOST.side} kg on each side here. For more, type the weight.</p>}
    </div>
  );
}

const TALL: Record<number, number> = { 20: 138, 15: 124, 10: 110, 5: 88, 2.5: 72, 1.25: 58 };
const THICK: Record<number, number> = { 20: 22, 15: 19, 10: 17, 5: 14, 2.5: 12, 1.25: 11 };
/** One end of the bar, with the canvas's own sizes. A picture only: every number in it is also in the words. */
function Bar({ plates, label }: { plates: number[]; label: string }) {
  let x = 104;
  const discs = plates.map((p, i) => {
    const same = plates.filter((q) => q === p).length;
    const [h, w, at] = [TALL[p], TALL[p] * 0.42, x];
    x += THICK[p] + 9;
    return { h, w, at, thick: THICK[p], words: plates[i + 1] === p ? "" : same > 1 ? `${same}×${p}` : String(p), size: p < 2 ? 10 : p < 5 || same > 1 ? 11.5 : 14 };
  });
  const front = plates.length ? x - 9 : 104;
  return (
    <svg className={css.bar} role="img" aria-label={label} viewBox="0 0 390 140">
      <rect className={css.shaft} x="0" y="64" width="96" height="12" />
      <rect className={css.mid} x="70" y="43" width="22" height="54" rx="11" ry="27" />
      <ellipse className={css.light} cx="93" cy="70" rx="11" ry="27" />
      <rect className={css.mid} x="93" y="60" width="250" height="20" />
      {discs.map(({ h, w, at, thick }, i) => (
        <g key={i}>
          <rect className={css.side} x={at - w / 2} y={70 - h / 2} width={w + thick} height={h} rx={w / 2} ry={h / 2} />
          <ellipse className={css.face} cx={at + thick} cy="70" rx={w / 2 - 1} ry={h / 2 - 1} />
        </g>
      ))}
      <rect className={css.mid} x={front - 3} y="60" width={342 - front} height="20" rx="5" ry="10" />
      {/* After all the plates, so the next one never covers half a number */}
      {discs.map(({ h, at, thick, words, size }, i) => words && <text key={i} x={at + thick} y={70 + h / 2 - 7} fontSize={size}>{words}</text>)}
      <ellipse className={css.end} cx="339" cy="70" rx="5" ry="10" />
    </svg>
  );
}
