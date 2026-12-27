// Loading a barbell: plates in pairs on a 20 or 15 kg bar (design C, 19 Dec 2026). All in kg, and the total has the bar in it.
export const PLATES = [20, 15, 10, 5, 2.5, 1.25]; // binary fractions, so sums are exact
export const BARS = [20, 15];
export const MOST = { plates: 7, side: 80 }; // on each side, as drawn on the canvas: for more, the weight is typed

export const sideOf = (plates: number[]) => plates.reduce((all, p) => all + p, 0);
export const canAdd = (plates: number[], p: number) => plates.length < MOST.plates && sideOf(plates) + p <= MOST.side;
/** Heaviest first, as they stand on the bar: the last one is the lightest and comes off first. */
export const withPlate = (plates: number[], p: number) => [...plates, p].sort((a, b) => b - a);

/** The plates on each side that make exactly this total, or null. Never the nearest weight. */
export function platesFor(total: number, bar: number): number[] | null {
  let left = (total - bar) / 2;
  const plates: number[] = [];
  for (const p of PLATES) while (left >= p) {
    plates.push(p);
    left -= p;
  }
  return left === 0 && plates.length <= MOST.plates && sideOf(plates) <= MOST.side ? plates : null;
}

/** The bar last saved with an exercise, on this device and for this user alone. */
const PREFIX = "ironpath.bars.";
function kept(user: string): Record<string, unknown> {
  try {
    const got: unknown = JSON.parse(localStorage.getItem(PREFIX + user) ?? "{}");
    return got && typeof got === "object" ? (got as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}
export function lastBar(user: string, exercise: string): number {
  const bar = kept(user)[exercise];
  return BARS.find((b) => b === bar) ?? BARS[0];
}
export function keepBar(user: string, exercise: string, bar: number): void {
  try {
    localStorage.setItem(PREFIX + user, JSON.stringify({ ...kept(user), [exercise]: bar }));
  } catch { /* only a convenience: the set itself is saved */ }
}
