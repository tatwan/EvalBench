/** What past runs say about a task, a model or how long a run takes. Runs are never pooled. */
import type { RunSummary, Task } from "@/lib/api";
import { shortName } from "@/lib/verdict-words";

export const isOver = (run: RunSummary) => ["completed", "failed", "cancelled"].includes(run.status);
export const isOld = (run: RunSummary) => run.evidence !== null;
export const dayWords = (run: { timestamp: string | null }) =>
  run.timestamp ? new Date(run.timestamp).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "";

/**
 * For each task, the run that speaks for it: the newest one that finished under the new rules. A run that was
 * stopped or failed counts only when there is no such run, so it never takes away a pick you have.
 */
export function newestPerTask(runs: RunSummary[]): Map<Task, RunSummary> {
  const over = runs.filter((run) => isOver(run) && !isOld(run) && run.phase !== "interrupted");
  const found = new Map<Task, RunSummary>();
  for (const run of [...over.filter((r) => r.status === "completed"), ...over]) if (!found.has(run.task)) found.set(run.task, run);
  return found;
}

const nameIn = (run: RunSummary, id: number | null) => shortName(run.models.find((m) => m.id === id)?.name ?? "another model");

/** The verdict in a few words, for a list. `model` is the pick. The page of the run says the whole sentence. */
export type Result = { model?: string; text: string; more?: string; tone: "pick" | "note" | "plain" };

export function resultOf(run: RunSummary): Result {
  const { verdict: v } = run;
  if (!isOver(run)) return { text: "Running now", tone: "plain" };
  if (run.evidence === "invalid") return { text: "Not reliable", more: "Its scores do not count. Run it again.", tone: "note" };
  if (run.evidence) return { text: "Old run", more: "It gives no pick, because no bar was set.", tone: "note" };
  if (run.phase === "interrupted") return { text: "Interrupted", more: "EvalBench closed before it had finished.", tone: "plain" };
  const stopped = run.status === "cancelled" ? " The run was stopped." : "";
  if (v.kind === "pick") {
    const other = nameIn(run, v.runnerUp);
    const how = { matches: `Level with ${other}`, just: `Only just ahead of ${other}`, clear: "Nothing else came close" }[v.wording as string];
    return { model: nameIn(run, v.pick), text: `${v.scores[v.pick!]} of ${v.total}`, more: `${how ?? "Nothing to compare it with"}.${stopped}`, tone: "pick" };
  }
  if (v.kind === "waiting") return { text: waitingWords(run), tone: "note" };
  if (v.kind === "no_pick_task") {
    return run.status === "failed" ? { text: "No model answered", tone: "plain" } : { text: "Scores only", more: stopped.trim() || "Answers to read and compare.", tone: "plain" };
  }
  if (v.wording === "unfinished") return { text: "No local model finished", more: stopped.trim() || undefined, tone: "plain" };
  return { text: "No pick", more: `The best got ${v.best === null ? "no score" : `${v.scores[v.best]} of ${v.total}`}. The bar was ${v.barCount}.${stopped}`, tone: "plain" };
}

export const waitingWords = ({ verdict }: RunSummary) => `${verdict.needsYou.length} answer${verdict.needsYou.length === 1 ? " needs" : "s need"} you`;

/** How fast a model was the last time it was measured. A speed from an old run is used only if there is no other. */
export function speedOf(runs: RunSummary[], modelId: number) {
  const measured = [...runs.filter((r) => !isOld(r)), ...runs.filter(isOld)];
  return measured.flatMap((run) => run.models.filter((m) => m.id === modelId && m.tps))[0] ?? null;
}

/** "About 4 minutes, going by your last 3 runs", or null when this task has no earlier run to go by. */
export function timeWords(runs: RunSummary[], task: Task, answers: number): string | null {
  const like = runs.filter((r) => r.task === task && !isOld(r) && isOver(r) && r.status !== "failed" && r.durationS && r.pairs).slice(0, 3);
  if (!like.length || !answers) return null;
  const each = like.reduce((sum, r) => sum + r.durationS!, 0) / like.reduce((sum, r) => sum + r.pairs, 0);
  const minutes = Math.round((each * answers) / 60);
  const long = minutes < 1 ? "Less than a minute" : `About ${minutes < 60 ? `${minutes} minute` : `${Math.round(minutes / 60)} hour`}`;
  const many = minutes >= 1 && (minutes < 60 ? minutes : Math.round(minutes / 60)) > 1 ? "s" : "";
  return `${long}${many}, going by your last ${like.length > 1 ? `${like.length} runs` : "run"}.`;
}
