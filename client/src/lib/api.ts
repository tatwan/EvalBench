/** What the server sends about runs, and how to ask for it. The shapes follow backend/schemas.py. */

export type Task =
  | "summarization" | "qa" | "chat" | "translation" | "code" | "reasoning" | "knowledge" | "rag" | "embedding" | "classification" | "safety";
export type CellResult = "right" | "wrong" | "unclear" | "unchecked" | "none"; // none: no answer, or not yet

export type Verdict = {
  kind: "pick" | "none" | "waiting" | "no_pick_task";
  wording: "matches" | "just" | "clear" | "only" | "too_small" | "below_bar" | "unfinished" | "waiting" | "scores_only";
  pick: number | null;
  runnerUp: number | null;
  best: number | null;
  bigger: number | null;
  split: [number, number] | null; // questions only the pick, or only the runner-up, got right
  pValue: number | null;
  needsYou: [modelId: number, itemId: number][];
  scores: Record<number, number | null>;
  total: number;
  unclear: Record<number, number>;
  barCount: number; // 0 where there is no bar
};

export type SheetModel = {
  id: number;
  runId: number; // where its answers are: in a comparison, two models can come from two runs
  name: string;
  sizeGb: number | null;
  tps: number | null;
  speedUnit: "tokens" | "texts";
  cloud: boolean;
  installed: boolean | null; // null: Ollama is off, so nobody can tell
  thinksFirst: boolean;
};
export type SheetItem = { id: number; question: string; expected: string };
export type SheetCell = {
  modelId: number;
  itemId: number;
  answerId: number | null;
  result: CellResult;
  found: string | null;
  decidedBy: string | null;
  cutOff: boolean;
  failed: boolean; // asked, and gave no answer
  score: number | null;
};
export type Measure = { key: string; label: string; help: string; values: Record<number, number | null> };

export type RunSheet = {
  runId: number;
  status: string;
  phase: string | null;
  timestamp: string | null;
  task: Task;
  datasetId: number | null;
  datasetTitle: string;
  evidence: "rescored" | "kept" | "invalid" | null;
  evidenceReason: string | null;
  sizeLimits: number[];
  models: SheetModel[];
  items: SheetItem[];
  cells: SheetCell[];
  lead: Measure | null;
  measures: Measure[];
  problems: string[];
  notes: string[];
};

export type ItemAnswer = {
  modelId: number;
  answerId: number | null;
  text: string;
  cutShort: boolean;
  status: "answered" | "failed" | "cut_off" | "missing";
  outputTokens: number | null;
  result: CellResult;
  found: string | null;
  reason: string;
  decidedBy: string | null;
  score: number | null;
};
export type ItemAnswers = {
  item: { id: number; question: string; expected: string; context: string | null };
  answers: ItemAnswer[];
};

export type Decision = { answerId: number; result: CellResult; decidedBy: string | null; found: string | null; reason: string };

export type RunSummary = {
  id: number;
  timestamp: string | null;
  status: string;
  phase: string | null;
  task: Task;
  datasetId: number | null;
  datasetTitle: string;
  models: { id: number; name: string; tps: number | null; speedUnit: "tokens" | "texts" }[];
  evidence: RunSheet["evidence"];
  evidenceReason: string | null;
  verdict: Verdict;
  durationS: number | null;
  pairs: number;
};

export type Model = {
  id: number;
  name: string;
  family: string | null;
  params: string | null;
  quantization: string | null;
  sizeGb: number | null;
  isInstalled: boolean | null; // null: Ollama is off, so nobody can tell
  abilities: string[];
  kind: "answers" | "embeddings";
  votes: { won: number; total: number };
};

export type Dataset = {
  id: number;
  name: string;
  title: string;
  benchmark: string | null;
  task: Task | null; // null: a set of your own from before version 2
  builtIn: boolean;
  itemCount: number;
  runCount: number;
};
export type Question = { input: string; expectedOutput: string; context?: string | null };
export type DatasetDetail = Dataset & { items: (Question & { id: number })[] };

/** What New run has to say before a run starts. */
export type NewRunFacts = {
  codeProblem: string | null;
  judge: { model: string; provider: string | null; problem: string | null } | null;
  judgedTasks: Task[];
  summariesDownload: boolean;
};
export type NewRun = {
  modelIds: number[]; cloudModels: string[]; taskType: Task; datasetId: number; bar: number; useJudge: boolean;
};

export class ApiError extends Error {
  /** `detail` is a sentence from the server that a person can read, where it sent one. */
  constructor(readonly status: number, readonly detail: string | null) {
    super(detail ?? `The server answered with error ${status}.`);
  }
}

async function ask<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(response.status, typeof body?.detail === "string" ? body.detail : null);
  }
  return response.json();
}

const send = (method: "POST" | "PUT" | "PATCH", body?: unknown): RequestInit =>
  body === undefined ? { method } : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };

const run = (id: number) => `/api/eval-runs/${id}`;

