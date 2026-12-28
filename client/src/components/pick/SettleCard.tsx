import { useEffect, useState, type RefObject } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { itemKey, useItem } from "@/hooks/use-run";
import { getItem, type RunSheet, type Verdict } from "@/lib/api";
import { reasonWords, shortName } from "@/lib/verdict-words";
import { Alert } from "./Alert";
import type { Open } from "./AnswerGrid";
import { Icon } from "./Icon";

type Decide = (answerId: number, result: "right" | "wrong" | null) => Promise<void>;
type Props = {
  sheet: RunSheet; verdict: Verdict; queue: Open[]; heading: RefObject<HTMLHeadingElement>;
  onDecide: Decide; onSkip: (tile: Open) => void;
};

const same = (a: Open, b: Open) => a.modelId === b.modelId && a.itemId === b.itemId;

/** Which answers still need you: those not skipped first, then the skipped ones, the longest ago first. */
export function queueOf(v: Verdict, skipped: Open[]): Open[] {
  const all = v.needsYou.map(([modelId, itemId]) => ({ modelId, itemId }));
  return [...all.filter((t) => !skipped.some((s) => same(s, t))), ...skipped.filter((s) => all.some((t) => same(s, t)))];
}

/** "3 answers need you" is on the slab. This card takes them one at a time, and lists what you decided. */
export function SettleCard({ sheet, verdict, queue, heading, onDecide, onSkip }: Props) {
  const client = useQueryClient(), next = queue[1]?.itemId, runId = sheet.models.find((m) => m.id === queue[1]?.modelId)?.runId;
  // So the next question is there when you have decided this one.
  useEffect(() => {
    if (next && runId) client.prefetchQuery({ queryKey: itemKey(runId, next), queryFn: () => getItem(runId, next) });
  }, [client, runId, next]);

  const yours = sheet.cells.filter((c) => c.decidedBy === "you");
  if (queue.length) {
    return (
      <section className="card" aria-labelledby="settle">
        <div className="head">
          <h2 id="settle" ref={heading} tabIndex={-1}>Is this answer right?</h2>
          <span className="prog">{queue.length > 1 ? `${queue.length} left at most` : "The last one"}</span>
        </div>
        <Question key={`${queue[0].modelId}-${queue[0].itemId}`} sheet={sheet} at={queue[0]} onDecide={onDecide} onSkip={queue.length > 1 ? onSkip : null} />
        <Decisions sheet={sheet} onDecide={onDecide} />
      </section>
    );
  }
  if (!yours.length) return null;
  const left = Object.values(verdict.unclear).reduce((sum, n) => sum + n, 0), it = left > 1 ? "them" : "it";
  return (
    <section className="card" aria-labelledby="settle">
      <h2 id="settle" ref={heading} tabIndex={-1}>You settled {yours.length} answer{yours.length === 1 ? "" : "s"}</h2>
      <Decisions sheet={sheet} onDecide={onDecide} />
      {left > 0 && (
        <p className="mut" style={{ marginTop: 12 }}>
          {left} more {left > 1 ? "are" : "is"} unclear, but {left > 1 ? "they" : "it"} cannot change this {verdict.kind === "pick" ? "pick" : "verdict"}. You can still open {it} below.
        </p>
      )}
    </section>
  );
}

