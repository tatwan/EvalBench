import { useModels } from "@/hooks/use-models";
import { useEvalRuns, useAllEvalResults } from "@/hooks/use-eval";
import { Card } from "@/components/ui/Card";
import { ScoreBadge } from "@/components/ui/ScoreBadge";
import { MetricTooltip } from "@/components/ui/MetricTooltip";
import { Button } from "@/components/ui/Button";
import { Activity, Cpu, Clock, CheckCircle2, RefreshCw, Lightbulb, Swords } from "lucide-react";
import { formatDistanceToNow } from "date-fns";
import { Link } from "wouter";
import { useMemo, useState } from "react";
import { clsx } from "clsx";
import { computeCI } from "@/lib/stats";
import { isUnreliable, taskLabel } from "@/lib/runs";
import {
  Radar,
  RadarChart,
  PolarGrid,
  PolarAngleAxis,
  PolarRadiusAxis,
  Tooltip,
  ResponsiveContainer,
} from "recharts";

const SPEED_METRICS = new Set([
  "tokens_per_second",
  "total_latency_s",
  "load_latency_s",
  "prompt_tokens",
  "output_tokens",
  "perplexity",
  "Speed (T/s)",
]);

const TOOLTIP_COPY: Record<string, string> = {
  score: "Weighted average across all evaluated metrics. Includes confidence intervals when available.",
  rouge: "ROUGE-L: Longest Common Subsequence F1 between generated and reference text. Higher is better.",
  bleu: "BLEU: N-gram precision score. Higher is better, best for translation tasks.",
  latency: "Total latency per request. Lower is better.",
};

function humanizeStatus(status?: string | null) {
  const normalized = String(status ?? "").replace(/_/g, " ").trim();
  if (!normalized) return "Unknown";
  return normalized.charAt(0).toUpperCase() + normalized.slice(1);
}

function normalizeRadar(value: number) {
  if (!Number.isFinite(value)) return 0;
  if (value <= 1) return value * 100;
  return Math.min(value, 100);
}

