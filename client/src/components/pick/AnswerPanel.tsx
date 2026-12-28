import { useState } from "react";
import { Link } from "wouter";
import { useItem } from "@/hooks/use-run";
import type { ItemAnswer, RunSheet } from "@/lib/api";
import { isIn } from "@/lib/live-run";
import { reasonWords, shortName } from "@/lib/verdict-words";
import { Alert } from "./Alert";
import type { Open } from "./AnswerGrid";
import { Icon } from "./Icon";
import { JudgeSaid } from "./JudgeCard";

const LONG = 60; // characters; a longer expected answer is text to read, not a value to compare

type Props = { sheet: RunSheet; open: Open | null; live?: boolean; onDecide: (answerId: number, result: "right" | "wrong" | null) => Promise<void> };

function Result({ answer }: { answer: ItemAnswer }) {
  const mine = answer.decidedBy === "you" ? ", changed by you" : "";
  switch (answer.result) {
    case "right": return <p className="res good"><Icon name="yes" />Right{mine}</p>;
    case "wrong": return <p className="res bad"><Icon name="no" />Wrong{mine}</p>;
    case "unclear": return <p className="res">Unclear</p>;
    case "unchecked": return <p className="res mut">Not checked</p>;
    default: return <p className="res mut">No answer</p>;
  }
}

/** What the model said, why it was scored that way, and a way to correct it. */
export function AnswerPanel({ sheet, open, live, onDecide }: Props) {
  const model = sheet.models.find((m) => m.id === open?.modelId), number = sheet.items.findIndex((i) => i.id === open?.itemId) + 1;
  if (!open || !model || !number) {
    return (
      <>
        <h3>Open any answer</h3>
        <p className="mut">Pick a tile to read the question, what the model said, and why it was scored that way.</p>
      </>
    );
  }
  return <OneAnswer key={`${open.modelId}-${open.itemId}`} sheet={sheet} runId={model.runId} open={open} name={shortName(model.name)} number={number} live={live} onDecide={onDecide} />;
}

function OneAnswer({ sheet, runId, open, name, number, live, onDecide }: Props & { runId: number; open: Open; name: string; number: number }) {
  const { data, isError, isFetching, refetch } = useItem(runId, open.itemId);
  const [state, setState] = useState<"saving" | "failed" | null>(null);
  const answer = data?.answers.find((a) => a.modelId === open.modelId);
  const title = <h3><span className="mono">{name}</span> on question {number}</h3>;

  if (isError && !data) {
    return (
      <>
        {title}
        <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read this answer.</Alert>
      </>
    );
  }
  // While a run is going, what was read for another model's answer can be older than this one.
  const early = isFetching && answer?.status === "missing" && sheet.cells.some((c) => isIn(c) && c.modelId === open.modelId && c.itemId === open.itemId);
  if (!data || !answer || early) return <>{title}<p className="mut">Reading the answer</p></>;

  async function decide(result: "right" | "wrong" | null) {
    setState("saving");
    try {
      await onDecide(answer!.answerId!, result);
      setState(null);
    } catch {
      setState("failed");
    }
  }
  const { item } = data, { result } = answer, mine = answer.decidedBy === "you";
  const missing = result === "none", busy = state === "saving", other = result === "right" ? "wrong" as const : "right" as const;

  return (
    <>
      <Result answer={answer} />
      {title}
      <Text className="mut asked" text={item.question.replace(/^Q: /, "")} name="The question" long={400} />
      {item.context && <details className="doc"><summary>The document it was given</summary><Text className="out" text={item.context} name="The document" long={0} /></details>}
      {missing ? (
        <>
          <p className="why" style={{ marginTop: 14 }}>
            {answer.status === "failed" ? "The model could not answer this question." : "The run ended before the model reached this question."} It is not counted as wrong.
          </p>
          {answer.reason && <p className="mut" style={{ marginTop: 10, overflowWrap: "anywhere" }}>{answer.reason}</p>}
        </>
      ) : (
        <>
          {item.expected.length > LONG ? (
            <>
              <p className="ot">Expected</p>
              <Text className="out" text={item.expected} name="Expected answer" long={0} />
            </>
          ) : (
            <dl className="pair">
              <div><dt>Expected</dt><dd>{item.expected}</dd></div>
              <div><dt>Answered</dt><dd>{answer.found ? answer.found.slice(0, 200) : result === "right" ? item.expected : answer.answerId === null ? "Not recorded" : "No usable answer"}</dd></div>
            </dl>
          )}
          {!mine && result !== "right" && answer.reason && (
            <p className="why"><b>{result === "unclear" ? "Why it is unclear." : "What happened."}</b> {reasonWords(answer.reason)}</p>
          )}
          <p className="ot">The model’s own words</p>
          <Text className="out" text={answer.text || "It gave an empty answer."} name="Full answer" long={0} />
          {answer.status === "cut_off" && <p className="fine">It ran out of room, so its answer stops early.</p>}
          <JudgeSaid judged={answer.judged} />
          {live && result !== "unchecked" && <p className="fine" style={{ marginTop: 10 }}>You can {result === "unclear" ? "settle" : "correct"} this when the run ends.</p>}
          {!live && answer.answerId !== null && (result === "unclear" ? (
            <div className="choose">
              <button type="button" className="btn yes" disabled={busy} onClick={() => decide("right")}><Icon name="yes" />Right</button>
              <button type="button" className="btn no" disabled={busy} onClick={() => decide("wrong")}><Icon name="no" />Wrong</button>
            </div>
          ) : (
            // Never disabled, so the focus stays on it while it saves.
            <button type="button" className="link" aria-disabled={busy} onClick={() => !busy && decide(mine ? null : other)}>
              {mine ? "Undo your change" : `Score is wrong? Mark it ${other}`}
            </button>
          ))}
          {state === "failed" && <p className="warn" role="alert">Your change was not saved. Nothing changed; you can try it again.</p>}
          <p className="fine" style={{ marginTop: 6 }}><Link className="link inline" href="/guide?score=checks">How answers are checked</Link></p>
        </>
      )}
    </>
  );
}

/** Text from a person or a model, never read as HTML. Past `long` characters it scrolls in its own box. */
function Text({ text, name, className, long }: { text: string; name: string; className: string; long: number }) {
  if (text.length <= long) return <p className={className}>{text}</p>;
  return <div className={`${className} out`} tabIndex={0} role="region" aria-label={name}>{text}</div>;
}
