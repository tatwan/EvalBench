import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useSearch } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { ScoresOnly } from "@/components/pick/ScoresOnly";
import { useSummaries } from "@/hooks/use-library";
import { ApiError, getComparison, type RunSheet, type RunSummary, type Side, type Verdict } from "@/lib/api";
import type { LiveRun } from "@/lib/live-run";
import { dayWords, isOld, isOver } from "@/lib/past-runs";
import { givesPick } from "@/lib/tasks";
import { shortName } from "@/lib/verdict-words";
import { Checked } from "@/pages/Verdict";

const write = (side: Side) => `${side.runId}:${side.modelId}`;
function read(text: string | null): Side | null {
  const found = /^(\d+):(\d+)$/.exec(text ?? "");
  return found && { runId: Number(found[1]), modelId: Number(found[2]) };
}

/** Two models, from one run or two. The address holds the choice, so it can be kept or sent. */
export default function Compare() {
  const query = new URLSearchParams(useSearch()), a = read(query.get("a")), b = read(query.get("b"));
  const [, navigate] = useLocation();
  const [shown, setShown] = useState(false); // then the verdict is the title of the page
  const { data: runs, isError, refetch } = useSummaries();
  // The same rules as the server's. It has the last word, and says why.
  const usable = runs?.filter((r) => isOver(r) && !isOld(r) && r.phase !== "interrupted");

  function choose(side: "a" | "b", value: string) {
    const next = new URLSearchParams({ ...(a && { a: write(a) }), ...(b && { b: write(b) }) });
    if (value) next.set(side, value); else next.delete(side);
    next.sort();
    navigate(`/compare${next.size ? `?${next}` : ""}`, { replace: true });
  }

  return (
    <div className="page">
      {!shown && (
        <div>
          <h1 className="t1" tabIndex={-1}>Compare two models</h1>
          <p className="lede">Two models that had the same questions, from one run or from two.</p>
        </div>
      )}
      {!usable ? (isError
        ? <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read your runs. They are still saved.</Alert>
        : <p className="mut" aria-busy="true">Reading your runs</p>)
        : usable.some((r) => r.models.length) ? (
          <section key="choice" className="card" aria-label="Which two models">
            <div className="versus">
              <Choice label="First model" runs={usable} value={a} onChange={(v) => choose("a", v)} />
              <Choice label="Second model" runs={usable} value={b} like={usable.find((r) => r.id === a?.runId)} onChange={(v) => choose("b", v)} />
            </div>
          </section>
        ) : (
          <section className="card">
            <h2>Nothing to compare yet</h2>
            <p className="mut" style={{ marginTop: 8 }}>Finish a run first. Old runs were made under other rules, so they cannot be compared.</p>
            <div className="acts"><Link className="btn b-brand" href="/new">Start a run</Link></div>
          </section>
        )}
      {a && b && <Pair key={`${write(a)}-${write(b)}`} a={a} b={b} onShown={setShown} />}
    </div>
  );
}

type ChoiceProps = { label: string; runs: RunSummary[]; value: Side | null; like?: RunSummary; onChange: (value: string) => void };

/** Every model of every run that can be compared. Runs with the questions of `like` come first. */
function Choice({ label, runs, value, like, onChange }: ChoiceProps) {
  const same = like ? runs.filter((r) => r.datasetId === like.datasetId) : [], others = runs.filter((r) => !same.includes(r));
  const group = (run: RunSummary, note: string) => (
    <optgroup key={run.id} label={`${run.datasetTitle}, ${dayWords(run)}${note}`}>
      {run.models.map((m) => {
        const right = run.verdict.scores[m.id];
        const score = !givesPick(run.task) ? "" : right == null ? ", no score" : `, ${right} of ${run.verdict.total}`;
        return <option key={m.id} value={write({ runId: run.id, modelId: m.id })}>{shortName(m.name)}{score}, {dayWords(run)}</option>;
      })}
    </optgroup>
  );
  return (
    <label className="l">
      {label}
      <select className="field" value={value ? write(value) : ""} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose a model</option>
        {same.map((run) => group(run, ""))}
        {others.map((run) => group(run, like ? " (other questions)" : ""))}
      </select>
    </label>
  );
}

const STILL = { live: false, lost: false, round: 0, current: undefined } as const;

/** The verdict page for the two. */
function Pair({ a, b, onShown }: { a: Side; b: Side; onShown: (shown: boolean) => void }) {
  const client = useQueryClient();
  const [maxGb, setMaxGb] = useState<number | null>(null);
  const [said, setSaid] = useState(""), [settled, setSettled] = useState(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const ask = async () => ({ maxGb, ...(await getComparison(a, b, maxGb)) });
  const key = ["comparison", write(a), write(b), maxGb];
  const { data, error, refetch } = useQuery({ queryKey: key, queryFn: ask, staleTime: 0, placeholderData: keepPreviousData });

  const ready = !!data && !error;
  // Before it is drawn, so the page never has two titles.
  useLayoutEffect(() => {
    onShown(ready);
    return () => onShown(false);
  }, [ready, onShown]);
  useEffect(() => { if (ready) setSaid("The comparison is ready."); }, [ready]);

  if (error) {
    const why = error instanceof ApiError && error.status < 500 ? error.detail : null;
    return why
      ? <Alert>{why}</Alert>
      : <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not compare these two.</Alert>;
  }
  if (!data) return <p className="mut" aria-busy="true">Reading the answers</p>;

  async function readAgain(): Promise<{ sheet: RunSheet; verdict: Verdict }> {
    const [now] = await Promise.all([
      client.fetchQuery({ queryKey: key, queryFn: ask, staleTime: 0 }),
      ...[a, b].map((side) => client.invalidateQueries({ queryKey: ["run", side.runId, "item"] })),
    ]);
    return now;
  }
  const { sheet, verdict } = data;
  const run: LiveRun = { ...STILL, sheet, error: null, refetch: refetch as unknown as LiveRun["refetch"], completed: sheet.cells.length, total: sheet.cells.length };
  const parts = { run, live: false, land: settled, sheet, verdict, heading, onStarted: null, pair: true };
  return (
    <>
      {givesPick(sheet.task) ? (
        <Checked {...parts} shownFor={data.maxGb} maxGb={maxGb} onLimit={setMaxGb} readAgain={readAgain} onLanded={() => setSettled((n) => n + 1)} say={setSaid} />
      ) : <ScoresOnly {...parts} />}
      <div className="sr" role="status" aria-atomic="true">{said}</div>
    </>
  );
}