export default function Dashboard() {
  const { data: models = [], isLoading: modelsLoading } = useModels();
  const { data: runs = [], isLoading: runsLoading, refetch: refetchRuns, isRefetching: isRefetchingRuns } = useEvalRuns();
  const { data: results = [], isLoading: resultsLoading, refetch: refetchResults, isRefetching: isRefetchingResults } = useAllEvalResults();
  const [chosenTask, setChosenTask] = useState<string | null>(null);
  const localModels = useMemo(() => (models as any[]).filter((model) => model.family !== "cloud"), [models]);
  const comparisonModels = useMemo(() => (models as any[]).filter((model) => model.family === "cloud"), [models]);

  const handleRefresh = async () => {
    await Promise.all([refetchRuns(), refetchResults()]);
  };

  const runMap = useMemo(() => {
    return Object.fromEntries((runs as any[]).map((r) => [r.id, r]));
  }, [runs]);

  const availableTasks = useMemo(() => {
    const tasks = new Set<string>();
    (runs as any[]).forEach((r) => {
      if (r.configJson?.taskType) tasks.add(r.configJson.taskType);
    });
    return Array.from(tasks).sort();
  }, [runs]);

  // Tasks are never averaged together, so one is always chosen: at first, the newest run's.
  const newestTask = useMemo(() => {
    const newest = [...(runs as any[])]
      .filter((r) => r.configJson?.taskType)
      .sort((a, b) => new Date(b.timestamp ?? 0).getTime() - new Date(a.timestamp ?? 0).getTime())[0];
    return newest?.configJson.taskType ?? null;
  }, [runs]);
  const selectedTask = chosenTask ?? newestTask;

  const filteredResults = useMemo(() => {
    return (results as any[]).filter((r) => {
      const run = runMap[r.runId];
      return !r.error && run?.configJson?.taskType === selectedTask && !isUnreliable(run);
    });
  }, [results, selectedTask, runMap]);

  const getMetricStats = (modelId: number, names: string[], source: any[]) => {
    const items = source.filter((r) => r.modelId === modelId && names.includes(r.metricName));
    if (items.length === 0) return null;
    const scores = items.map((r) => Number(r.score));
    return computeCI(scores);
  };

  const summaries = useMemo(() => {
    const qualityResults = (filteredResults as any[]).filter((r) => !SPEED_METRICS.has(r.metricName));
    const tasksByModel = new Map<number, Set<string>>();
    (results as any[]).filter((r) => !r.error && !isUnreliable(runMap[r.runId])).forEach((r) => {
      const task = runMap[r.runId]?.configJson?.taskType;
      if (!task) return;
      if (!tasksByModel.has(r.modelId)) tasksByModel.set(r.modelId, new Set());
      tasksByModel.get(r.modelId)!.add(task);
    });

    return (models as any[]).map((model) => {
      const modelResults = qualityResults.filter((r) => r.modelId === model.id);
      const avgScoreStats = computeCI(modelResults.map((r) => {
        const value = Number(r.score);
        return value > 1 ? value / 100 : value;
      }));
      const avgScore = avgScoreStats?.mean ?? 0;
      const rougeStats = getMetricStats(model.id, ["rougeL", "rouge_l", "rouge-l"], qualityResults);
      const bleuStats = getMetricStats(model.id, ["bleu", "sacrebleu"], qualityResults);
      const latencyStats = getMetricStats(
        model.id,
        ["total_latency_s", "latency"],
        filteredResults
      );
      const tasks = Array.from(tasksByModel.get(model.id) ?? []);
      return {
        ...model,
        avgScore,
        avgScoreMoe: avgScoreStats?.moe ?? null,
        rouge: rougeStats?.mean ?? null,
        rougeMoe: rougeStats?.moe ?? null,
        bleu: bleuStats?.mean ?? null,
        bleuMoe: bleuStats?.moe ?? null,
        latency: latencyStats?.mean ?? null,
        latencyMoe: latencyStats?.moe ?? null,
        tasks,
        qualityRowCount: modelResults.length,
        evalsCount: modelResults.length,
      };
    });
  }, [models, filteredResults, results, runMap]);

  const leaderboard = useMemo(() => {
    return summaries
      .filter((m) => m.evalsCount > 0)
      .sort((a, b) => b.avgScore - a.avgScore)
      .slice(0, 4);
  }, [summaries]);

  const leaderboardLocalCount = useMemo(
    () => leaderboard.filter((model) => model.family !== "cloud").length,
    [leaderboard]
  );

  const leaderboardComparisonCount = useMemo(
    () => leaderboard.filter((model) => model.family === "cloud").length,
    [leaderboard]
  );

  const radarData = useMemo(() => {
    const qualityResults = filteredResults.filter((r) => !SPEED_METRICS.has(r.metricName));
    const topModels = [...summaries]
      .filter((m) => m.evalsCount > 0)
      .sort((a, b) => b.avgScore - a.avgScore)
      .slice(0, 2);

    const metricMap: Record<string, any> = {};
    qualityResults.forEach((r) => {
      if (!topModels.find((m) => m.id === r.modelId)) return;
      if (!metricMap[r.metricName]) {
        metricMap[r.metricName] = { metric: r.metricName };
      }
      metricMap[r.metricName][r.modelId] = metricMap[r.metricName][r.modelId] ?? [];
      metricMap[r.metricName][r.modelId].push(Number(r.score));
    });

    const rows = Object.values(metricMap).map((m: any) => {
      const row: any = { subject: m.metric.replace(/_/g, " ") };
      topModels.forEach((model) => {
        const values = m[model.id] ?? [];
        const avg = values.length ? values.reduce((a: number, b: number) => a + b, 0) / values.length : 0;
        row[model.name] = normalizeRadar(avg);
      });
      return row;
    });

    return { rows, topModels };
  }, [filteredResults, summaries]);

  const recentRuns = useMemo(() => {
    return [...(runs as any[])]
      .sort((a, b) => {
        const aTime = a.timestamp ? new Date(a.timestamp).getTime() : 0;
        const bTime = b.timestamp ? new Date(b.timestamp).getTime() : 0;
        return bTime - aTime;
      })
      .slice(0, 3);
  }, [runs]);

  const stats = [
    {
      label: "Local Models",
      value: localModels.length,
      detail: comparisonModels.length > 0
        ? `${comparisonModels.length} comparison models tracked separately`
        : "Ollama-first catalog ready for evaluation",
      icon: Cpu,
      tone: "bg-violet-100 text-violet-600",
    },
    {
      label: "Eval Runs Total",
      value: runs.length,
      detail: runs.length > 0 ? "Run History tracks active and completed evaluations." : "No runs recorded yet.",
      icon: Activity,
      tone: "bg-amber-100 text-amber-600",
    },
    {
      label: "Stored Rows",
      value: results.length,
      detail: "Successful score rows written by the evaluation pipeline.",
      icon: CheckCircle2,
      tone: "bg-emerald-100 text-emerald-600",
    },
    {
      label: "Active Evals",
      value: runs.filter((r) => r.status === "running" || r.status === "cancel_requested").length,
      detail: "Runs currently evaluating or waiting to finish cleanup.",
      icon: Clock,
      tone: "bg-rose-100 text-rose-600",
    },
  ];

  if (modelsLoading || runsLoading || resultsLoading) {
    return <div className="flex items-center justify-center h-64"><div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary"></div></div>;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-extrabold text-foreground">Dashboard</h1>
          <p className="text-sm text-muted-foreground mt-1">
            Your local-first LLM evaluation workspace - Updated{" "}
            {recentRuns[0]?.timestamp
              ? formatDistanceToNow(new Date(recentRuns[0].timestamp), { addSuffix: true })
              : "just now"}
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={handleRefresh} disabled={isRefetchingRuns || isRefetchingResults}>
          <RefreshCw className={clsx("w-4 h-4 mr-2", (isRefetchingRuns || isRefetchingResults) && "animate-spin")} />
          Refresh
        </Button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        {stats.map((stat) => {
          const Icon = stat.icon;
          return (
            <Card key={stat.label} className="p-4 shadow-soft">
              <div className="flex items-center gap-3">
                <div className={clsx("h-10 w-10 rounded-lg flex items-center justify-center", stat.tone)}>
                  <Icon className="w-5 h-5" />
                </div>
                <div>
                  <div className="text-2xl font-extrabold text-foreground">{stat.value}</div>
                  <div className="text-xs font-medium text-muted-foreground">{stat.label}</div>
                  <div className="mt-1 text-[11px] text-muted-foreground">{stat.detail}</div>
                </div>
              </div>
            </Card>
          );
        })}
      </div>

      <div className="rounded-xl border border-border bg-card p-4">
        <div className="text-sm font-semibold text-foreground">How To Read These Scores</div>
        <div className="mt-2 grid grid-cols-1 md:grid-cols-3 gap-3 text-xs text-muted-foreground">
          <div>
            Overall score averages successful non-speed quality metrics for the current task filter. Here, "quality rows" means scorer outputs that completed successfully.
          </div>
          <div>
            Confidence intervals show how noisy the average is. Wider bands mean less stable comparisons.
          </div>
          <div>
            Latency and token-speed metrics stay separate so slow models do not look worse on quality.
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[1fr_320px] gap-4">
        <Card className="p-0 overflow-hidden">
          <div className="px-5 py-4 border-b border-border flex items-center justify-between">
            <div>
              <div className="text-sm font-semibold text-foreground">Model Leaderboard</div>
              <div className="text-xs text-muted-foreground">
                {selectedTask ? `Sorted by quality score for ${taskLabel(selectedTask)}` : "Run an evaluation to rank your models"}
              </div>
              <div className="text-[11px] text-muted-foreground mt-1">
                Failed scorer/provider rows stay visible elsewhere, but this ranking uses successful quality rows only so speed and broken pairs do not distort the ordering.
              </div>
            </div>
            <div className="flex flex-wrap justify-end gap-2">
              {availableTasks.map((task: string) => (
                <button
                  key={task}
                  onClick={() => setChosenTask(task)}
                  aria-pressed={selectedTask === task}
                  className={clsx(
                    "text-[11px] font-semibold px-2 py-1 rounded-md border",
                    selectedTask === task ? "bg-violet-100 text-violet-700 border-violet-200" : "text-muted-foreground border-border"
                  )}
                >
                  {taskLabel(task)}
                </button>
              ))}
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-[11px] uppercase tracking-wider text-muted-foreground border-b border-border">
                  <th className="text-left px-5 py-3 w-8">#</th>
                  <th className="text-left px-5 py-3">Model</th>
                  <th className="text-left px-5 py-3">Score <MetricTooltip description={TOOLTIP_COPY.score} /></th>
                  <th className="text-left px-5 py-3">ROUGE-L <MetricTooltip description={TOOLTIP_COPY.rouge} /></th>
                  <th className="text-left px-5 py-3">BLEU <MetricTooltip description={TOOLTIP_COPY.bleu} /></th>
                  <th className="text-left px-5 py-3">Latency <MetricTooltip description={TOOLTIP_COPY.latency} /></th>
                  <th className="text-left px-5 py-3">Tasks</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {leaderboard.map((model, index) => (
                  <tr key={model.id} className="hover:bg-muted/50">
                    <td className="px-5 py-3 text-muted-foreground font-semibold">{index + 1}</td>
                    <td className="px-5 py-3">
                      <div className="flex items-center gap-3">
                        <div className="h-8 w-8 rounded-lg bg-gradient-to-br from-violet-500 to-violet-400 text-white flex items-center justify-center text-xs font-bold">
                          {model.name?.[0]?.toUpperCase() ?? "M"}
                        </div>
                        <div>
                          <div className="font-mono text-sm font-semibold">{model.name}</div>
                          <div className="text-[11px] text-muted-foreground">{model.params ?? "Local model"}</div>
                        </div>
                      </div>
                    </td>
                    <td className="px-5 py-3">
                      <div className="flex flex-col gap-1">
                        <div className="flex items-center gap-2">
                          <ScoreBadge value={model.avgScore * 100} format="percent" precision={1} />
                          <div className="h-1.5 w-14 rounded-full bg-muted overflow-hidden">
                            <div className="h-full bg-emerald-500" style={{ width: `${Math.min(model.avgScore * 100, 100)}%` }} />
                          </div>
                        </div>
                        {model.avgScoreMoe !== null && model.avgScoreMoe > 0 ? (
                          <div className="text-[10px] text-muted-foreground">± {(model.avgScoreMoe * 100).toFixed(1)}%</div>
                        ) : null}
                        <div className="text-[10px] text-muted-foreground">{model.qualityRowCount} quality rows</div>
                      </div>
                    </td>
                    <td className="px-5 py-3">
                      {model.rouge !== null ? (
                        <div className="flex flex-col gap-1">
                          <ScoreBadge value={model.rouge} metric="rougeL" />
                          {model.rougeMoe !== null && model.rougeMoe > 0 ? (
                            <span className="text-[10px] text-muted-foreground">± {model.rougeMoe.toFixed(3)}</span>
                          ) : null}
                        </div>
                      ) : (
                        <span className="text-muted-foreground">-</span>
                      )}
                    </td>
                    <td className="px-5 py-3">
                      {model.bleu !== null ? (
                        <div className="flex flex-col gap-1">
                          <ScoreBadge value={model.bleu} metric="bleu" />
                          {model.bleuMoe !== null && model.bleuMoe > 0 ? (
                            <span className="text-[10px] text-muted-foreground">± {model.bleuMoe.toFixed(3)}</span>
                          ) : null}
                        </div>
                      ) : (
                        <span className="text-muted-foreground">-</span>
                      )}
                    </td>
                    <td className="px-5 py-3">
                      {model.latency !== null ? (
                        <div className="flex flex-col gap-1">
                          <span className="font-mono text-xs text-muted-foreground">{model.latency.toFixed(2)}s</span>
                          {model.latencyMoe !== null && model.latencyMoe > 0 ? (
                            <span className="text-[10px] text-muted-foreground">± {model.latencyMoe.toFixed(2)}s</span>
                          ) : null}
                        </div>
                      ) : (
                        <span className="text-muted-foreground">-</span>
                      )}
                    </td>
                    <td className="px-5 py-3">
                      <div className="flex gap-1.5 flex-wrap">
                        {model.tasks.length ? (
                          model.tasks.slice(0, 2).map((task: string) => (
                            <span key={task} className="text-[10px] font-semibold px-2 py-0.5 rounded bg-muted text-muted-foreground">
                              {taskLabel(task)}
                            </span>
                          ))
                        ) : (
                          <span className="text-muted-foreground text-xs">-</span>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
                {leaderboard.length === 0 && (
                  <tr>
                    <td colSpan={7} className="px-5 py-8 text-center text-muted-foreground">
                      {selectedTask
                        ? `No reliable scores for ${taskLabel(selectedTask)} yet. Run it again from the Eval Wizard.`
                        : "No evaluation data yet. Start with the Eval Wizard."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="px-5 py-3 border-t border-border text-xs text-muted-foreground flex items-center justify-between gap-4">
            <span>
              Showing {leaderboard.length} evaluated models
              {leaderboard.length > 0
                ? ` (${leaderboardLocalCount} local${leaderboardComparisonCount > 0 ? `, ${leaderboardComparisonCount} comparison` : ""})`
                : ""}
              . Task tags reflect where each model has successful quality rows, and task-specific metrics appear only where they apply.
            </span>
            <Link href="/models" className="text-violet-600 font-semibold">View All -&gt;</Link>
          </div>
        </Card>

        <div className="flex flex-col gap-4">
          <Card className="p-4">
            <div className="mb-2">
              <div className="text-sm font-semibold text-foreground">Capability Radar</div>
              <div className="text-xs text-muted-foreground">Top models compared</div>
            </div>
            <div className="h-56 w-full">
              {radarData.rows.length >= 3 ? (
                <ResponsiveContainer width="100%" height="100%">
                  <RadarChart cx="50%" cy="50%" outerRadius="70%" data={radarData.rows}>
                    <PolarGrid stroke="hsl(var(--border))" />
                    <PolarAngleAxis dataKey="subject" tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }} />
                    <PolarRadiusAxis angle={30} domain={[0, 100]} tick={false} axisLine={false} />
                    <Tooltip
                      contentStyle={{ backgroundColor: "hsl(var(--card))", borderColor: "hsl(var(--border))", borderRadius: "8px" }}
                      itemStyle={{ fontSize: 12 }}
                    />
                    {radarData.topModels.map((m, i) => (
                      <Radar
                        key={m.id}
                        name={m.name}
                        dataKey={m.name}
                        stroke={i === 0 ? "#7C3AED" : "#0284C7"}
                        fill={i === 0 ? "#7C3AED" : "#0284C7"}
                        fillOpacity={0.15}
                      />
                    ))}
                  </RadarChart>
                </ResponsiveContainer>
              ) : (
                <div className="h-full flex items-center justify-center text-muted-foreground text-xs border border-dashed border-border rounded-lg">
                  Not enough data yet.
                </div>
              )}
            </div>
          </Card>

          <Card className="p-4">
            <div className="text-sm font-semibold text-foreground mb-3">Recent Activity</div>
            <div className="space-y-3">
              {recentRuns.map((run) => (
                <div key={run.id} className="flex items-start gap-3">
                  <div className={clsx(
                    "h-7 w-7 rounded-md flex items-center justify-center",
                    run.status === "completed"
                      ? "bg-emerald-100 text-emerald-600"
                      : run.status === "failed"
                        ? "bg-rose-100 text-rose-600"
                        : run.status === "cancelled" || run.status === "cancel_requested"
                          ? "bg-slate-200 text-slate-700"
                          : "bg-violet-100 text-violet-600"
                  )}>
                    {run.status === "completed" ? <CheckCircle2 className="w-4 h-4" /> : <Swords className="w-4 h-4" />}
                  </div>
                  <div>
                    <div className="text-sm font-semibold">
                      {run.configJson?.taskType ? taskLabel(run.configJson.taskType) : "Eval run"}
                      <span className="ml-2 text-xs font-medium text-muted-foreground">({humanizeStatus(run.status)})</span>
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {run.timestamp ? formatDistanceToNow(new Date(run.timestamp), { addSuffix: true }) : "Unknown time"}
                    </div>
                    {run.configJson?.completedWithErrors ? (
                      <div className="text-[11px] text-amber-700 mt-1">Completed with failed pairs excluded from score summaries.</div>
                    ) : null}
                  </div>
                </div>
              ))}
              {recentRuns.length === 0 && (
                <div className="text-xs text-muted-foreground">No recent activity yet.</div>
              )}
            </div>
          </Card>
        </div>
      </div>

      <div className="rounded-xl border border-violet-100 bg-gradient-to-r from-violet-50 to-emerald-50 p-4 flex items-center gap-4">
        <Lightbulb className="h-6 w-6 text-violet-600" />
        <div className="flex-1">
          <div className="text-sm font-bold text-violet-700">New to LLM evaluation?</div>
          <div className="text-sm text-violet-900/70">
            Start with <span className="font-semibold">Eval Wizard</span> to auto-pick metrics, or visit the{" "}
            <span className="font-semibold">Metric Guide</span> to learn which score means what.
          </div>
        </div>
        <Link href="/evaluate" className="text-sm font-semibold text-violet-700">Start Evaluating -&gt;</Link>
      </div>
    </div>
  );
}
