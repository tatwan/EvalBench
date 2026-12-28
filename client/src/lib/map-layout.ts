/**
 * Where everything on the map goes: right answers up, speed across, dot area by size.
 * The drawing is 640 by 400 and scales with the page, so names are drawn larger on a small screen.
 */
import type { RunSheet, SheetModel, Verdict } from "@/lib/api";
import { shortName } from "@/lib/verdict-words";

type Anchor = "start" | "middle" | "end";
export type Label = { text: string; x: number; y: number; anchor: Anchor };
export type Dot = {
  modelId: number;
  x: number;
  y: number;
  r: number;
  label: Label | null;
  reach?: number; // how high it would be if all its unclear answers are right; only while they matter
};
type Box = { left: number; right: number; top: number; bottom: number };

const LEFT = 46, RIGHT = 612, TOP = 38, BOTTOM = 338, WIDE = 640;
const ALL_NAMED = 8;
const LETTER = 0.6; // of the font size: JetBrains Mono is this wide

/** The size of a model's name in the drawing. The same steps as .map .nm in components.css. */
export function nameSize(width: number): number {
  return width <= 560 ? 24 : width <= 860 ? 17.5 : width <= 1240 ? 19.5 : width <= 1400 ? 17.5 : 15;
}

export function axes(sheet: RunSheet, width: number) {
  const count = sheet.items.length;
  const top = Math.max(1, ...sheet.models.map((m) => m.tps ?? 0)), end = top * 1.18;
  const most = width <= 560 ? 4 : 5;
  const steps = [1, 2, 5].flatMap((n) => [0.1, 1, 10, 100, 1000, 10000].map((ten) => n * ten)).sort((a, b) => a - b);
  const step = steps.find((s) => (end * 0.97) / s < most + 1) ?? end;
  const speeds = Array.from({ length: Math.floor((end * 0.97) / step) }, (_, i) => Number(((i + 1) * step).toPrecision(6)));
  return {
    x: (tps: number) => LEFT + (tps / end) * (RIGHT - 6 - LEFT),
    y: (right: number) => BOTTOM - (right / Math.max(1, count)) * (BOTTOM - TOP),
    rights: count >= 4 ? [0, Math.round(count / 2), count] : [0, count],
    speeds, left: LEFT, right: RIGHT,
  };
}

const meet = (a: Box, b: Box) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

function boxOf({ text, x, y, anchor }: Label, size: number): Box {
  const w = text.length * size * LETTER;
  const left = anchor === "start" ? x : anchor === "end" ? x - w : x - w / 2;
  return { left, right: left + w, top: y - size * 0.8, bottom: y + size * 0.2 };
}

/** Cut in the middle: the maker is at the start of a name and the version at its end. */
function fit(name: string, most: number): string {
  if (name.length <= most) return name;
  const half = Math.floor((most - 1) / 2);
  return `${name.slice(0, half)}…${name.slice(-half)}`;
}

/** Every place a name may stand, the best first: beside its dot, over it, under it, then a little further off. */
function places(dot: Dot, text: string, size: number): Label[] {
  const { x, y, r } = dot, gap = r + 8, middle = y + size * 0.33;
  const out: Label[] = [
    { text, x: x + gap, y: middle, anchor: "start" }, { text, x: x - gap, y: middle, anchor: "end" },
    { text, x, y: y - r - 7, anchor: "middle" }, { text, x, y: y + r + size, anchor: "middle" },
    { text, x: x + r + 3, y: y - 5, anchor: "start" }, { text, x: x - r - 3, y: y - 5, anchor: "end" },
  ];
  for (const shift of [0.7, -0.7, 1.4, -1.4]) {
    out.push({ text, x: x + gap - 2, y: middle + shift * size, anchor: "start" }, { text, x: x - gap + 2, y: middle + shift * size, anchor: "end" });
  }
  for (const far of [0, 1.1, 2.2]) {
    for (const anchor of ["start", "end", "middle"] as const) {
      const at = anchor === "start" ? x - r : anchor === "end" ? x + r : x;
      out.push({ text, x: at, y: y + r + size * (1 + far), anchor }, { text, x: at, y: y - r - 7 - size * far, anchor });
    }
  }
  return out;
}

type Wanted = { dot: Dot; text: string };

