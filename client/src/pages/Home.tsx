import { Link } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { Names } from "@/components/pick/Names";
import { NoModels, OllamaOff } from "@/components/pick/Ollama";
import { SlabWaiting } from "@/components/pick/Slab";
import { useAllDatasets, useAllModels, useOllamaOff, useSummaries } from "@/hooks/use-library";
import { useSheet } from "@/hooks/use-run";
import type { RunSummary, Task } from "@/lib/api";
import { isOld, isOver, newestPerTask, resultOf } from "@/lib/past-runs";
import { TASKS, taskInText, taskName } from "@/lib/tasks";
import { verdictWords } from "@/lib/verdict-words";

export default function Home() {
  const { data: runs, isError, refetch } = useSummaries();
  if (!runs) {
    return (
      <div className="page">
        {isError ? (
          <>
            <h1 className="t1" tabIndex={-1}>Home</h1>
            <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read your runs. They are still saved.</Alert>
          </>
        ) : <SlabWaiting />}
      </div>
    );
  }

  const newest = newestPerTask(runs), speaking = Array.from(newest.values()).sort((a, b) => runs.indexOf(a) - runs.indexOf(b));
  const lead = speaking.find((r) => r.verdict.kind === "pick") ?? speaking.find((r) => r.verdict.kind === "waiting");
  const going = runs.find((r) => !isOver(r));
  const tried = new Set(runs.map((r) => r.task)), rest = TASKS.filter((t) => tried.has(t.id) && t.id !== lead?.task);
  const untried = TASKS.filter((t) => !tried.has(t.id));

  return (
    <div className="page">
      {going && (
        <p className="going"><span>A {taskInText(going.task)} run is going.</span><Link className="link" href={`/runs/${going.id}`}>See how it is going</Link></p>
      )}
      {lead ? <Lead key={lead.id} run={lead} /> : <Welcome first={!runs.length} />}
      {!runs.length && <Ready />}
      {rest.length > 0 && (
        <section className="card" aria-labelledby="others">
          <h2 id="others" style={{ marginBottom: 6 }}>{lead ? "Other tasks" : "Your tasks"}</h2>
          <ul className="rows">{rest.map((t) => <TaskRow key={t.id} task={t.id} run={newest.get(t.id)} runs={runs.filter((r) => r.task === t.id)} />)}</ul>
        </section>
      )}
      {runs.length > 0 && untried.length > 0 && (
        <nav className="quiet" aria-label="Tasks not tried yet">
          <span>Not tried yet</span>
          {untried.map((t) => <Link key={t.id} className="link" href={`/new?task=${t.id}`}>{t.name}</Link>)}
        </nav>
      )}
    </div>
  );
}

/** The one task on the slab, in the words of its own page. */
function Lead({ run }: { run: RunSummary }) {
  const { data: sheet, isError } = useSheet(run.id);
  if (!sheet && !isError) return <SlabWaiting />;
  const waiting = run.verdict.kind === "waiting", result = resultOf(run);
  const words = sheet ? verdictWords(run.verdict, sheet, null)
    : { title: waiting ? "Almost there." : `Pick ${result.model}.`, accent: waiting ? `${result.text}.` : "", reason: result.more ?? "" };
  return (
    <section className="slab homepick">
      <div>
        <h1 tabIndex={-1}>For {taskInText(run.task)}, <Names text={words.title[0].toLowerCase() + words.title.slice(1)} models={run.models} /> <em>{words.accent}</em></h1>
        <p className="sub"><Names text={words.reason} models={run.models} /></p>
      </div>
      <Link className="btn b-pick" href={`/runs/${run.id}`}>{waiting ? "Settle them" : "See every answer"}</Link>
    </section>
  );
}

function Welcome({ first }: { first: boolean }) {
  return (
    <section className="slab homepick">
      <div>
        <h1 tabIndex={-1}>Find out which model <em>to use.</em></h1>
        <p className="sub">Give your models the same questions. EvalBench checks every answer and names the one that fits your machine. With local models, nothing leaves this computer.</p>
        <div className="act"><Link className="btn b-pick" href="/new">{first ? "Start your first run" : "Start a run"}</Link></div>
      </div>
    </section>
  );
}

/** What a first run needs, as it is on this computer now. */
function Ready() {
  const models = useAllModels(), datasets = useAllDatasets();
  const math = datasets.data?.find((d) => d.builtIn && d.name === "EvalBench GSM8K (Subset)");
  const isOff = useOllamaOff(), here = models.data?.filter((m) => m.isInstalled).length ?? 0;
  if (isOff) return <OllamaOff />;
  if (isOff === false && !here) return <section className="card"><NoModels onLook={() => models.refetch()} /></section>;
  return (
    <section className="card" aria-labelledby="ready">
      <h2 id="ready">Ready to go</h2>
      <ul className="rows">
        <li><b>Ollama</b><span className="mut">{here ? `Running. ${here} model${here === 1 ? "" : "s"} found on this computer.` : models.isError ? "EvalBench could not look for models." : "Looking for models"}</span></li>
        <li><b>First questions</b><span className="mut">{math ? `${math.itemCount} math word problems are included, so you can start now and add your own later.` : "Reading the questions"}</span></li>
      </ul>
    </section>
  );
}

/** `run` speaks for the task. Without one, only old or unfinished runs are left. */
function TaskRow({ task, run, runs }: { task: Task; run: RunSummary | undefined; runs: RunSummary[] }) {
  const about = taskInText(task);
  if (!run) {
    const last = runs[0];
    if (!isOver(last)) return <li><b>{taskName(task)}</b><span className="mut">Running now</span><Link className="btn b-line" href={`/runs/${last.id}`} aria-label={`See the ${about} run`}>See it</Link></li>;
    const why = !isOld(last) ? "The last run was interrupted." : last.evidence === "invalid" ? "Earlier scores were unreliable." : "Earlier runs had no bar.";
    const again = `/new?task=${task}${last.datasetId === null ? "" : `&dataset=${last.datasetId}`}`;
    return <li><b>{taskName(task)}</b><span className="mut">No pick yet. {why}</span><Link className="btn b-line" href={again} aria-label={`Run ${about} again`}>Run again</Link></li>;
  }
  const { model, text, more, tone } = resultOf(run), kind = run.verdict.kind;
  const action = kind === "waiting" ? "Settle them" : kind === "no_pick_task" ? "Read them" : "See every answer";
  return (
    <li>
      <b>{taskName(task)}</b>
      <span className="mut facts">
        {model ? <span className="pickchip mono">{model}</span> : tone === "note" ? <span className="notechip">{text}</span> : <span>{text}{more && "."}</span>}
        {more && <span>{more}</span>}
      </span>
      <Link className="btn b-line" href={`/runs/${run.id}`} aria-label={`${action} for ${about}`}>{action}</Link>
    </li>
  );
}
