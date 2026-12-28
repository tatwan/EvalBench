import { useMemo, useState, type KeyboardEvent, type SyntheticEvent } from "react";
import type { RunSheet, SheetCell, SheetItem, SheetModel, Verdict } from "@/lib/api";
import { inAskingOrder, isIn, type Asked } from "@/lib/live-run";
import { shortName, shortSpeed, sizeWords } from "@/lib/verdict-words";
import { Icon } from "./Icon";

export type Open = { modelId: number; itemId: number };
type Props = {
  sheet: RunSheet;
  verdict: Verdict;
  isOut: (modelId: number) => boolean;
  open: Open | null;
  onOpen: (tile: Open) => void;
  live?: boolean;
  current?: Asked; // the answer that is awaited now
};

const BLOCK = 10;       // tiles side by side
export const ALL_SHOWN = 20;   // questions; past this they are grouped
const LONGEST_FOUND = 8; // characters that fit in a tile

const keyOf = (modelId: number, itemId: number) => `${modelId}-${itemId}`;
const inBlocks = <T,>(all: T[]) => Array.from({ length: Math.ceil(all.length / BLOCK) }, (_, i) => all.slice(i * BLOCK, (i + 1) * BLOCK));

/** Best first, then smallest. A model without a score comes last. */
export function ranked(models: SheetModel[], v: Verdict): SheetModel[] {
  return [...models].sort((a, b) =>
    (v.scores[b.id] ?? -1) - (v.scores[a.id] ?? -1) || Number(b.id === v.pick) - Number(a.id === v.pick) || (a.sizeGb ?? Infinity) - (b.sizeGb ?? Infinity));
}

export function groupsOf(sheet: RunSheet): { name: string; items: SheetItem[] }[] {
  const results = new Map<number, Set<string>>(sheet.items.map((i) => [i.id, new Set()]));
  for (const c of sheet.cells) if (c.result !== "none") results.get(c.itemId)?.add(c.result);
  const only = (item: SheetItem, result: string) => results.get(item.id)!.size === 1 && results.get(item.id)!.has(result);
  const all = sheet.items.filter((i) => only(i, "right")), none = sheet.items.filter((i) => only(i, "wrong"));
  return [
    { name: "They disagree", items: sheet.items.filter((i) => !all.includes(i) && !none.includes(i)) },
    { name: "None got it right", items: none },
    { name: "All got it right", items: all },
  ].filter((g) => g.items.length);
}

function Tile({ cell, live, waits, model, item, number, isOpen, inTabOrder, onOpen }: {
  cell: SheetCell | undefined; live?: boolean; waits: "now" | "later" | null; model: SheetModel; item: SheetItem; number: number; isOpen: boolean; inTabOrder: boolean; onOpen: () => void;
}) {
  const result = cell?.result ?? "none", mine = cell?.decidedBy === "you";
  // Old runs of finding text kept only right or wrong.
  const unrecorded = !!cell && cell.answerId === null && !cell.found && !live;
  const found = cell?.found && cell.found.length <= LONGEST_FOUND ? cell.found : cell?.found ? "other" : unrecorded ? "wrong" : "none";
  const look = { right: "ok", wrong: "", unclear: "unk", unchecked: "err", none: "err" }[result];
  const says = {
    right: "right", wrong: unrecorded ? "wrong" : `wrong, ${cell?.found ? `answered ${cell.found.slice(0, 60)}` : "no usable answer"}`, unclear: "unclear",
    unchecked: "not checked", none: "no answer",
  }[result] + (mine ? ", changed by you" : "");
  const name = `${shortName(model.name)}, question ${number}`, expected = `expected ${item.expected.slice(0, 60)}`;
  // The same button before and after, so the focus stays on it when its answer comes in.
  if (waits) {
    return (
      <button type="button" disabled className={`cell ${waits === "now" ? "busy" : "pend"}`} data-tile={keyOf(model.id, item.id)}
        aria-label={`${name}: ${waits === "now" ? "being asked now" : "not asked yet"}, ${expected}`} />
    );
  }
  return (
    <button
      type="button" className={`cell ${look}${mine ? " mine" : ""}`} aria-pressed={isOpen} tabIndex={inTabOrder ? 0 : -1} onClick={onOpen}
      data-tile={keyOf(model.id, item.id)} aria-label={`${name}: ${says}, ${expected}`}
    >
      {result === "right" ? <Icon name="yes" /> : result === "unclear" ? <b>?</b> : result === "wrong" ? <><Icon name="no" /><span className="v">{mine ? "changed" : found}</span></> : "–"}
    </button>
  );
}