export const getSheet = (id: number) => ask<RunSheet>(`${run(id)}/sheet`);
export const getVerdict = (id: number, maxGb: number | null) => ask<Verdict>(`${run(id)}/verdict${maxGb === null ? "" : `?max_gb=${maxGb}`}`);
export const getItem = (id: number, itemId: number) => ask<ItemAnswers>(`${run(id)}/items/${itemId}`);
export const retryRun = (id: number) => ask<unknown>(`${run(id)}/retry`, { method: "POST" });
export const stopRun = (id: number) => ask<unknown>(`${run(id)}/cancel`, { method: "POST" });
export const exportAddress = (id: number, format: "csv" | "md" | "json") => `${run(id)}/export?format=${format}`;

/** Your own right or wrong, or null to go back to what the rule said. */
export const decide = (answerId: number, result: "right" | "wrong" | null) =>
  ask<Decision>(`/api/answers/${answerId}/decision`, result ? send("PUT", { result }) : { method: "DELETE" });

export const getSummaries = () => ask<RunSummary[]>("/api/eval-runs/summaries");
export const getFacts = () => ask<NewRunFacts>("/api/eval-runs/facts");
export const startRun = (wanted: NewRun) => ask<{ id: number }>("/api/eval-runs", send("POST", wanted));

export const getModels = () => ask<Model[]>("/api/models");
export const lookAgain = () => ask<Model[]>("/api/models/discover", send("POST"));
export const getOllamaStatus = () => ask<{ running: boolean }>("/api/ollama/status");
export const startOllama = () => ask<{ running: boolean; message: string }>("/api/ollama/start", send("POST"));

export const getDatasets = () => ask<Dataset[]>("/api/datasets");
export const getDataset = (id: number) => ask<DatasetDetail>(`/api/datasets/${id}`);
export const setTask = (id: number, task: Task) => ask<DatasetDetail>(`/api/datasets/${id}`, send("PATCH", { task }));

export const createDataset = (set: { name: string; task: Task; items: Question[] }) => ask<DatasetDetail>("/api/datasets", send("POST", set));
export const deleteDataset = (id: number) => ask<unknown>(`/api/datasets/${id}`, { method: "DELETE" });

export type ImportFile = { name: string; task: Task; format: "csv" | "json"; content: string };
export type Preview = { count: number; items: Question[]; warnings: string[] };
export const previewImport = (file: ImportFile) => ask<Preview>("/api/datasets/import-preview", send("POST", file));
export const importDataset = (file: ImportFile) => ask<DatasetDetail>("/api/datasets/import", send("POST", file));

/** One model of one run. */
export type Side = { runId: number; modelId: number };
const side = (s: Side) => `${s.runId}:${s.modelId}`;
export const getComparison = (a: Side, b: Side, maxGb: number | null) =>
  ask<{ sheet: RunSheet; verdict: Verdict }>(`/api/comparison?a=${side(a)}&b=${side(b)}${maxGb === null ? "" : `&max_gb=${maxGb}`}`);

/** A key is never sent back, only that there is one. */
export type Setting = { key: string; value: string | null; isSet: boolean };
export type CloudOffer = { id: string; label: string; capabilities?: string[] };
export const getSettings = () => ask<Setting[]>("/api/settings");
export const saveSetting = (key: string, value: string) => ask<Setting>(`/api/settings/${key}`, send("PUT", { value }));
export const getOffers = () => ask<Record<string, CloudOffer[]>>("/api/settings/eval-models");
export const getJudges = () => ask<Record<string, CloudOffer[]>>("/api/settings/judge-models");
export const testSetting = (wanted: { target: string; [value: string]: string }) =>
  ask<{ ok: boolean; message: string; details: string | null }>("/api/settings/test-connection", send("POST", wanted));
export const deleteResults = () => ask<unknown>("/api/settings/wipe-data", send("POST"));

export type Pair = {
  prompt: string; modelA: Model; modelB: Model; outputA: string; outputB: string;
  problemA: string | null; problemB: string | null; // why there is no answer
};
export type Winner = "model_a" | "model_b" | "tie";
export const getArenaModels = () => ask<Model[]>("/api/arena/models");
export function getPair(question: string, models: [number, number] | null, signal: AbortSignal) {
  const query = new URLSearchParams();
  if (question.trim()) query.set("prompt", question.trim());
  models?.forEach((id, i) => query.set(i ? "model_b_id" : "model_a_id", String(id)));
  return ask<Pair>(`/api/arena/matchup?${query}`, { signal });
}
export const vote = (pair: Pair, winner: Winner) =>
  ask<unknown>("/api/arena/vote", send("POST", { modelAId: pair.modelA.id, modelBId: pair.modelB.id, prompt: pair.prompt, winner }));
export type Ranked = { model: Model; rating: { rating: number; gamesPlayed: number } };
export const getRanking = () => ask<Ranked[]>("/api/arena/leaderboard");

export type ScoreGuide = { key: string; label: string; help: string; tasks: Task[] };
export const getGuide = () => ask<ScoreGuide[]>("/api/guide");
