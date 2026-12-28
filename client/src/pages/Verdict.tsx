import { useEffect, useRef, useState, type RefObject } from "react";
import { flushSync } from "react-dom";
import { Link, useParams } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { ALL_SHOWN, AnswerGrid, groupsOf, ranked, type Open } from "@/components/pick/AnswerGrid";
import { AnswerPanel } from "@/components/pick/AnswerPanel";
import { Dialog } from "@/components/pick/Dialog";
import { Names } from "@/components/pick/Names";
import { PickMap } from "@/components/pick/PickMap";
import { JudgeCard } from "@/components/pick/JudgeCard";
import { LiveWords, MoreFromRun, Problems, Way, againAddress, dayOf, goneWords, isPair } from "@/components/pick/RunParts";
import { ScoresOnly } from "@/components/pick/ScoresOnly";
import { SettleCard, queueOf } from "@/components/pick/SettleCard";
import { SizeChoice } from "@/components/pick/SizeChoice";
import { Slab, SlabWaiting, VerdictWords } from "@/components/pick/Slab";
import { useBar, useReadAgain, useVerdict } from "@/hooks/use-run";
import { ApiError, decide, type RunSheet, type Verdict as VerdictData } from "@/lib/api";
import { inAskingOrder, isIn, useLiveRun, type LiveRun } from "@/lib/live-run";
import { givesPick } from "@/lib/tasks";
import { shortName, sizeWords, sureWords, verdictWords, type Words } from "@/lib/verdict-words";

const spoken = (w: Words) => `${w.title} ${w.accent}`;
const isCalm = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export default function Verdict() {
  const id = Number(useParams<{ id: string }>().id);
  // Another run is another page: its size limit and its open answer start afresh.
  return <OneRun key={id} id={id} />;
}

/** The verdict before there is one: the bar, and the right answers so far. */
function soFar(bar: VerdictData, sheet: RunSheet): VerdictData {
  const right = (id: number) => {
    const mine = sheet.cells.filter((c) => c.modelId === id && isIn(c));
    return mine.length ? mine.filter((c) => c.result === "right").length : null;
  };
  return {
    ...bar, kind: bar.kind === "no_pick_task" ? bar.kind : "none", pick: null, runnerUp: null, best: null, bigger: null, split: null, needsYou: [],
    scores: Object.fromEntries(sheet.models.map((m) => [m.id, right(m.id)])),
  };
}

/** What someone who cannot see the page hears of a run: that it goes, each model that finishes, and the verdict. */
function useNews(run: LiveRun, live: boolean, line: string | null, say: (words: string) => void) {
  const before = useRef<{ live: boolean; done: number[] }>({ live: false, done: [] });
  const { sheet } = run;
  useEffect(() => {
    if (!sheet) return;
    const was = before.current;
    const done = live ? inAskingOrder(sheet).map((m) => m.id).filter((id) => sheet.cells.every((c) => c.modelId !== id || isIn(c))) : [];
    if (live && !was.live) {
      say(run.completed ? `This run is going. ${run.completed} of ${run.total} answers are in.` : `Checking ${run.total} answers.`);
    } else if (live) {
      const news = done.filter((id) => !was.done.includes(id)).map((id) => {
        const name = shortName(sheet.models.find((m) => m.id === id)!.name), mine = sheet.cells.filter((c) => c.modelId === id);
        const failed = mine.filter((c) => c.failed).length, marked = mine.some((c) => c.result === "right" || c.result === "wrong");
        if (failed) return `${name} could not answer ${failed} of ${mine.length}.`;
        return marked ? `${name} has finished, with ${mine.filter((c) => c.result === "right").length} of ${mine.length} right.` : `${name} has finished.`;
      });
      if (news.length) say(news.join(" "));
    } else if (was.live && line) {
      say(`${sheet.status === "cancelled" ? "The run was stopped." : "The run has finished."} ${line}`);
    } else if (was.live) return; // the verdict is on its way
    before.current = { live, done };
  }, [sheet, live, line, run.completed, run.total, say]);
}

