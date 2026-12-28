import { expect, test } from "@playwright/test";
import { axes, nameSize, placeDots, type Dot } from "@/lib/map-layout";
import { SEVEN, sheetOf, verdictOf } from "./fixtures";

const WIDTHS = [360, 390, 700, 1100, 1300, 1440];

/** The box a name takes up, measured generously: JetBrains Mono is 0.6 em wide. */
function box(d: Dot, width: number) {
  const size = nameSize(width), w = d.label!.text.length * size * 0.6;
  const left = { start: d.label!.x, middle: d.label!.x - w / 2, end: d.label!.x - w }[d.label!.anchor];
  return { left, right: left + w, top: d.label!.y - size * 0.8, bottom: d.label!.y + size * 0.2 };
}

function expectNoOverlap(dots: Dot[], width: number) {
  const boxes = dots.filter((d) => d.label).map((d) => ({ name: d.label!.text, ...box(d, width) }));
  for (const [i, a] of boxes.entries()) {
    expect(a.left, `${a.name} at ${width}`).toBeGreaterThanOrEqual(0);
    expect(a.top, `${a.name} at ${width}, under the caption`).toBeGreaterThanOrEqual(6);
    for (const tick of [38, 188, 338]) {
      expect(a.left >= 40 || a.bottom <= tick - 8 || a.top >= tick + 6, `${a.name} over a number at ${width}`).toBe(true);
    }
    expect(a.right, `${a.name} at ${width}`).toBeLessThanOrEqual(640);
    for (const b of boxes.slice(i + 1)) {
      const apart = a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
      expect(apart, `${a.name} and ${b.name} overlap at ${width}`).toBe(true);
    }
  }
}

test("the prototype's seven models are all named, and no names overlap", () => {
  const sheet = sheetOf(SEVEN), v = verdictOf(sheet, { wording: "matches", pick: 2, runnerUp: 3 });
  for (const width of WIDTHS) {
    const dots = placeDots(sheet, v, width);
    expectNoOverlap(dots, width);
    expect(dots.filter((d) => d.label).length, `at ${width}`).toBe(7);
    expect(dots.map((d) => d.label!.text)).toContain("gpt-5.4-nano (cloud)");
  }
});

test("past eight models only the pick, the runner-up and the cloud models are named", () => {
  const names = Array.from({ length: 20 }, (_, i) => i);
  const sheet = sheetOf(names.map((i) => [
    `model-${i}:7b`, i === 19 ? null : 0.5 + i, 40 + (i * 37) % 60, "1".repeat(i % 11) + "0".repeat(10 - (i % 11)), { cloud: i === 19 }]));
  const v = verdictOf(sheet, { wording: "just", pick: 11, runnerUp: 10 });
  for (const width of WIDTHS) {
    const dots = placeDots(sheet, v, width);
    expect(dots).toHaveLength(20);
    expectNoOverlap(dots, width);
    expect(dots.filter((d) => d.label).map((d) => d.modelId).sort((a, b) => a - b)).toEqual([10, 11, 20]);
  }
});

test("no name stands under the pick's dot, which would hide it", () => {
  const sheet = sheetOf(Array.from({ length: 20 }, (_, i) => [
    `model-number-${i + 1}:${i + 1}b`, 0.5 + i, 200 - 9 * i, "1".repeat(i % 10) + "0".repeat(10 - (i % 10))]));
  for (const width of WIDTHS) {
    const dots = placeDots(sheet, verdictOf(sheet, { wording: "just", pick: 10, runnerUp: 20 }), width), pick = dots.find((d) => d.modelId === 10)!;
    expect(pick.label).not.toBeNull();
    for (const d of dots.filter((d) => d.label && d !== pick)) {
      const b = box(d, width);
      expect(b.right <= pick.x - pick.r || b.left >= pick.x + pick.r || b.bottom <= pick.y - pick.r || b.top >= pick.y + pick.r, `${d.label!.text} at ${width}`).toBe(true);
    }
  }
});

test("models at the same place never have overlapping names", () => {
  const sheet = sheetOf(Array.from({ length: 8 }, (_, i) => [`the-same-place-${i}:7b`, 4, 60, "1111100000"]));
  const v = verdictOf(sheet, { wording: "matches", pick: 1, runnerUp: 2 });
  for (const width of WIDTHS) {
    const dots = placeDots(sheet, v, width);
    expectNoOverlap(dots, width);
    expect(dots.find((d) => d.modelId === 1)!.label).not.toBeNull();
  }
});

test("a very long name is shortened in the middle and stays on the map", () => {
  const sheet = sheetOf([["an-organisation-with-a-long-name/a-model-with-an-even-longer-name-q4_K_M:release", 2, 60, "11"], ["b", 7, 20, "10"]]);
  for (const width of WIDTHS) {
    const dots = placeDots(sheet, verdictOf(sheet, { pick: 1, runnerUp: 2 }), width);
    expectNoOverlap(dots, width);
    expect(dots[0].label!.text).toMatch(/^an-org.*….*release$/);
  }
});

test("height is right answers, across is speed, area is size", () => {
  const sheet = sheetOf([["big", 8, 50, "1111"], ["small", 2, 100, "1000"], ["none", 4, 25, "0000"]]);
  const [big, small, none] = placeDots(sheet, verdictOf(sheet, { pick: 1, runnerUp: 2 }), 1440);
  expect(big.y).toBeLessThan(small.y);
  expect(small.y).toBeLessThan(none.y);
  expect(small.x - none.x).toBeCloseTo((big.x - none.x) * 3, 5);
  expect(big.r / small.r).toBeCloseTo(2, 5);
});

test("a model without a speed has no place, and one without a size still does", () => {
  const sheet = sheetOf([["no speed", 8, null, "1111"], ["no size", null, 100, "1000"]]);
  const dots = placeDots(sheet, null, 1440);
  expect(dots.map((d) => d.modelId)).toEqual([2]);
  expect(dots[0].r).toBeGreaterThan(0);
});

test("the dashed reach shows how far unclear answers could lift a model, only while waiting", () => {
  const sheet = sheetOf([["a", 2, 50, "1111111u0u"], ["b", 7, 40, "1111111000"]]);
  const waiting = placeDots(sheet, verdictOf(sheet, { kind: "waiting", wording: "waiting", needsYou: [[1, 108]] }), 1440);
  const whole = axes(sheet, 1440).y;
  expect(waiting[0].reach).toBeCloseTo(whole(9), 5);
  expect(waiting[1].reach).toBeUndefined();
  expect(placeDots(sheet, verdictOf(sheet, { pick: 1, runnerUp: 2 }), 1440)[0].reach).toBeUndefined();
});

test("the axes have whole numbers and few of them", () => {
  for (const [count, top] of [[1, 3.2], [3, 18], [10, 201], [100, 97], [20, 4000]]) {
    const sheet = sheetOf([["a", 1, top, "1".repeat(count)]]);
    const { rights, speeds } = axes(sheet, 1440);
    expect(rights.every(Number.isInteger)).toBe(true);
    expect([rights[0], rights[rights.length - 1]]).toEqual([0, count]);
    expect(speeds.length, `up to ${top}`).toBeGreaterThanOrEqual(2);
    expect(speeds.length, `up to ${top}`).toBeLessThanOrEqual(6);
  }
});