/** Names in this order, each in its best free place. One that has none is left out. */
function place(order: Wanted[], dots: Dot[], size: number, taken: Box[], numbers: Box[]) {
  const found = new Map<number, Label>(), boxes: Box[] = [];
  let cost = 0;
  for (const { dot, text } of order) {
    let best = null as { label: Label; box: Box; cost: number } | null;
    places(dot, text, size).forEach((label, rank) => {
      const box = boxOf(label, size);
      if (box.left < 2 || box.right > WIDE - 2 || box.top < 6 || numbers.some((b) => meet(b, box)) || box.bottom > 352 || boxes.some((b) => meet(b, box))) return;
      // Nothing may run into the pick: its dot could hide the name.
      const pick = order[0].dot;
      if (dot !== pick && meet({ left: pick.x - pick.r, right: pick.x + pick.r, top: pick.y - pick.r, bottom: pick.y + pick.r }, box)) return;
      const covered = dots.filter((d) => d !== dot && meet({ left: d.x - d.r, right: d.x + d.r, top: d.y - d.r, bottom: d.y + d.r }, box)).length;
      const score = rank + 12 * covered + 14 * taken.filter((b) => meet(b, box)).length;
      if (!best || score < best.cost) best = { label, box, cost: score };
    });
    if (!best) { cost += 1000; continue; }
    boxes.push(best.box);
    found.set(dot.modelId, best.label);
    cost += best.cost;
  }
  return { found, cost };
}

/** Which end of the bar's line has room for its name. */
export function barLabel(sheet: RunSheet, v: Verdict | null, dots: Dot[], width: number): { x: number; y: number; anchor: Anchor } {
  const y = axes(sheet, width).y(v?.barCount ?? 0) - 7;
  const right: Label = { text: "your bar", x: RIGHT, y, anchor: "end" }, left: Label = { ...right, x: LEFT + 6, anchor: "start" };
  const hits = (label: Label) => {
    const box = boxOf(label, nameSize(width));
    return dots.filter((d) => meet({ left: d.x - d.r, right: d.x + d.r, top: d.y - d.r, bottom: d.y + d.r }, box)).length;
  };
  return hits(right) <= hits(left) ? right : left;
}

/** While a run is `live`, every model has a dot, at zero until its first answer, and none has a name yet. */
export function placeDots(sheet: RunSheet, v: Verdict | null, width: number, live = false): Dot[] {
  const { x, y, rights } = axes(sheet, width), size = nameSize(width);
  const numbers = rights.map((n) => ({ left: 0, right: LEFT - 6, top: y(n) - 9, bottom: y(n) + 7 })); // no name may cover these
  const count = (id: number, result: string) => sheet.cells.filter((c) => c.modelId === id && c.result === result).length;
  const biggest = Math.max(4, ...sheet.models.map((m) => m.sizeGb ?? 0));
  const shown = sheet.models.filter((m) => live || !!m.tps);
  const dots = shown.map((m): Dot => {
    const r = m.sizeGb ? Math.max(10, 32 * Math.sqrt(m.sizeGb / biggest)) : 10;
    const right = count(m.id, "right"), unclear = v?.kind === "waiting" && !m.cloud ? count(m.id, "unclear") : 0;
    return {
      modelId: m.id, x: m.tps ? x(m.tps) : LEFT + r, y: y(right), label: null, r,
      ...(unclear ? { reach: y(right + unclear) } : {}),
    };
  });

  if (live) return dots;

  // With many models the names would cover the dots. The table has them all.
  const important = (m: SheetModel) => m.id === v?.pick || m.id === v?.runnerUp || m.cloud;
  const most = width <= 560 ? 23 : 31;
  let order: Wanted[] = shown.flatMap((m, i) => (sheet.models.length <= ALL_NAMED || important(m)
    ? [{ dot: dots[i], text: m.cloud ? `${fit(shortName(m.name), most - 8)} (cloud)` : fit(shortName(m.name), most), first: m.id === v?.pick ? 0 : important(m) ? 1 : 2 }]
    : [])).sort((a, b) => a.first - b.first);

  const bar = v?.barCount ? barLabel(sheet, v, dots, width) : null;
  const taken = bar ? [boxOf({ text: "your bar", ...bar }, size)] : [];
  // Whoever is placed first gets the best place, so try other orders. The pick always stays first.
  let best = place(order, dots, size, taken, numbers);
  for (let i = 0; i < 40 && order.length > 2; i++) {
    const moved = order[2 + (i % (order.length - 2))];
    order = [order[0], moved, ...order.slice(1).filter((w) => w !== moved)];
    const attempt = place(order, dots, size, taken, numbers);
    if (attempt.cost < best.cost) best = attempt;
  }
  for (const dot of dots) dot.label = best.found.get(dot.modelId) ?? null;
  return dots;
}