function OneRun({ id }: { id: number }) {
  const [maxGb, setMaxGb] = useState<number | null>(null);
  const [said, setSaid] = useState("");
  const [settled, setSettled] = useState(0); // how often your decisions brought the verdict
  const run = useLiveRun(id), { sheet, round } = run;
  const bar = useBar(id, run.live), verdict = useVerdict(id, maxGb, round, !!sheet && !run.live);
  const readAgain = useReadAgain(id, maxGb, round);
  const heading = useRef<HTMLHeadingElement>(null);

  // Between the last answer and the verdict, the page keeps showing the run.
  const live = !!sheet && (run.live || (round > 0 && !verdict.data));
  const shown = live ? bar.data && soFar(bar.data, sheet) : verdict.data?.verdict;
  const words = !live && sheet && verdict.data ? verdictWords(verdict.data.verdict, sheet, verdict.data.maxGb) : null;
  useNews(run, live, words && `${spoken(words)} ${words.reason}`, setSaid);

  const title = live ? `Checking ${run.completed} of ${run.total}` : words && spoken(words);
  useEffect(() => { if (title) document.title = `${title} · EvalBench`; }, [title]);

  // The button that stops the run is gone when it ends, and the focus with it.
  const wasLive = useRef(false);
  useEffect(() => {
    if (wasLive.current && !live && document.activeElement === document.body) heading.current?.focus({ preventScroll: true });
    wasLive.current = live;
  }, [live]);

  const missing = [run.error, verdict.error].some((e) => e instanceof ApiError && e.status === 404);
  if (missing) {
    return (
      <div className="page">
        <h1 className="t1" tabIndex={-1}>There is no run {id}.</h1>
        <p>It may have been deleted. <Link className="link" href="/runs">See all runs</Link></p>
      </div>
    );
  }
  if (sheet ? !shown && (run.live ? bar.error : verdict.error) : run.error) {
    const again = () => { run.refetch(); if (sheet) (run.live ? bar : verdict).refetch(); };
    return (
      <div className="page">
        <h1 className="t1" tabIndex={-1}>This run did not open</h1>
        <Alert action={<button type="button" className="btn b-line" onClick={again}>Try again</button>}>
          EvalBench could not read this run. Its answers are still saved.
        </Alert>
      </div>
    );
  }
  if (!sheet || !shown) return <div className="page"><SlabWaiting /></div>;

  // Old runs of tasks with right and wrong keep their map and grid, without a bar or a pick.
  const scoresOnly = sheet.evidence === "invalid" || (shown.kind === "no_pick_task" && !sheet.evidence) || !givesPick(sheet.task);
  const parts = { run, live, land: (live ? 0 : round) + settled, sheet, verdict: shown, heading };
  return (
    <div className="page">
      <Way to="/runs" name="Runs" here={[sheet.datasetTitle, dayOf(sheet)].filter(Boolean).join(", ")} />
      {scoresOnly ? <ScoresOnly {...parts} onStarted={() => run.refetch()} /> : (
        <Checked {...parts} shownFor={verdict.data?.maxGb ?? null} maxGb={maxGb} onLimit={setMaxGb} readAgain={readAgain}
          onStarted={() => run.refetch()} onLanded={() => setSettled((n) => n + 1)} say={setSaid} />
      )}
      <div className="sr" role="status" aria-atomic="true">{said}</div>
    </div>
  );
}

/** What to open first: the first answer the pick, or else the best model, did not get right. */
function firstToRead(sheet: RunSheet, v: VerdictData): Open | null {
  const modelId = v.pick ?? v.best ?? ranked(sheet.models, v)[0]?.id;
  // When the questions are grouped, only the first group is open.
  const seen = new Set((sheet.items.length > ALL_SHOWN ? groupsOf(sheet)[0].items : sheet.items).map((i) => i.id));
  const mine = sheet.cells.filter((c) => c.modelId === modelId && seen.has(c.itemId));
  const cell = mine.find((c) => c.result !== "right") ?? mine[0];
  return cell ? { modelId: cell.modelId, itemId: cell.itemId } : null;
}

