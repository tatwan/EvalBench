/** How tasks and old runs are named on screen. The stored values stay as they are. */

const TASK_LABELS: Record<string, string> = { safety: "Truthfulness", qa: "QA", rag: "RAG" };

export function taskLabel(task?: string | null): string {
  if (!task) return "-";
  return TASK_LABELS[task] ?? task.charAt(0).toUpperCase() + task.slice(1);
}

type RunLike = { configJson?: any } | null | undefined;

/** Runs from before version 2 whose scores cannot be trusted. They never count in a ranking. */
export function isUnreliable(run: RunLike): boolean {
  return run?.configJson?.evidence === "invalid";
}

/** What to say about a run made before version 2, if anything. */
export function evidenceNote(run: RunLike): { label: string; detail: string; tone: "ok" | "warn" } | null {
  const evidence = run?.configJson?.evidence;
  if (evidence === "rescored") {
    return {
      label: "Re-scored",
      detail: "This run was scored again with better rules, from the answers it saved. Answers that are unclear are left out of its averages.",
      tone: "ok",
    };
  }
  if (evidence === "invalid") {
    return {
      label: "Not reliable, run again",
      detail: run?.configJson?.taskType === "rag"
        ? "The models were never shown the documents, so these scores say nothing about them."
        : "These open questions cannot be scored by matching words, so these scores are not a fair test.",
      tone: "warn",
    };
  }
  return null;
}

/** Scores that were kept but should not be believed, such as a judge that never saw the source. */
export function isInvalidMetric(run: RunLike, metric: string): boolean {
  return (run?.configJson?.invalidMetrics ?? []).includes(metric);
}
