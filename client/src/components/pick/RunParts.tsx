/** What the page of a run says in every form: how far it is, what went wrong, and where to go next. */
import { useState } from "react";
import { Link } from "wouter";
import { ApiError, exportAddress, retryRun, stopRun, type RunSheet } from "@/lib/api";
import type { LiveRun } from "@/lib/live-run";
import { shortName } from "@/lib/verdict-words";
import { Alert } from "./Alert";
import { Names } from "./Names";

/** While the run goes: how many answers are in, who is answering, and a way to stop. */
export function LiveWords({ run, withMap }: { run: LiveRun; withMap: boolean }) {
  const [state, setState] = useState<"stopping" | "failed" | null>(null);
  const { current, completed, total } = run, sheet = run.sheet!;
  const stopping = state === "stopping" || sheet.status === "cancel_requested";
  const model = sheet.models.find((m) => m.id === current?.modelId);

  async function stop() {
    if (stopping) return;
    setState("stopping");
    try {
      await stopRun(sheet.runId);
    } catch {
      setState("failed");
    }
  }
  const doing = run.lost ? "EvalBench lost touch with this run and is connecting again."
    : stopping ? "Stopping after this answer. Every answer that is in will be kept."
    : model ? `${shortName(model.name)} is answering.`
    : completed === total ? "Every answer is in." : "Getting the models ready.";
  return (
    <>
      <h1 tabIndex={-1}>Checking <em>{completed}</em> <br />of {total} answers</h1>
      <p className="sub">
        <Names text={doing} models={sheet.models} />
        {!stopping && !run.lost && ` ${withMap ? "Each dot climbs as its right answers land. You can open" : "You can read"} any answer as soon as it is in.`}
      </p>
      <div className="meter" aria-hidden="true"><i style={{ transform: `scaleX(${total ? completed / total : 0})` }} /></div>
      <div className="act"><button type="button" className="btn b-slab" aria-disabled={stopping} onClick={stop}>{stopping ? "Stopping" : "Stop the run"}</button></div>
      {state === "failed" && <p className="bigbar" role="alert">The run could not be stopped. You can try it again.</p>}
    </>
  );
}

/** Where this page belongs, and the way back. */
export function Way({ to, name, here }: { to: string; name: string; here: string }) {
  return (
    <nav className="way" aria-label="Where you are">
      <Link href={to}>{name}</Link><span aria-hidden="true">›</span><span aria-current="page">{here}</span>
    </nav>
  );
}

/** Who has no score and why, and one way forward. */
export function Problems({ sheet, onStarted }: { sheet: RunSheet; onStarted: (() => Promise<unknown>) | null }) {
  const [state, setState] = useState<{ busy: boolean; refused: string | null }>({ busy: false, refused: null });
  if (!sheet.problems.length) return null;

  async function again() {
    setState({ busy: true, refused: null });
    try {
      await retryRun(sheet.runId);
      await onStarted?.();
      setState({ busy: false, refused: null });
    } catch (error) {
      setState({ busy: false, refused: (error instanceof ApiError && error.detail) || "The run could not be started again." });
    }
  }
  if (state.refused) {
    return <Alert action={<Link href={againAddress(sheet)} className="btn b-line">Start a new run</Link>}><Names text={state.refused} models={sheet.models} /></Alert>;
  }
  // An old run cannot be tried again, only run anew. The slab offers that already. Two runs side by side are tried again on their own pages.
  return (
    <Alert action={!sheet.evidence && onStarted && <button type="button" className="btn b-line" disabled={state.busy} onClick={again}>Try it again</button>}>
      <Names text={sheet.problems.join(" ")} models={sheet.models} />
    </Alert>
  );
}

/** New run with the same questions, and those of the models that can still be used. */
export function againAddress(sheet: RunSheet): string {
  const query = new URLSearchParams();
  if (sheet.datasetId !== null) query.set("dataset", String(sheet.datasetId));
  const local = sheet.models.filter((m) => !m.cloud && m.installed !== false).map((m) => m.id), cloud = sheet.models.filter((m) => m.cloud);
  if (local.length) query.set("models", local.join(","));
  cloud.forEach((m) => query.append("cloud", m.ref ?? m.name));
  return `/new?${query}`;
}

/** For old runs, whose models are often gone. Nothing when Ollama is off, because then nobody can tell. */
export function goneWords(sheet: RunSheet): string | null {
  const local = sheet.models.filter((m) => !m.cloud);
  if (!local.length || local.some((m) => m.installed !== false)) return null;
  if (local.length === 1) return "Its model is not on this computer now, so you will choose others.";
  return `None of its ${local.length} models is on this computer now, so you will choose others.`;
}

export const dayOf = (sheet: RunSheet) =>
  sheet.timestamp && new Date(sheet.timestamp).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });

/** Two models can come from two runs. Then this page is about the pair, and each run has a page of its own. */
export const isPair = (sheet: RunSheet) => new Set(sheet.models.map((m) => m.runId)).size > 1;

export function MoreFromRun({ sheet, pair = false }: { sheet: RunSheet; pair?: boolean }) {
  if (pair) {
    return (
      <nav className="quiet" aria-label="More from these runs">
        <span>See the whole run of</span>
        {sheet.models.map((m) => <Link key={m.id} className="link mono" href={`/runs/${m.runId}`}>{shortName(m.name)}</Link>)}
      </nav>
    );
  }
  return (
    <nav className="quiet" aria-label="More from this run">
      <span>Save this run as</span>
      <a className="link" href={exportAddress(sheet.runId, "csv")} download>CSV</a>
      <a className="link" href={exportAddress(sheet.runId, "md")} download>Markdown</a>
      <a className="link" href={exportAddress(sheet.runId, "json")} download>JSON</a>
    </nav>
  );
}