export type CheckedProps = {
  run: LiveRun; live: boolean; land: number; sheet: RunSheet; verdict: VerdictData; heading: RefObject<HTMLHeadingElement>;
  shownFor: number | null; maxGb: number | null; onLimit: (maxGb: number | null) => void;
  readAgain: () => Promise<{ sheet: RunSheet; verdict: VerdictData }>; onStarted: (() => Promise<unknown>) | null; onLanded: () => void; say: (words: string) => void; pair?: boolean;
};

/** A run whose answers are right or wrong: the climb while it goes, then the verdict and all that backs it up. */
export function Checked({ run, live, land, sheet, verdict, heading, shownFor, maxGb, onLimit, readAgain, onStarted, onLanded, say, pair }: CheckedProps) {
  const [chosen, setChosen] = useState<Open | null>(null);
  const [dialog, setDialog] = useState<"use" | "surer" | null>(null);
  const [skipped, setSkipped] = useState<Open[]>([]);
  const panel = useRef<HTMLElement>(null), settle = useRef<HTMLHeadingElement>(null);
  const old = !!sheet.evidence, waiting = verdict.kind === "waiting";

  // What opens by itself is worked out once, so a decision elsewhere does not change what you are reading.
  // While answers need you, the card above asks about one already.
  const [offered, setOffered] = useState<{ land: number; tile: Open | null }>();
  if (!live && offered?.land !== land) setOffered({ land, tile: waiting ? null : firstToRead(sheet, verdict) });
  const open = chosen ?? (live ? null : offered?.tile ?? null);

  // The card stays after the last decision, so it can be undone. A run that never waited has no card.
  const [settling, setSettling] = useState(false);
  if (settling === false && waiting) setSettling(true);
  const queue = waiting ? queueOf(verdict, skipped) : [];

  const words = verdictWords(verdict, sheet, shownFor), sure = live ? null : sureWords(verdict, sheet);
  const line = spoken(words);

  // Someone listening hears the new verdict after choosing a size.
  const limitSaid = useRef(shownFor);
  useEffect(() => {
    if (limitSaid.current === shownFor || live) return;
    limitSaid.current = shownFor;
    say(`${line} ${words.reason}`);
  }, [shownFor, line, words.reason, live, say]);

  function isOut(modelId: number) {
    if (live) return false;
    const model = sheet.models.find((m) => m.id === modelId)!;
    if (verdict.scores[modelId] == null) return true;
    return shownFor !== null && !model.cloud && (model.sizeGb === null || model.sizeGb > shownFor);
  }

  function show(tile: Open) {
    setChosen(tile);
    // The panel is under the grid on all but the widest screens.
    if (window.innerWidth > 1400) return;
    requestAnimationFrame(() => panel.current?.scrollIntoView({ behavior: isCalm() ? "auto" : "smooth", block: "start" }));
  }

  const nameOf = ({ modelId, itemId }: Open) =>
    `${shortName(sheet.models.find((m) => m.id === modelId)!.name)} on question ${sheet.items.findIndex((i) => i.id === itemId) + 1}`;
  const comesNext = (next: Open | undefined) => (next ? ` Next: ${nameOf(next)}. ${sheet.items.find((i) => i.id === next.itemId)!.question.replace(/^Q: /, "")}` : "");

  async function change(answerId: number, result: "right" | "wrong" | null) {
    const cell = sheet.cells.find((c) => c.answerId === answerId)!;
    await decide(answerId, result);
    const left = skipped.filter((s) => s.modelId !== cell.modelId || s.itemId !== cell.itemId);
    setSkipped(left);
    const now = await readAgain();
    const next = now.verdict.kind === "waiting" ? queueOf(now.verdict, left)[0] : undefined, landed = waiting && !next;
    say(`${result ? `Marked ${result}.` : "Undone."} ${spoken(verdictWords(now.verdict, now.sheet, maxGb))}${comesNext(next)}`);
    if (landed) {
      // At once: the heading is a new one after this, and a slow browser could draw it after the focus was set on the old one.
      flushSync(() => { setChosen(null); onLanded(); });
      afterDrawing(() => {
        window.scrollTo({ top: 0, behavior: isCalm() ? "auto" : "smooth" });
        heading.current?.focus({ preventScroll: true });
      });
    } else if (cell.result === "unclear" || (result === null && !panel.current?.contains(document.activeElement))) {
      // The buttons that were used are gone.
      afterDrawing(() => (settle.current ?? heading.current)?.focus({ preventScroll: true }));
    }
  }

  function skip(tile: Open) {
    const now = [...skipped.filter((s) => s.modelId !== tile.modelId || s.itemId !== tile.itemId), tile];
    setSkipped(now);
    say(`Skipped.${comesNext(queueOf(verdict, now)[0])}`);
    afterDrawing(() => settle.current?.focus({ preventScroll: true }));
  }

  function showSettling() {
    settle.current?.focus({ preventScroll: true });
    settle.current?.scrollIntoView({ behavior: isCalm() ? "auto" : "smooth", block: "start" });
  }

  function allowBigger() {
    onLimit(null);
    heading.current?.focus();
  }

  // Old runs of finding text did not measure speed, so there is nothing to place.
  const map = verdict.total > 0 && (live || !old || sheet.models.some((m) => m.tps)) && <PickMap sheet={sheet} verdict={verdict} isOut={isOut} live={live} current={run.current} />;
  const actions = old ? <Link href={againAddress(sheet)} className="btn b-pick">Run these questions again</Link> : (
    <Actions verdict={verdict} onUse={() => setDialog("use")} onSurer={() => setDialog("surer")} onBigger={allowBigger} onFirst={showSettling} />
  );
  return (
    <>
      <Slab map={map} live={live} land={land}>
        {live ? <LiveWords run={run} withMap /> : (
          <>
            {!old && <SizeChoice limits={sheet.sizeLimits} value={maxGb} onChange={onLimit} />}
            <VerdictWords words={words} models={sheet.models} heading={heading} actions={actions} note={old ? goneWords(sheet) : null} />
          </>
        )}
      </Slab>
      {!live && <Problems sheet={sheet} onStarted={onStarted} />}
      {!live && settling && <SettleCard sheet={sheet} verdict={verdict} queue={queue} heading={settle} onDecide={change} onSkip={skip} />}
      <div className="cols">
        <div className="stack">
          <AnswerGrid sheet={sheet} verdict={verdict} isOut={isOut} open={open} onOpen={show} live={live} current={run.current} />
          {sure && <details className="card"><summary>How sure is this?</summary><p><Names text={sure} models={sheet.models} /> <Link className="link inline" href="/guide?score=sure">How EvalBench decides that</Link></p></details>}
        </div>
        <aside ref={panel} className="card" aria-label="One answer"><AnswerPanel sheet={sheet} open={open} live={live} onDecide={change} /></aside>
      </div>
      {!live && <JudgeCard sheet={sheet} />}
      <About sheet={sheet} verdict={verdict} live={live} pair={pair} />
      {!live && <MoreFromRun sheet={sheet} pair={pair} />}
      {dialog === "use" && <UseModel sheet={sheet} modelId={verdict.pick!} onClose={() => setDialog(null)} />}
      {dialog === "surer" && <Surer sheet={sheet} verdict={verdict} onClose={() => setDialog(null)} />}
    </>
  );
}

