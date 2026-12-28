import { useState } from "react";
import { Link, useSearch } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { useSummaries } from "@/hooks/use-library";
import type { RunSummary, Task } from "@/lib/api";
import { dayWords, resultOf } from "@/lib/past-runs";
import { TASKS, taskName } from "@/lib/tasks";
import { shortName } from "@/lib/verdict-words";

const MANY = 20; // above this, you can choose by task
const NAMED = 2; // models named in a row

export default function Runs() {
  const { data: runs, isError, refetch } = useSummaries();
  const dataset = Number(new URLSearchParams(useSearch()).get("dataset")) || null;
  const [task, setTask] = useState<Task | "">("");

  const mine = (runs ?? []).filter((r) => dataset === null || r.datasetId === dataset), choice = mine.length > MANY;
  const shown = mine.filter((r) => !choice || !task || r.task === task);
  return (
    <div className="page">
      <div className="top">
        <div>
          <h1 className="t1" tabIndex={-1}>Runs</h1>
          <p className="lede">Every test you ran, the newest first.</p>
        </div>
        <div className="tools">
          {choice && (
            <select className="field" style={{ width: "auto", flex: 1 }} aria-label="Task" value={task} onChange={(e) => setTask(e.target.value as Task | "")}>
              <option value="">Every task</option>
              {TASKS.filter((t) => mine.some((r) => r.task === t.id)).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          )}
          <Link className="btn b-line" href="/compare">Compare two models</Link>
          <Link className="btn b-line" href="/arena">Blind vote in the Arena</Link>
        </div>
      </div>
      {dataset !== null && runs && (
        <p className="going"><span>Only runs of {mine[0]?.datasetTitle ?? "these questions"}.</span><Link className="link" href="/runs">Show every run</Link></p>
      )}
      {!runs ? (isError
        ? <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read your runs. They are still saved.</Alert>
        : <p className="mut" aria-busy="true">Reading your runs</p>)
        : shown.length ? <ul className="card list" aria-label="Runs">{shown.map((run) => <Row key={run.id} run={run} />)}</ul>
        : (
          <section className="card">
            <h2>No runs yet</h2>
            <p className="mut" style={{ marginTop: 8 }}>A run gives your models the same questions, checks the answers and names your pick.</p>
            <div className="acts"><Link className="btn b-brand" href="/new">Start a run</Link></div>
          </section>
        )}
    </div>
  );
}

function Row({ run }: { run: RunSummary }) {
  const { model, text, more, tone } = resultOf(run), names = run.models.map((m) => shortName(m.name));
  const left = names.length - NAMED;
  return (
    <li>
      <Link className="rowb rr" href={`/runs/${run.id}`}>
        <span>
          <span className="nm1">{run.datasetTitle}</span>
          <span className="facts"><span>{taskName(run.task)}</span>{names.length > 0 && <span>{names.slice(0, left > 1 ? NAMED : NAMED + 1).join(", ")}{left > 1 && ` and ${left} more`}</span>}</span>
        </span>
        <span className="facts">
          {model && <span className="pickchip mono">{model}</span>}
          {tone === "note" ? <span className="notechip">{text}</span> : <b>{text}</b>}
          {more && <span>{more}</span>}
        </span>
        <span className="num">{dayWords(run)}</span>
      </Link>
    </li>
  );
}