function Question({ sheet, at, onDecide, onSkip }: { sheet: RunSheet; at: Open; onDecide: Decide; onSkip: ((tile: Open) => void) | null }) {
  const model = sheet.models.find((m) => m.id === at.modelId)!;
  const { data, isError, refetch } = useItem(model.runId, at.itemId);
  const [state, setState] = useState<"saving" | "failed" | null>(null);
  const answer = data?.answers.find((a) => a.modelId === at.modelId);
  const name = shortName(model.name), number = sheet.items.findIndex((i) => i.id === at.itemId) + 1;

  if (isError && !data) {
    return <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read this answer.</Alert>;
  }
  if (!data || !answer) return <p className="mut settling">Reading the answer</p>;

  async function decide(result: "right" | "wrong") {
    if (state === "saving") return;
    setState("saving");
    try {
      await onDecide(answer!.answerId!, result);
    } catch {
      setState("failed");
    }
  }
  const { item } = data, busy = state === "saving", question = item.question.replace(/^Q: /, ""), long = question.length > 600;
  return (
    <div className="settle">
      <div>
        <p className="mut">Question {number} of {sheet.items.length}</p>
        <p className={`big-q${long ? " long-q" : ""}`} {...(long && { tabIndex: 0, role: "region", "aria-label": "The question" })}>{question}</p>
        {item.context && <details className="doc"><summary>The document it was given</summary><div className="out" tabIndex={0} role="region" aria-label="The document">{item.context}</div></details>}
        <div className="exp"><span>Expected</span><p className="value">{item.expected}</p></div>
        <p className="why" style={{ marginTop: 12 }}><b>Why it is unclear.</b> {reasonWords(answer.reason)}</p>
      </div>
      <div>
        <div className="said">
          <p className="ot"><span className="mono">{name}</span> said</p>
          <div className="out" tabIndex={0} role="region" aria-label="The answer in full"><Marked text={answer.text} words={item.expected} /></div>
        </div>
        {/* Never disabled, so the focus stays while a decision is saved. */}
        <div className="choose">
          <button type="button" className="btn yes" aria-disabled={busy} onClick={() => decide("right")}><Icon name="yes" />Right</button>
          <button type="button" className="btn no" aria-disabled={busy} onClick={() => decide("wrong")}><Icon name="no" />Wrong</button>
        </div>
        {onSkip && <button type="button" className="link" style={{ marginTop: 8 }} onClick={() => !busy && onSkip(at)}>Skip for now</button>}
        {state === "failed" && <p className="warn" role="alert">Your decision was not saved. Nothing changed; you can try it again.</p>}
      </div>
    </div>
  );
}

function Decisions({ sheet, onDecide }: { sheet: RunSheet; onDecide: Decide }) {
  const [failed, setFailed] = useState(false);
  const yours = sheet.cells.filter((c) => c.decidedBy === "you" && c.answerId !== null);
  if (!yours.length) return null;
  return (
    <>
      <ul className="donelist" style={{ marginTop: 14 }} aria-label="Your decisions">
        {yours.map((c) => {
          const right = c.result === "right", name = shortName(sheet.models.find((m) => m.id === c.modelId)!.name);
          const number = sheet.items.findIndex((i) => i.id === c.itemId) + 1;
          return (
            <li key={c.answerId}>
              <span className={`res ${right ? "good" : "bad"}`}><Icon name={right ? "yes" : "no"} />{right ? "Right" : "Wrong"}</span>
              <span className="which"><span className="mono">{name}</span> on question {number}</span>
              <button type="button" className="link" aria-label={`Undo ${name} on question ${number}`}
                onClick={() => { setFailed(false); onDecide(c.answerId!, null).catch(() => setFailed(true)); }}>Undo</button>
            </li>
          );
        })}
      </ul>
      {failed && <p className="warn" role="alert">That was not undone. Nothing changed; you can try it again.</p>}
    </>
  );
}

/** The expected words, marked where the model used them. A long number is found with or without its commas. */
function Marked({ text, words }: { text: string; words: string }) {
  const wanted = words.trim();
  if (!wanted) return <>{text}</>;
  const pattern = /^\d+$/.test(wanted) ? wanted.split("").join(",?") : wanted.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const letter = new RegExp("[\\p{L}\\p{N}]", "u");
  const edge = (side: string | undefined) => (side && letter.test(side) ? "[\\p{L}\\p{N}]" : "[^\\s\\S]");
  const found = new RegExp(`(?<!${edge(wanted[0])}|\\d[.,])(${pattern})(?!${edge(wanted[wanted.length - 1])}|[.,]\\d)`, "giu");
  return <>{text.split(found).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part))}</>;
}