/** One group of questions, in blocks of ten. The whole group is one stop for Tab; the arrow keys move inside it. */
function Blocks({ sheet, verdict, isOut, open, onOpen, items, numbers, withScore, live, current }: Props & {
  items: SheetItem[]; numbers: Map<number, number>; withScore: boolean;
}) {
  const models = useMemo(() => (live ? inAskingOrder(sheet) : ranked(sheet.models, verdict)), [live, sheet, verdict]);
  const cells = useMemo(() => new Map(sheet.cells.map((c) => [keyOf(c.modelId, c.itemId), c])), [sheet.cells]);
  const [moved, setMoved] = useState<Open | null>(null);
  const has = (tile: Open | null) => !!tile && items.some((i) => i.id === tile.itemId);
  const waits = (modelId: number, itemId: number) => {
    const cell = live && cells.get(keyOf(modelId, itemId));
    return !cell || isIn(cell) ? null : current?.modelId === modelId && current.itemId === itemId ? "now" as const : "later" as const;
  };
  const first = models.flatMap((m) => items.map((i) => ({ modelId: m.id, itemId: i.id }))).find((t) => !waits(t.modelId, t.itemId));
  const at = has(moved) ? moved! : has(open) ? open! : first;

  function move(event: KeyboardEvent<HTMLDivElement>) {
    const step = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] }[event.key];
    const here = (event.target as HTMLElement).dataset.tile?.split("-").map(Number);
    if (!step || !here) return;
    event.preventDefault();
    const model = models[models.findIndex((m) => m.id === here[0]) + step[0]], item = items[items.findIndex((i) => i.id === here[1]) + step[1]];
    if (!model || !item || waits(model.id, item.id)) return;
    setMoved({ modelId: model.id, itemId: item.id });
    event.currentTarget.querySelector<HTMLElement>(`[data-tile="${keyOf(model.id, item.id)}"]`)?.focus();
  }

  return (
    <div onKeyDown={move}>
      {inBlocks(items).map((block, n) => (
        <table className="g" key={block[0].id}>
          <caption className="sr">Answers by model, questions {numbers.get(block[0].id)} to {numbers.get(block[block.length - 1].id)}. The arrow keys move between answers.</caption>
          <thead>
            <tr>
              <th className="who" scope="col">Model</th>
              <th className="sc" scope="col">{withScore && n === 0 ? "Right" : <span className="sr">Right</span>}</th>
              {block.map((item) => (
                <th key={item.id} scope="col" title={item.question}>{numbers.get(item.id)}<b>{item.expected.split("\n")[0]}</b></th>
              ))}
              {Array.from({ length: items.length > BLOCK ? BLOCK - block.length : 0 }, (_, i) => <td key={i} />)}
            </tr>
          </thead>
          <tbody>
            {models.map((m) => (
              <tr key={m.id} className={[verdict.pick === m.id && "best", isOut(m.id) && "out", current?.modelId === m.id && "now"].filter(Boolean).join(" ")}>
                <th className="who mono" scope="row">
                  <span>{shortName(m.name)}</span>
                  <small>{[m.sizeGb ? sizeWords(m.sizeGb) : m.cloud ? "cloud" : null, current?.modelId === m.id ? "answering" : shortSpeed(m)].filter(Boolean).join(", ")}</small>
                </th>
                <td className="sc">{withScore && n === 0 ? verdict.scores[m.id] ?? "–" : ""}</td>
                {block.map((item) => (
                  <td key={item.id}>
                    <Tile
                      cell={cells.get(keyOf(m.id, item.id))} live={live} waits={waits(m.id, item.id)} model={m} item={item} number={numbers.get(item.id)!}
                      isOpen={open?.modelId === m.id && open.itemId === item.id} inTabOrder={at?.modelId === m.id && at.itemId === item.id}
                      onOpen={() => { setMoved(null); onOpen({ modelId: m.id, itemId: item.id }); }}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ))}
    </div>
  );
}

export function AnswerGrid(props: Props) {
  const { sheet, live } = props;
  const numbers = useMemo(() => new Map(sheet.items.map((item, i) => [item.id, i + 1])), [sheet.items]);
  // Grouped once: a score you correct must not move its question away from under you.
  // While a run is going nobody knows the groups yet, so they are made when it ends.
  const [groups, setGroups] = useState<ReturnType<typeof groupsOf> | null>(null);
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const grouped = !live && sheet.items.length > ALL_SHOWN;
  if (grouped !== !!groups) {
    const now = grouped ? groupsOf(sheet) : null;
    setGroups(now);
    setOpened(now ? { [now[0].name]: true } : {});
  }
  const has = (result: string) => sheet.cells.some((c) => c.result === result && (!live || isIn(c)));

  return (
    <section className="card" aria-labelledby="every-answer">
      <div className="head">
        <h2 id="every-answer">Every answer</h2>
        <div className="key">
          <span><i className="ok"><Icon name="yes" /></i>Right</span>
          <span><i><Icon name="no" /></i><b className="plain">Wrong<span className="wide">, with what it answered</span></b></span>
          {has("unclear") && <span><i className="unk">?</i>Unclear</span>}
          {(has("none") || has("unchecked")) && <span><i className="err">–</i>{has("none") ? "No answer" : "Not checked"}</span>}
        </div>
      </div>
      {!groups && <Blocks {...props} items={sheet.items} numbers={numbers} withScore />}
      {groups?.map(({ name, items }, i) => (
        <details
          key={name} className="group" open={!!opened[name]}
          onToggle={(e: SyntheticEvent<HTMLDetailsElement>) => { const open = e.currentTarget.open; setOpened((was) => ({ ...was, [name]: open })); }}
        >
          <summary>{name}, {items.length} question{items.length === 1 ? "" : "s"}</summary>
          {opened[name] && <Blocks {...props} items={items} numbers={numbers} withScore={i === 0} />}
        </details>
      ))}
    </section>
  );
}
