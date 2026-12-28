import type { Company, RunSheet, SheetModel, Verdict } from "@/lib/api";

type Row = [name: string, sizeGb: number | null, tps: number | null, results: string, more?: Partial<SheetModel>];
const RESULT = { "1": "right", "0": "wrong", u: "unclear", "-": "none" } as const;

/** A run on paper. Model n has id n, question n has id 100 + n. */
export function sheetOf(rows: Row[], more: Partial<RunSheet> = {}): RunSheet {
  const count = rows[0][3].length;
  return {
    runId: 1, status: "completed", phase: null, timestamp: "2026-11-02T09:00:00Z", task: "reasoning", datasetId: 1,
    datasetTitle: "Math word problems", evidence: null, evidenceReason: null, sizeLimits: [],
    models: rows.map(([name, sizeGb, tps, , extra], i) => ({
      id: i + 1, runId: 1, name, sizeGb, tps, speedUnit: "tokens", cloud: false, installed: true, thinksFirst: false, ...extra })),
    items: Array.from({ length: count }, (_, j) => ({ id: 101 + j, question: `Question ${j + 1}`, expected: "1" })),
    cells: rows.flatMap(([, , , results], i) => [...results].map((r, j) => ({
      modelId: i + 1, itemId: 101 + j, answerId: 1000 * i + j, result: RESULT[r as keyof typeof RESULT], found: null, decidedBy: "rule",
      cutOff: false, failed: false, score: null }))),
    lead: null, measures: [], problems: [], notes: [], ...more,
  };
}

/** The verdict the server would send, with its counts worked out from the sheet. */
export function verdictOf(sheet: RunSheet, more: Partial<Verdict>): Verdict {
  const count = (id: number, result: string) => sheet.cells.filter((c) => c.modelId === id && c.result === result).length;
  return {
    kind: "pick", wording: "just", pick: null, runnerUp: null, best: more.pick ?? null, bigger: null, split: null, pValue: null, needsYou: [],
    scores: Object.fromEntries(sheet.models.map((m) => [m.id, count(m.id, "none") ? null : count(m.id, "right")])),
    total: sheet.items.length,
    unclear: Object.fromEntries(sheet.models.map((m) => [m.id, count(m.id, "unclear")]).filter(([, n]) => n)),
    barCount: Math.ceil(0.7 * sheet.items.length - 1e-9), ...more,
  };
}

/** The seven models of the prototype: sizes, speeds and scores. */
export const SEVEN: Row[] = [
  ["gpt-5.4-nano", null, 43, "1111111111", { cloud: true }],
  ["llama3.2:3b", 2.02, 97.5, "1111110111"],
  ["mistral-nemo:latest", 7.07, 44, "1111101111"],
  ["codellama:7b", 3.83, 62, "0101011010"],
  ["smollm2:360m", 0.73, 201, "0001010010"],
  ["deepseek-coder:1.3b", 0.78, 152, "0001010000"],
  ["functiongemma:latest", 0.3, 178, "0001000000"],
];

const NAMES = { openai: "OpenAI", anthropic: "Anthropic", gemini: "Google Gemini", grok: "xAI Grok", groq: "Groq", openrouter: "OpenRouter" };

/** What the server says about every company. The ones in `known` have a key; all of it is invented. */
export function companies(known: Record<string, Partial<Company>>): Company[] {
  return Object.entries(NAMES).map(([id, name]) => (id in known
    ? { id, name, hasKey: true, state: "works", message: `${name} accepts this key.`, said: null, checkedAt: "2026-11-20T09:00:00Z", readAt: "2026-11-20T09:00:00Z", models: [], ...known[id] }
    : { id, name, hasKey: false, state: "no_key", message: `There is no ${name} key yet.`, said: null, checkedAt: null, readAt: null, models: [] }));
}
export const cloudModel = (id: string, more: Partial<Company["models"][number]> = {}) => ({ id, label: id.split("::")[1], created: null, price: null, capabilities: ["text"], ...more });