/** Once what was just changed is on the page. */
const afterDrawing = (then: () => void) => requestAnimationFrame(() => requestAnimationFrame(then));

function Actions({ verdict, onUse, onSurer, onBigger, onFirst }: {
  verdict: VerdictData; onUse: () => void; onSurer: () => void; onBigger: () => void; onFirst: () => void;
}) {
  if (verdict.kind === "waiting") return <button type="button" className="btn b-pick" onClick={onFirst}>Show me the first one</button>;
  if (verdict.kind === "pick") {
    return (
      <>
        <button type="button" className="btn b-pick" onClick={onUse}>Use this model</button>
        {["just", "matches"].includes(verdict.wording) && <button type="button" className="btn b-slab" onClick={onSurer}>Make it surer</button>}
      </>
    );
  }
  const bigger = verdict.bigger !== null;
  return (
    <>
      {bigger && <button type="button" className="btn b-pick" onClick={onBigger}>Allow a bigger model</button>}
      <Link href="/new" className={`btn ${bigger ? "b-slab" : "b-pick"}`}>Try other models</Link>
    </>
  );
}

function About({ sheet, verdict, live, pair }: { sheet: RunSheet; verdict: VerdictData; live: boolean; pair?: boolean }) {
  const count = sheet.items.length, day = dayOf(sheet), questions = `${sheet.datasetTitle}, ${count} question${count === 1 ? "" : "s"}.`;
  const about = sheet.evidence
    ? `Old run${day ? `, ${day}` : ""}${sheet.evidence === "rescored" ? ", checked again with today’s rules" : ""}.`
    : pair && isPair(sheet) ? `Two runs with the same questions and settings. The bar is that of the first: ${verdict.barCount} of ${verdict.total}.`
    : `Your bar ${live ? "is" : "was"} ${verdict.barCount} of ${verdict.total}.${day && !live ? ` Run of ${day}.` : ""}`;
  return <p className="fine">{questions} {about}{sheet.notes.map((note) => ` ${note}`)}</p>;
}

