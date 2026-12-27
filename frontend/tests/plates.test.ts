// The sums behind the plate loader, and the bar remembered for each exercise and user.
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { canAdd, keepBar, lastBar, PLATES, platesFor, sideOf, withPlate } from "../lib/plates";

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("the plates for a weight", () => {
  test.each([[20, 20, []], [15, 15, []], [22.5, 20, [1.25]], [45, 20, [10, 2.5]], [100, 20, [20, 20]], [97.5, 20, [20, 15, 2.5, 1.25]], [35, 15, [10]], [180, 20, [20, 20, 20, 20]]])(
    "%s kg on a %s kg bar", (total, bar, plates) => {
      expect(platesFor(total, bar)).toEqual(plates);
      expect(bar + 2 * sideOf(plates)).toBe(total);
    });
  test.each([[47.3, 20], [46, 20], [15, 20], [0, 20], [21.25, 20], [182.5, 20], [500, 20], [177.5, 20], [Number.NaN, 20]])("%s kg on a %s kg bar: null, never the nearest", (total, bar) => {
    const got = platesFor(total, bar);
    if (total === 177.5) expect(got).toEqual([20, 20, 20, 15, 2.5, 1.25]);
    else expect(got).toBeNull();
  });
});

test("a plate is put heaviest first, and at most 7 plates and 80 kg stand on each side", () => {
  expect([2.5, 20, 10, 10].reduce<number[]>(withPlate, [])).toEqual([20, 10, 10, 2.5]);
  expect(canAdd([20, 20, 20], 20)).toBe(true);
  expect(canAdd([20, 20, 20, 1.25], 20)).toBe(false);
  expect(canAdd(Array(6).fill(1.25), 1.25)).toBe(true);
  expect(canAdd(Array(7).fill(1.25), 1.25)).toBe(false);
  expect(PLATES).toEqual([20, 15, 10, 5, 2.5, 1.25]);
});

describe("the bar last used", () => {
  test("20 kg until another is kept, for each exercise and user apart", () => {
    expect(lastBar("u1", "Back squat")).toBe(20);
    keepBar("u1", "Back squat", 15);
    keepBar("u1", "Bench press", 20);
    expect([lastBar("u1", "Back squat"), lastBar("u1", "Bench press"), lastBar("u2", "Back squat")]).toEqual([15, 20, 20]);
  });
  test.each(["{", "null", "7", '{"Back squat":12}', '{"Back squat":"15"}'])("something unreadable is 20 kg: %s", (text) => {
    localStorage.setItem("ironpath.bars.u1", text);
    expect(lastBar("u1", "Back squat")).toBe(20);
    expect(lastBar("u1", "constructor")).toBe(20);
  });
  test("a device that can't store it says nothing", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("full"); });
    expect(() => keepBar("u1", "Back squat", 15)).not.toThrow();
    expect(lastBar("u1", "Back squat")).toBe(20);
  });
});
