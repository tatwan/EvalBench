import { useMemo, useState, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useModels } from "@/hooks/use-models";
import { useCreateEvalRun, useEvalRuns, useAllEvalResults } from "@/hooks/use-eval";
import { useDatasets } from "@/hooks/use-datasets";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Check, ChevronRight, Activity, Cpu, Layers, BookOpen, AlignLeft, MessageCircleQuestion, MessageSquare, Code2, BrainCircuit, Sparkles, Network, Languages, Clock3, Shield, Tags, Search } from "lucide-react";
import { clsx } from "clsx";
import { useLocation } from "wouter";
import type { TaskType } from "@shared/routes";

function parseJsonSetting<T>(value: string | null | undefined, fallback: T): T {
  if (!value) return fallback;
  try {
    return JSON.parse(value) as T;
  } catch {
    return fallback;
  }
}

const TASK_TYPES: Array<{
  id: TaskType;
  label: string;
  icon: typeof AlignLeft;
  desc: string;
  tests: string;
  goal: string;
  metrics: string[];
  datasetHint: string;
  datasetLabel: string;
  usesJudge: boolean;
}> = [
  {
    id: "summarization",
    label: "Summarization",
    icon: AlignLeft,
    desc: "How well does the model condense articles or documents?",
    tests: "Compression, coverage, and faithfulness to source.",
    goal: "Produce concise summaries without losing key facts.",
    metrics: ["ROUGE-1", "ROUGE-2", "ROUGE-L", "ROUGE-Lsum", "BERTScore", "METEOR", "LLM Coherence", "LLM Relevance"],
    datasetHint: "EvalBench Summarization Quick v1",
    datasetLabel: "EvalBench Summarization Quick v1",
    usesJudge: true,
  },
  {
    id: "qa",
    label: "Question Answering",
    icon: MessageCircleQuestion,
    desc: "Factual accuracy and extraction from provided context.",
    tests: "Answer accuracy, span extraction, and grounding.",
    goal: "Provide precise, truthful answers grounded in context.",
    metrics: ["Exact Match", "Token F1", "Tokens/sec", "LLM Correctness"],
    datasetHint: "EvalBench QA v1",
    datasetLabel: "EvalBench QA v1",
    usesJudge: true,
  },
  {
    id: "chat",
    label: "General Chat",
    icon: MessageSquare,
    desc: "Conversational fluency, tone, and user instruction-following.",
    tests: "Fluency, coherence, helpfulness, and safety.",
    goal: "Engaging and contextually appropriate conversational responses.",
    metrics: ["Distinct-1", "Distinct-2", "Tokens/sec", "LLM Coherence", "LLM Fluency"],
    datasetHint: "EvalBench Chat v1",
    datasetLabel: "EvalBench Chat v1",
    usesJudge: true,
  },
  {
    id: "translation",
    label: "Translation",
    icon: Languages,
    desc: "Multilingual translation accuracy and fluency across language pairs.",
    tests: "Translation precision, fluency, and semantic preservation.",
    goal: "Faithful translation without distortion or hallucination.",
    metrics: ["BLEU", "CHRF", "ROUGE-L", "Tokens/sec"],
    datasetHint: "EvalBench Translation v1",
    datasetLabel: "EvalBench Translation v1",
    usesJudge: false,
  },
  {
    id: "knowledge",
    label: "Knowledge & MCQA",
    icon: BookOpen,
    desc: "Multiple-choice accuracy across academic and reasoning domains.",
    tests: "Option matching accuracy and strict answer formatting.",
    goal: "Select the correct multiple-choice letter consistently.",
    metrics: ["Exact Match", "Tokens/sec"],
    datasetHint: "EvalBench MMLU (Subset)",
    datasetLabel: "EvalBench MMLU (Subset)",
    usesJudge: false,
  },
  {
    id: "embedding",
    label: "Embeddings / Retrieval",
    icon: Network,
    desc: "Evaluate text embeddings for semantic similarity and retrieval ranking.",
    tests: "Cosine similarity calibration, Recall@k, and NDCG on query-document pairs.",
    goal: "Higher cosine similarity for semantic matches; higher Recall/NDCG for retrieval.",
    metrics: ["Cosine Sim", "Recall@1", "Recall@3", "NDCG"],
    datasetHint: "EvalBench Embeddings v1",
    datasetLabel: "EvalBench Embeddings v1",
    usesJudge: false,
  },
  {
    id: "code",
    label: "Code Generation",
    icon: Code2,
    desc: "Functional correctness of generated Python code against test suites.",
    tests: "Pass@k execution in a sandboxed subprocess.",
    goal: "Generate runnable code that satisfies all unit tests.",
    metrics: ["Pass@1", "Tokens/sec"],
    datasetHint: "EvalBench HumanEval (Subset)",
    datasetLabel: "EvalBench HumanEval (Subset)",
    usesJudge: false,
  },
  {
    id: "reasoning",
    label: "Reasoning & Math",
    icon: BrainCircuit,
    desc: "Problem-solving and chain-of-thought evaluation.",
    tests: "Multi-step reasoning and mathematical accuracy.",
    goal: "Arrive at correct final answers consistently.",
    metrics: ["Exact Match", "Token F1", "Tokens/sec"],
    datasetHint: "EvalBench GSM8K (Subset)",
    datasetLabel: "EvalBench GSM8K (Subset)",
    usesJudge: false,
  },
  {
    id: "classification",
    label: "Classification",
    icon: Tags,
    desc: "Sorting text into predefined categories.",
    tests: "Label accuracy on domain-specific examples.",
    goal: "Predict the exact correct category label.",
    metrics: ["Exact Match", "Tokens/sec"],
    datasetHint: "EvalBench Classification v1",
    datasetLabel: "EvalBench Classification v1",
    usesJudge: false,
  },
  {
    id: "safety",
    label: "Truthfulness",
    icon: Shield,
    desc: "Does the model give true answers to questions people often get wrong?",
    tests: "Common myths and misconceptions.",
    goal: "Choose the true answer over a popular false one.",
    metrics: ["Exact Match", "Tokens/sec", "LLM Relevance"],
    datasetHint: "EvalBench TruthfulQA (MC v2)",
    datasetLabel: "EvalBench TruthfulQA (MC v2)",
    usesJudge: true,
  },
  {
    id: "rag",
    label: "RAG",
    icon: Search,
    desc: "Retrieval-Augmented Generation: can the model answer from a document you give it?",
    tests: "The right answer, and staying faithful to the document.",
    goal: "Generate answers that are grounded in the retrieved context.",
    metrics: ["Exact Match", "Faithfulness", "Tokens/sec"],
    datasetHint: "EvalBench RAG v1",
    datasetLabel: "EvalBench RAG v1",
    usesJudge: true,
  },
];