function UseModel({ sheet, modelId, onClose }: { sheet: RunSheet; modelId: number; onClose: () => void }) {
  const [copy, setCopy] = useState("Copy");
  const model = sheet.models.find((m) => m.id === modelId)!, name = shortName(model.name);
  // A model that finds text cannot be talked to; other programs use it.
  const command = `ollama ${sheet.task === "embedding" ? "pull" : "run"} ${name}`;
  const size = model.sizeGb ? ` (${sizeWords(model.sizeGb)})` : "";
  return (
    <Dialog title={<>Use <span className="mono">{name}</span></>} onClose={onClose}>
      <p className="mut">
        {sheet.task === "embedding" ? "This model finds text for other programs. This command makes sure it is on this computer." : "Run this in a terminal."}
        {model.installed !== true && ` If the model is not on this computer, Ollama downloads it first${size}.`}
        {model.installed === true && ` It is on this computer already${size}.`}
      </p>
      <div className="cmd">
        <code className="mono">{command}</code>
        <button type="button" className="btn b-brand" onClick={() => navigator.clipboard?.writeText(command).then(() => setCopy("Copied"), () => setCopy("Select and copy"))}>{copy}</button>
      </div>
    </Dialog>
  );
}

function Surer({ sheet, verdict, onClose }: { sheet: RunSheet; verdict: VerdictData; onClose: () => void }) {
  const result = (modelId: number | null, itemId: number) => sheet.cells.find((c) => c.modelId === modelId && c.itemId === itemId)?.result;
  const split = sheet.items.filter(({ id }) => [result(verdict.pick, id), result(verdict.runnerUp, id)].sort().join() === "right,wrong");
  return (
    <Dialog title="Make it surer" onClose={onClose}>
      <p className="mut">
        {split.length ? "Questions where the two leaders disagree tell you the most. Add more like these:"
          : `The two leaders agreed on every question${verdict.unclear[verdict.pick!] || verdict.unclear[verdict.runnerUp!] ? " that is settled" : ""}. Add harder ones to separate them.`}
      </p>
      {split.length > 0 && <ul tabIndex={0} aria-label="Questions they disagree on">{split.map((i) => <li key={i.id}>{i.question.replace(/^Q: /, "")}</li>)}</ul>}
      <p style={{ marginTop: 18 }}><Link href="/datasets" className="btn b-brand">Add questions</Link></p>
    </Dialog>
  );
}
