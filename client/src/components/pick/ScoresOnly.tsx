import { useRef, useState, type RefObject } from "react";
import { Link } from "wouter";
import type { RunSheet, Verdict } from "@/lib/api";
import type { LiveRun } from "@/lib/live-run";
import { verdictWords } from "@/lib/verdict-words";
import { JudgeCard } from "./JudgeCard";
import { LiveWords, MoreFromRun, Problems, againAddress, dayOf, goneWords, isPair } from "./RunParts";
import { ScoreStrip } from "./ScoreStrip";
import { ScoreTable } from "./ScoreTable";
import { SideBySide } from "./SideBySide";
import { Slab, VerdictWords } from "./Slab";

const NOUNS: Partial<Record<RunSheet["task"], string>> = { translation: "sentence", summarization: "article" };
const CAPTIONS: Partial<Record<RunSheet["task"], string>> = {
  translation: "How close each translation is to the expected wording",
  summarization: "How close each summary is to the expected wording",
};

type Props = { run: LiveRun; live: boolean; land: number; sheet: RunSheet; verdict: Verdict; heading: RefObject<HTMLHeadingElement>; onStarted: (() => Promise<unknown>) | null; pair?: boolean };

/** A run without right or wrong, or whose scores do not count: its answers to read, and no pick. */
export function ScoresOnly({ run, live, land, sheet, verdict, heading, onStarted, pair }: Props) {
  const [itemId, setItemId] = useState(sheet.items[0]?.id);
  const reader = useRef<HTMLHeadingElement>(null);
  const noun = NOUNS[sheet.task] ?? "question", invalid = sheet.evidence === "invalid", count = sheet.items.length;

  function read() {
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    reader.current?.focus({ preventScroll: true });
    reader.current?.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" });
  }
  const actions = invalid ? (
    <>
      <Link href={againAddress(sheet)} className="btn b-pick">Run it again</Link>
      {count > 0 && <button type="button" className="btn b-slab" onClick={read}>Read the old answers</button>}
    </>
  ) : <button type="button" className="btn b-pick" onClick={read}>Read them side by side</button>;
  const strip = !live && !invalid && sheet.lead && itemId !== undefined
    && <ScoreStrip sheet={sheet} itemId={itemId} caption={`${CAPTIONS[sheet.task] ?? "How close each answer is to the expected wording"}. One dot per ${noun}; the line is the average.`} />;
  const day = dayOf(sheet);

  return (
    <>
      <Slab live={live} land={land} map={strip}>
        {live ? <LiveWords run={run} withMap={false} />
          : <VerdictWords words={verdictWords(verdict, sheet, null)} models={sheet.models} heading={heading} actions={actions} note={invalid ? goneWords(sheet) : null} />}
      </Slab>
      {!live && <Problems sheet={sheet} onStarted={onStarted} />}
      {!live && <JudgeCard sheet={sheet} />}
      {itemId !== undefined && (
        <SideBySide sheet={sheet} noun={noun} itemId={itemId} onChoose={setItemId} heading={reader} live={live} current={run.current} />
      )}
      {!live && !invalid && sheet.measures.length > 0 && <ScoreTable sheet={sheet} />}
      <p className="fine">
        {sheet.datasetTitle}, {count} {noun}{count === 1 ? "" : "s"}.{day && !(pair && isPair(sheet)) && ` ${sheet.evidence ? "Old run, " : "Run of "}${day}.`}
        {sheet.notes.map((note) => ` ${note}`)}
      </p>
      {!live && <MoreFromRun sheet={sheet} pair={pair} />}
    </>
  );
}