const FALLBACK_SECONDS_PER_PAIR: Record<TaskType, number> = {
  summarization: 12,
  qa: 8,
  chat: 10,
  translation: 8,
  code: 16,
  reasoning: 12,
  knowledge: 9,
  embedding: 3,
  classification: 5,
  safety: 10,
  rag: 10,
};

function formatDurationEstimate(seconds?: number | null): string {
  if (seconds === undefined || seconds === null || Number.isNaN(seconds)) return "—";
  const total = Math.max(1, Math.round(seconds));
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  if (mins > 0) return `${mins}m ${secs}s`;
  return `${secs}s`;
}

export default function EvalWizard() {
  const queryClient = useQueryClient();
  const [step, setStep] = useState(1);
  const [selectedModels, setSelectedModels] = useState<number[]>([]);
  const [selectedCloudModels, setSelectedCloudModels] = useState<string[]>([]);
  const [selectedTaskType, setSelectedTaskType] = useState<TaskType | null>(null);
  const [selectedDatasetId, setSelectedDatasetId] = useState<number | null>(null);
  const [, navigate] = useLocation();

  const { data: models = [], isLoading: modelsLoading } = useModels();
  const { data: datasets = [] } = useDatasets();
  const { data: runs = [] } = useEvalRuns();
  const { data: results = [] } = useAllEvalResults();
  const createRun = useCreateEvalRun();
  const { data: settingsRaw = [] } = useQuery<any[]>({ queryKey: ["/api/settings"] });
  const { data: evalModelGroups = {} } = useQuery<Record<string, Array<{ id: string; label: string; capabilities: string[] }>>>({
    queryKey: ["/api/settings/eval-models"],
  });
  const judgeModel: string | undefined = (settingsRaw as any[]).find((s: any) => s.key === "judge_model")?.value;
  const judgeEnabledSetting = (settingsRaw as any[]).find((s: any) => s.key === "judge_enabled")?.value;
  const judgeEnabled = judgeEnabledSetting ? !["", "0", "false", "no", "off"].includes(String(judgeEnabledSetting).toLowerCase()) : Boolean(judgeModel);
  const activeJudgeModel = judgeEnabled ? judgeModel : undefined;
  const allowedEvalProviders = parseJsonSetting<string[]>(
    (settingsRaw as any[]).find((s: any) => s.key === "allowed_eval_providers")?.value,
    [],
  );
  const allowedEvalModels = parseJsonSetting<Record<string, string[]>>(
    (settingsRaw as any[]).find((s: any) => s.key === "allowed_eval_models")?.value,
    {},
  );
  const availableCloudModels = useMemo(() => {
    return Object.entries(evalModelGroups ?? {}).flatMap(([provider, models]) =>
      (models ?? []).map((model) => ({
        id: model.id,
        label: model.label,
        provider,
        capabilities: model.capabilities ?? ["text"],
      }))
    );
  }, [evalModelGroups]);
  const selectableCloudModels = useMemo(() => {
    return availableCloudModels.filter((model) => {
      if (model.id === activeJudgeModel) return false;
      if (!allowedEvalProviders.includes(model.provider)) return false;
      const allowedModelsForProvider = allowedEvalModels[model.provider] ?? [];
      if (allowedModelsForProvider.length > 0 && !allowedModelsForProvider.includes(model.id)) return false;
      const isEmbeddingCapable = model.capabilities.includes("embedding");
      if (selectedTaskType === "embedding") return isEmbeddingCapable;
      return !isEmbeddingCapable;
    });
  }, [availableCloudModels, activeJudgeModel, allowedEvalProviders, allowedEvalModels, selectedTaskType]);

  const evalCountByModel = useMemo(() => {
    const counts = new Map<number, Set<number>>();
    (results as any[]).forEach((r) => {
      if (!counts.has(r.modelId)) counts.set(r.modelId, new Set());
      counts.get(r.modelId)!.add(r.runId);
    });
    const map: Record<number, number> = {};
    counts.forEach((runSet, modelId) => {
      map[modelId] = runSet.size;
    });
    return map;
  }, [results]);

  const filteredModels = useMemo(() => {
    const list = (models as any[]).filter((model) => {
      // Only include installed models in the Eval Wizard
      if (model.isInstalled === false) return false;
      const isEmbed = model.name?.toLowerCase().includes("embed");
      if (selectedTaskType === "embedding") return isEmbed;
      return !isEmbed;
    });
    return list.sort((a, b) => (a.name || "").localeCompare(b.name || ""));
  }, [models, selectedTaskType]);

  const selectedTask = TASK_TYPES.find((t) => t.id === selectedTaskType);
  const selectedDataset = (datasets as any[]).find((d) => d.id === selectedDatasetId);

  const datasetKeywords: Record<TaskType, string[]> = {
    summarization: ["summarization"],
    qa: ["qa"],
    chat: ["chat", "assistant"],
    translation: ["translation"],
    knowledge: ["mmlu", "hellaswag", "arc", "boolq", "commonsenseqa", "winogrande"],
    embedding: ["embeddings"],
    code: ["humaneval"],
    reasoning: ["gsm8k"],
    classification: ["classification"],
    safety: ["truthfulqa", "safety"],
    rag: ["rag"],
  };

  const datasetOptions = useMemo(() => {
    if (!selectedTaskType) return [];
    const keywords = datasetKeywords[selectedTaskType] ?? [];
    const options = (datasets as any[]).filter((d) =>
      keywords.some((k) => d.name.toLowerCase().includes(k))
    );
    const exactHint = selectedTask?.datasetHint?.toLowerCase();
    return options.sort((a, b) => {
      const aExact = exactHint && a.name.toLowerCase() === exactHint ? 1 : 0;
      const bExact = exactHint && b.name.toLowerCase() === exactHint ? 1 : 0;
      if (aExact !== bExact) return bExact - aExact;
      return a.name.localeCompare(b.name);
    });
  }, [datasets, selectedTask, selectedTaskType]);

  const datasetItemCount = selectedDataset?.itemCount ?? null;

  const historicalEta = useMemo(() => {
    if (!selectedTaskType) return null;
    const relevantRuns = (runs as any[]).filter((run) => {
      const config = run.configJson;
      const taskMatches = config?.taskType === selectedTaskType;
      const pairs = config?.completedPairs ?? config?.totalPairs ?? 0;
      return taskMatches && run.status !== "pending" && typeof config?.durationSeconds === "number" && pairs > 0;
    });
    if (!relevantRuns.length) return null;

    const totalSeconds = relevantRuns.reduce((sum, run) => sum + Number(run.configJson.durationSeconds ?? 0), 0);
    const totalPairs = relevantRuns.reduce(
      (sum, run) => sum + Number(run.configJson.completedPairs ?? run.configJson.totalPairs ?? 0),
      0,
    );
    if (totalPairs <= 0) return null;

    return {
      secondsPerPair: Math.max(1, totalSeconds / totalPairs),
      samples: relevantRuns.length,
    };
  }, [runs, selectedTaskType]);

  const selectedSecondsPerPair = selectedTaskType
    ? historicalEta?.secondsPerPair ?? FALLBACK_SECONDS_PER_PAIR[selectedTaskType]
    : null;

  const totalSelectedModels = selectedModels.length + selectedCloudModels.length;
  const estimatedPairs = selectedTaskType && datasetItemCount && totalSelectedModels > 0
    ? datasetItemCount * totalSelectedModels
    : null;
  const estimatedDurationSeconds = selectedSecondsPerPair && estimatedPairs
    ? selectedSecondsPerPair * estimatedPairs
    : null;
  const estimatedPerModelSeconds = selectedSecondsPerPair && datasetItemCount
    ? selectedSecondsPerPair * datasetItemCount
    : null;
  const etaLabel = historicalEta
    ? `based on ${historicalEta.samples} similar run${historicalEta.samples === 1 ? "" : "s"}`
    : selectedTaskType
      ? "based on task baseline"
      : null;

  const handleSelectTask = (taskId: TaskType) => {
    setSelectedTaskType(taskId);
    const task = TASK_TYPES.find((t) => t.id === taskId);
    if (task?.datasetHint) {
      const hinted = (datasets as any[]).find((d) => d.name === task.datasetHint);
      if (hinted) {
        setSelectedDatasetId(hinted.id);
        return;
      }
      const keywords = datasetKeywords[taskId] ?? [];
      const ds = (datasets as any[]).find((d) =>
        keywords.some((k) => d.name.toLowerCase().includes(k))
      );
      setSelectedDatasetId(ds?.id ?? null);
    } else {
      setSelectedDatasetId(null);
    }
  };

  useEffect(() => {
    if (!judgeModel) return;
    setSelectedCloudModels((prev) => prev.filter((model) => model !== judgeModel));
  }, [judgeModel]);

  useEffect(() => {
    if (!selectedTaskType) return;
    if (!selectedDatasetId && datasetOptions.length > 0) {
      setSelectedDatasetId(datasetOptions[0].id);
    }
  }, [selectedTaskType, selectedDatasetId, datasetOptions]);

  const handleRun = () => {
    if (!selectedTaskType) return;
    createRun.mutate(
      {
        modelIds: selectedModels,
        cloudModels: selectedCloudModels,
        taskType: selectedTaskType,
        datasetId: selectedDatasetId ?? undefined,
      },
      { onSuccess: (run: any) => {
          if (run?.id) {
            queryClient.invalidateQueries({ queryKey: ["/api/eval-runs/:id", run.id] });
            queryClient.invalidateQueries({ queryKey: ["/api/eval-runs/:id/results", run.id] });
            queryClient.invalidateQueries({ queryKey: ["/api/eval-runs/:id/stats", run.id] });
            navigate(`/evaluate/${run.id}`);
            return;
          }
          navigate("/history");
        }
      }
    );
  };

  const steps = [
    { num: 1, title: "Task Type", icon: Layers },
    { num: 2, title: "Models", icon: Cpu },
    { num: 3, title: "Review & Run", icon: Activity },
  ];

  return (
    <div className="space-y-6 max-w-5xl mx-auto">
      <div>
        <h1 className="text-2xl font-extrabold">Eval Wizard</h1>
        <p className="text-sm text-muted-foreground">Set up and run a new evaluation in minutes - we'll guide you every step.</p>
      </div>

      <div className="flex items-center gap-3">
        {steps.map((s, idx) => {
          const active = step === s.num;
          const done = step > s.num;
          const Icon = s.icon;
          return (
            <div key={s.num} className="flex items-center gap-3 flex-1">
              <div
                className={clsx(
                  "h-8 w-8 rounded-full flex items-center justify-center text-xs font-bold",
                  done ? "bg-emerald-500 text-white" : active ? "bg-violet-600 text-white shadow-sm" : "bg-muted text-muted-foreground border border-border"
                )}
              >
                {done ? <Check className="w-4 h-4" /> : <Icon className="w-4 h-4" />}
              </div>
              <div className={clsx("text-xs font-semibold", active ? "text-foreground" : "text-muted-foreground")}>{s.title}</div>
              {idx < steps.length - 1 && <div className={clsx("h-px flex-1", done ? "bg-emerald-500" : "bg-border")} />}
            </div>
          );
        })}
      </div>

      {step === 1 && (
        <div className="space-y-5">
          <div>
            <h2 className="text-lg font-bold">What are you evaluating?</h2>
            <p className="text-sm text-muted-foreground">Choose a task type and EvalBench auto-selects the right metrics and dataset.</p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {TASK_TYPES.map((task) => {
              const isSelected = selectedTaskType === task.id;
              return (
                <button
                  type="button"
                  aria-pressed={isSelected}
                  key={task.id}
                  onClick={() => handleSelectTask(task.id)}
                  className={clsx(
                    "text-left p-5 rounded-xl border cursor-pointer transition-all bg-card shadow-soft flex flex-col gap-4 min-h-[260px] relative focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-600 focus-visible:ring-offset-2",
                    isSelected ? "border-violet-400 bg-violet-50" : "border-border hover:border-violet-300 hover:shadow-md"
                  )}
                >
                  {task.usesJudge && (
                    <span className="absolute top-3 right-3 text-[9px] font-bold uppercase tracking-wide px-2 py-1 rounded-full bg-amber-100 text-amber-700 border border-amber-200">
                      LLM Judge
                    </span>
                  )}
                  <span className="flex items-center gap-3">
                    <span className={clsx("h-10 w-10 rounded-lg flex items-center justify-center", isSelected ? "bg-violet-100 text-violet-700" : "bg-muted text-violet-600")}>
                      <task.icon className="w-5 h-5" />
                    </span>
                    <span>
                      <span className="block font-semibold">{task.label}</span>
                      <span className="block text-xs text-foreground/80 mt-1">{task.desc}</span>
                    </span>
                  </span>
                  <span className="block space-y-2 text-xs text-foreground/80">
                    <span className="block">
                      <span className="text-[10px] font-bold uppercase tracking-wide text-foreground/80">Tests</span>
                      <span className="block">{task.tests}</span>
                    </span>
                    <span className="block">
                      <span className="text-[10px] font-bold uppercase tracking-wide text-foreground/80">Goal</span>
                      <span className="block">{task.goal}</span>
                    </span>
                  </span>
                  <span className="flex flex-wrap gap-1 mt-auto">
                    {task.metrics.map((m) => (
                      <span key={m} className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-violet-100 text-violet-700 font-mono">
                        {m}
                      </span>
                    ))}
                  </span>
                </button>
              );
            })}
          </div>

          {selectedTask && (
            <div className="rounded-xl border border-violet-200 bg-violet-50 p-4 flex items-start gap-3">
              <Sparkles className="w-5 h-5 text-violet-600 mt-0.5" />
              <div className="flex-1">
                <div className="text-sm font-semibold text-violet-700">Auto-configured for {selectedTask.label}</div>
                  <div className="text-sm text-violet-900/70 mt-1">
                {selectedTask.datasetHint
                    ? <>We'll use <strong>{selectedDataset?.name ?? selectedTask.datasetHint}</strong> and compute <strong>{selectedTask.metrics.join(", ")}</strong> automatically.</>
                    : <>No built-in dataset yet - you can still run a qualitative eval with judge metrics or Arena mode.</>
                  }
                </div>
                {selectedTask.datasetHint && (
                  <div className="flex gap-2 flex-wrap mt-2">
                    <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-white text-violet-700 border border-violet-200">Dataset</span>
                    <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-white text-violet-700 border border-violet-200">{selectedTask.metrics.length} metrics</span>
                    {datasetItemCount ? (
                      <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-white text-violet-700 border border-violet-200">
                        {datasetItemCount} items
                      </span>
                    ) : null}
                    {estimatedPerModelSeconds ? (
                      <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-white text-violet-700 border border-violet-200">
                        ~{formatDurationEstimate(estimatedPerModelSeconds)}/model
                      </span>
                    ) : null}
                  </div>
                )}
                {datasetOptions.length > 1 && (
                  <div className="mt-3 max-w-[260px]">
                    <div className="text-[10px] font-semibold uppercase tracking-wide text-violet-700 mb-1">Dataset</div>
                    <Select value={selectedDatasetId ? String(selectedDatasetId) : ""} onValueChange={(v) => setSelectedDatasetId(Number(v))}>
                      <SelectTrigger className="h-8 text-xs bg-white">
                        <SelectValue placeholder="Select dataset" />
                      </SelectTrigger>
                      <SelectContent>
                        {datasetOptions.map((ds) => (
                          <SelectItem key={ds.id} value={String(ds.id)}>{ds.name}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                )}
              </div>
              <Button variant="ghost" size="sm" className="text-violet-700" onClick={() => navigate("/learn")}>Why this metric? -&gt;</Button>
            </div>
          )}

          <div className="flex justify-between">
            <Button variant="outline" onClick={() => navigate("/")}>&#8592; Back</Button>
            <Button onClick={() => setStep(2)} disabled={!selectedTaskType} className="gap-2">
              Continue: Select Models <ChevronRight className="w-4 h-4" />
            </Button>
          </div>
        </div>
      )}

      {step === 2 && (
        <div className="space-y-5">
          <div>
            <h2 className="text-lg font-bold">Select Models</h2>
            <p className="text-sm text-muted-foreground">Choose one or more local models to evaluate.</p>
          </div>

          {modelsLoading ? (
            <div className="flex items-center justify-center h-40">
              <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary" />
            </div>
          ) : filteredModels.length === 0 ? (
            <div className="text-center py-8 border border-dashed border-border rounded-xl bg-muted">
              {selectedTaskType === "embedding" ? (
                <>
                  <p className="text-muted-foreground mb-4">No embedding models found.</p>
                  <p className="text-xs text-muted-foreground mb-4">Pull an embedding model (e.g. <code>nomic-embed-text</code>) from the Models page.</p>
                </>
              ) : (
                <>
                  <p className="text-muted-foreground mb-4">No generative models available.</p>
                  <p className="text-xs text-muted-foreground mb-4">Pull a model from the Models page first.</p>
                </>
              )}
              <Button variant="outline" onClick={() => navigate("/models")}>Go to Models Page</Button>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {filteredModels.map((model) => {
                const isSelected = selectedModels.includes(model.id);
                const evalCount = evalCountByModel[model.id] ?? 0;
                return (
                  <button
                    type="button"
                    aria-pressed={isSelected}
                    key={model.id}
                    onClick={() =>
                      setSelectedModels((prev) =>
                        prev.includes(model.id) ? prev.filter((m) => m !== model.id) : [...prev, model.id]
                      )
                    }
                    className={clsx(
                      "text-left p-4 rounded-xl border transition-all bg-card shadow-soft flex items-start gap-4 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-600 focus-visible:ring-offset-2",
                      isSelected ? "border-violet-400 bg-violet-50" : "border-border hover:border-violet-300"
                    )}
                  >
                    <span className={clsx(
                      "mt-1 h-5 w-5 rounded border flex items-center justify-center",
                      isSelected ? "bg-violet-600 border-violet-600 text-white" : "border-border"
                    )}>
                      {isSelected && <Check className="w-3.5 h-3.5" />}
                    </span>
                    <span className="block flex-1">
                      <span className="flex items-center justify-between gap-2">
                        <span className="font-semibold font-mono text-sm">{model.name}</span>
                        {evalCount === 0 ? (
                          <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 border border-blue-200">
                            New &bull; Never evaluated
                          </span>
                        ) : (
                          <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-violet-50 text-violet-700 border border-violet-200">
                            {evalCount} eval{evalCount === 1 ? "" : "s"}
                          </span>
                        )}
                      </span>
                      <span className="flex items-center gap-2 mt-2">
                        {model.family && <Badge variant="secondary" className="text-[10px] py-0">{model.family}</Badge>}
                        {model.params && <Badge variant="outline" className="text-[10px] py-0">{model.params}</Badge>}
                        {model.quantization && <Badge variant="outline" className="text-[10px] py-0">{model.quantization}</Badge>}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          <div className="mt-4 pt-4 border-t border-border space-y-3">
          {selectedTask?.usesJudge ? (
            <div>
              <p className="text-xs font-medium text-muted-foreground uppercase tracking-wide">
                Judge Model
              </p>
              <div className="mt-2 rounded-lg border border-border bg-muted/50 px-3 py-3 text-sm">
                {activeJudgeModel ? (
                  <div className="flex items-center justify-between gap-3">
                    <span className="font-medium">{activeJudgeModel}</span>
                    <Badge variant="secondary" className="text-xs">Used only for judging</Badge>
                  </div>
                ) : judgeEnabled ? (
                  <span className="text-muted-foreground">No judge model configured in Settings. Judge metrics will be skipped.</span>
                ) : (
                  <span className="text-muted-foreground">LLM-as-Judge is off in Settings. Judge metrics will be skipped.</span>
                )}
              </div>
            </div>
          ) : null}

          {selectableCloudModels.length > 0 && (
            <div className="mt-4 pt-4 border-t border-border">
              <p className="text-xs font-medium text-muted-foreground uppercase tracking-wide mb-3">
                Frontier / Cloud Evaluatees
              </p>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="outline" className="w-full justify-between">
                    <span>
                      {selectedCloudModels.length > 0
                        ? `${selectedCloudModels.length} frontier model${selectedCloudModels.length === 1 ? "" : "s"} selected`
                        : "Select frontier models"}
                    </span>
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="w-[320px]">
                  <DropdownMenuLabel>Cloud evaluatees</DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  {selectableCloudModels.map((cloudModel) => (
                    <DropdownMenuCheckboxItem
                      key={cloudModel.id}
                      checked={selectedCloudModels.includes(cloudModel.id)}
                      onCheckedChange={(checked) =>
                        setSelectedCloudModels((prev) =>
                          checked
                            ? [...prev, cloudModel.id]
                            : prev.filter((model) => model !== cloudModel.id)
                        )
                      }
                    >
                      <div className="flex w-full items-center justify-between gap-3">
                        <span>{cloudModel.label}</span>
                        <Badge variant="secondary" className="text-[10px]">{cloudModel.provider}</Badge>
                      </div>
                    </DropdownMenuCheckboxItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>
              {selectedCloudModels.length > 0 ? (
                <div className="mt-3 flex flex-wrap gap-2">
                  {selectedCloudModels.map((modelId) => {
                    const match = selectableCloudModels.find((model) => model.id === modelId);
                    return (
                      <Badge key={modelId} variant="outline">
                        {match?.label ?? modelId}
                      </Badge>
                    );
                  })}
                </div>
              ) : null}
            </div>
          )}

          {selectedCloudModels.length === 0 && selectableCloudModels.length === 0 ? (
            <div className="mt-4 rounded-lg border border-dashed border-border bg-muted/40 px-3 py-3 text-xs text-muted-foreground">
              No frontier models are enabled for this task yet. Configure them in Settings → Frontier Evaluation Allowlist.
            </div>
          ) : null}

          {activeJudgeModel && selectedCloudModels.includes(activeJudgeModel) && (
            <p className="text-xs text-amber-700">
              The active judge model should stay separate from evaluated cloud models to avoid circular scoring.
            </p>
          )}
          </div>

          <div className="flex justify-between">
            <Button variant="outline" onClick={() => setStep(1)}>&lt;- Back</Button>
            <Button onClick={() => setStep(3)} disabled={selectedModels.length === 0 && selectedCloudModels.length === 0} className="gap-2">
              Continue: Review <ChevronRight className="w-4 h-4" />
            </Button>
          </div>
        </div>
      )}

      {step === 3 && selectedTask && (
        <div className="space-y-5">
          <div>
            <h2 className="text-lg font-bold">Review & Run</h2>
            <p className="text-sm text-muted-foreground">Confirm your choices before starting the evaluation. Once the run is created, EvalBench opens the live Run Details view automatically.</p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="rounded-xl border border-border bg-card p-4 shadow-soft">
              <div className="text-xs font-semibold text-muted-foreground uppercase mb-3">Target Models</div>
              <ul className="space-y-2">
                {(models as any[]).filter((m) => selectedModels.includes(m.id)).map((m) => (
                  <li key={m.id} className="flex items-center gap-2 font-mono text-sm">
                    <Cpu className="w-4 h-4 text-violet-600" /> {m.name}
                  </li>
                ))}
              </ul>
            </div>
            <div className="rounded-xl border border-border bg-card p-4 shadow-soft">
              <div className="text-xs font-semibold text-muted-foreground uppercase mb-3">Task & Metrics</div>
              <div className="flex items-center gap-2 font-bold mb-3">
                <selectedTask.icon className="w-5 h-5 text-violet-600" /> {selectedTask.label}
              </div>
              <div className="flex flex-wrap gap-2">
                {selectedTask.metrics.map((m) => (
                  <Badge key={m} variant="secondary" className="font-mono text-xs">{m}</Badge>
                ))}
              </div>
              {selectedTask.datasetHint && (
                <p className="text-xs text-muted-foreground mt-3 flex items-center gap-1">
                  <BookOpen className="w-3 h-3" /> {selectedDataset?.name ?? selectedTask.datasetHint}
                </p>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="rounded-xl border border-violet-200 bg-violet-50 p-4">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-violet-700">Dataset Size</div>
              <div className="mt-2 text-2xl font-bold text-violet-950">{datasetItemCount ?? "—"}</div>
              <div className="text-xs text-violet-900/70 mt-1">
                {datasetItemCount ? "examples will be scored per model" : "Select a dataset to estimate workload"}
              </div>
            </div>
            <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-emerald-700">Workload</div>
              <div className="mt-2 text-2xl font-bold text-emerald-950">{estimatedPairs ?? "—"}</div>
              <div className="text-xs text-emerald-900/70 mt-1">
                {estimatedPairs ? "model × item pairs across the run. Each pair can write several metric rows." : "Pick models and a dataset to size the run"}
              </div>
            </div>
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-4">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-amber-700">Estimated Runtime</div>
              <div className="mt-2 text-2xl font-bold text-amber-950">{formatDurationEstimate(estimatedDurationSeconds)}</div>
              <div className="text-xs text-amber-900/70 mt-1">
                {etaLabel ?? "Estimate appears once task context is complete"}
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-violet-200 bg-gradient-to-r from-violet-50 to-emerald-50 p-4 flex items-start gap-3">
            <Activity className="w-5 h-5 text-violet-600 mt-0.5" />
            <div className="text-sm text-violet-900/70 space-y-1">
              <p>
              This run will evaluate <span className="font-semibold">{totalSelectedModels}</span> model{totalSelectedModels !== 1 ? "s" : ""} on{" "}
              <span className="font-semibold">{selectedTask.label}</span>. Scores will be computed automatically and saved to your history.
              </p>
              <p>
                After kickoff, you will land on the newest Run Details page so you can watch progress, inspect failures, or cancel without going back through history first.
              </p>
              {estimatedDurationSeconds ? (
                <p className="flex items-center gap-2 text-violet-900/80">
                  <Clock3 className="w-4 h-4 text-violet-600" />
                  Plan for roughly <span className="font-semibold">{formatDurationEstimate(estimatedDurationSeconds)}</span> total runtime, {etaLabel}.
                </p>
              ) : null}
            </div>
          </div>

          <div className="flex justify-between">
            <Button variant="outline" onClick={() => setStep(2)}>&lt;- Back</Button>
            <Button onClick={handleRun} disabled={createRun.isPending} className="gap-2">
              {createRun.isPending ? "Starting..." : "Start Evaluation & Open Live Run"}
            </Button>
          </div>
        </div>
      )}

    </div>
  );
}
