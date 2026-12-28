import { expect, test } from "@playwright/test";
import type { RunSheet, Verdict } from "@/lib/api";
import { reasonWords, speedWords, sureWords, verdictWords } from "@/lib/verdict-words";
import { SEVEN, sheetOf, verdictOf } from "./fixtures";

/** The heading as it reads on the page. */
function heading(v: Verdict, sheet: RunSheet, maxGb: number | null = null): string {
  const w = verdictWords(v, sheet, maxGb);
  expect(`${w.title} ${w.accent} ${w.reason}`).not.toMatch(/null|undefined|NaN|Infinity|:latest/);
  if (w.model) expect(w.title).toContain(w.model);
  return `${w.title} | ${w.accent}`;
}
const reason = (v: Verdict, sheet: RunSheet, maxGb: number | null = null) => verdictWords(v, sheet, maxGb).reason;

const two = (a: string, b: string) => sheetOf([["llama3.2:3b", 2.02, 97.5, a], ["mistral-nemo:latest", 7.07, 44, b]]);
const A = 1, B = 2;

test("matches", () => {
  const sheet = two("1111110111", "1111101111");
  const v = verdictOf(sheet, { wording: "matches", pick: A, runnerUp: B, split: [1, 1], pValue: 1 });
  expect(heading(v, sheet)).toBe("Pick llama3.2:3b. It matches | a model over three times its size.");
  expect(reason(v, sheet)).toBe("It ties mistral-nemo at 9 of 10, too close to call on accuracy. It wins because it needs 2.0 GB instead of 7.1 GB and writes about twice as fast.");
});

test("matches, at every ratio of sizes, and when a size or a speed is missing", () => {
  const matching = (a: number | null, b: number | null, speedA: number | null = 40, speedB: number | null = 40) => {
    const sheet = sheetOf([["a", a, speedA, "11"], ["b", b, speedB, "11"]]);
    const v = verdictOf(sheet, { wording: "matches", pick: A, runnerUp: B, split: [0, 0], pValue: 1 });
    return `${heading(v, sheet)} | ${reason(v, sheet)}`;
  };
  expect(matching(2, 3)).toContain("a bigger model.");
  expect(matching(2, 4)).toContain("a model two times its size.");
  expect(matching(1, 24)).toContain("a model 24 times its size.");
  expect(matching(2, 2, 90, 40)).toContain("another model. | It ties b at 2 of 2, too close to call on accuracy. They are the same size, and it is faster.");
  expect(matching(2, 2)).toContain("Size and speed do not separate them either, so either will do.");
  expect(matching(4.661, 4.683, 45, 95)).toContain("They are almost the same size, so either will do. b is faster.");
  expect(matching(2, null)).toContain("another model.");
  expect(matching(2, null)).toContain("It wins because EvalBench knows its size, 2.0 GB, and not the other's.");
  expect(matching(null, null, null, null)).toContain("so either will do.");
  expect(matching(2, 7, null, 40)).toContain("It wins because it needs 2.0 GB instead of 7.0 GB.");
  expect(matching(2, 7, 20, 40)).toContain("instead of 7.0 GB, though it writes more slowly.");
});

test("just", () => {
  const sheet = two("1111111110", "1111111100");
  const v = verdictOf(sheet, { wording: "just", pick: A, runnerUp: B, split: [1, 0], pValue: 1 });
  expect(heading(v, sheet)).toBe("Pick llama3.2:3b, | but only just.");
  expect(reason(v, sheet)).toBe("It got 9 of 10 and mistral-nemo got 8. With 10 questions, that gap could be luck.");
});

test("a runner-up with unclear answers says so", () => {
  const sheet = two("1111111110", "11100000uu");
  const v = verdictOf(sheet, { wording: "just", pick: A, runnerUp: B, split: [5, 0], pValue: 0.0625 });
  expect(reason(v, sheet)).toContain("mistral-nemo got 3, with 2 still unclear.");
});

test("clear", () => {
  const sheet = two("1111111110", "1000000000");
  const v = verdictOf(sheet, { wording: "clear", pick: A, runnerUp: B, split: [8, 0], pValue: 0.0078 });
  expect(heading(v, sheet)).toBe("Pick llama3.2:3b. | Nothing else came close.");
  expect(reason(v, sheet)).toBe("It got 9 of 10. The next best, mistral-nemo, got 1.");
  expect(reason(v, sheet, 8)).toBe("It got 9 of 10. The next best up to 8 GB, mistral-nemo, got 1.");
});

test("only", () => {
  const sheet = two("1111111110", "1000000000");
  const v = verdictOf(sheet, { wording: "only", pick: A });
  expect(heading(v, sheet, 4)).toBe("Pick llama3.2:3b. | It clears your bar.");
  expect(reason(v, sheet, 4)).toBe("It got 9 of 10. It is the only local model up to 4 GB in this run, so there is nothing to compare it with.");
  const unfinished = two("1111111110", "10000-----");
  expect(reason(verdictOf(unfinished, { wording: "only", pick: A }), unfinished))
    .toBe("It got 9 of 10. It is the only local model that finished, so there is nothing to compare it with.");
  // Another one is small enough too, but it did not finish. A bigger one did.
  const three = sheetOf([["a", 2, 90, "1111111110"], ["b", 3, 80, "10000-----"], ["c", 7, 40, "1111111100"]]);
  expect(reason(verdictOf(three, { wording: "only", pick: A }), three, 4))
    .toBe("It got 9 of 10. It is the only local model up to 4 GB that finished, so there is nothing to compare it with.");
});

test("too small, and one that would do", () => {
  const sheet = sheetOf([["tiny", 0.7, 200, "1000000000"], ["big", 7.07, 44, "1111111110"]]);
  const v = verdictOf(sheet, { kind: "none", wording: "too_small", best: A, bigger: B });
  expect(heading(v, sheet, 1)).toBe("Nothing this small is | good enough.");
  expect(reason(v, sheet, 1)).toBe("The best up to 1 GB, tiny, got 1 of 10. Your bar is 7. big clears it, at 7.1 GB.");
});

test("nothing fits the limit", () => {
  const sheet = sheetOf([["big", 7.07, 44, "1111111110"], ["bigger", 9, 44, "1111111110"]]);
  const v = verdictOf(sheet, { kind: "none", wording: "too_small", best: null, bigger: A });
  expect(heading(v, sheet, 1)).toBe("None of your models is | that small.");
  expect(reason(v, sheet, 1)).toBe("The smallest one you ran is big, at 7.1 GB.");
  const unknown = sheetOf([["big", null, 44, "1111111110"]]);
  expect(reason(verdictOf(unknown, { kind: "none", wording: "too_small", best: null, bigger: A }), unknown, 1))
    .toBe("EvalBench does not know the size of the models in this run.");
});

test("below the bar", () => {
  const sheet = two("1111100000", "11110000u0");
  const v = verdictOf(sheet, { kind: "none", wording: "below_bar", best: A });
  expect(heading(v, sheet)).toBe("None of these is | good enough yet.");
  expect(reason(v, sheet)).toBe("The best, llama3.2:3b, got 5 of 10. Your bar is 7.");
});

test("unfinished", () => {
  const sheet = sheetOf([["llama3.2:3b", 2.02, null, "1---"], ["gpt", null, 43, "1111", { cloud: true }]]);
  const v = verdictOf(sheet, { kind: "none", wording: "unfinished" });
  expect(heading(v, sheet)).toBe("No local model | finished.");
  expect(reason(v, sheet)).toBe("A model needs an answer to every question to get a score.");
  const cloud = sheetOf([["gpt", null, 43, "1111", { cloud: true }]]);
  expect(reason(verdictOf(cloud, { kind: "none", wording: "unfinished" }), cloud))
    .toBe("This run had only cloud models. Only a model on your own computer can be picked.");
});

test("waiting: how many, and between whom", () => {
  const wait = (sheet: RunSheet, needsYou: Verdict["needsYou"]) => verdictOf(sheet, { kind: "waiting", wording: "waiting", needsYou });
  const between = two("11111110u0", "11111110u0");
  const v = wait(between, [[A, 109], [B, 109]]);
  expect(heading(v, between)).toBe("Almost there. | 2 answers need you.");
  expect(reason(v, between)).toBe("EvalBench could not tell whether they are right. Your call decides between llama3.2:3b and mistral-nemo. You may not need to settle them all.");

  const noPick = two("11111100u0", "11111100u0");
  expect(reason(wait(noPick, [[A, 109], [B, 109]]), noPick)).toContain("Your call decides whether llama3.2:3b or mistral-nemo reaches your bar.");

  const alone = two("11111100u0", "1000000000");
  const one = wait(alone, [[A, 109]]);
  expect(heading(one, alone)).toBe("Almost there. | 1 answer needs you.");
  expect(reason(one, alone)).toBe("EvalBench could not tell whether it is right. Your call decides whether llama3.2:3b reaches your bar.");

  // Only the runner-up has unclear answers, and the leader is over the bar already.
  const overtake = two("1111110u10", "1111111100");
  expect(reason(wait(overtake, [[A, 108]]), overtake)).toContain("Your call decides between llama3.2:3b and mistral-nemo.");
});

test("scores only", () => {
  const lead = (a: number | null, b: number | null) => ({ key: "chrf", label: "Same letters", help: "", values: { 1: a, 2: b } });
  const v = (sheet: RunSheet) => verdictOf(sheet, { kind: "no_pick_task", wording: "scores_only", barCount: 0 });
  const french = { ...two("--", "--"), task: "translation" as const, lead: lead(0.71, 0.64) };
  expect(heading(v(french), french)).toBe("No pick for translation. | Read and compare.");
  expect(reason(v(french), french)).toContain("llama3.2:3b stays closer to the expected wording, at 71 against 64 of 100. That does not make it better");
  const tie = { ...french, lead: lead(0.704, 0.7) };
  expect(reason(v(tie), tie)).toContain("The two closest are level on the expected wording, at 70 of 100.");
  const lone = { ...french, lead: lead(0.704, null) };
  expect(reason(v(lone), lone)).not.toContain("against");
  const news = { ...french, task: "summarization" as const };
  expect(heading(v(news), news)).toBe("No pick for summaries. | Read and compare.");
  expect(reason(v(news), news)).toContain("That is a hint, not a verdict.");
  const chat = { ...french, task: "chat" as const, lead: null };
  expect(heading(v(chat), chat)).toBe("No pick for chat. | Read and compare.");
  expect(reason(v(chat), chat)).toContain("2 questions are ready to read side by side.");
});

test("old runs", () => {
  const v = (sheet: RunSheet) => verdictOf(sheet, { kind: "no_pick_task", wording: "scores_only", barCount: 0 });
  const old = { ...two("1111110111", "1111101011"), evidence: "rescored" as const };
  expect(heading(v(old), old)).toBe("No pick from this old run. | Its scores are corrected.");
  expect(reason(v(old), old)).toBe("EvalBench checked its saved answers again. llama3.2:3b got 9 of 10 and mistral-nemo got 8. It gives no pick because no bar was set and the models ran under different settings.");
  const kept = { ...old, evidence: "kept" as const };
  expect(heading(v(kept), kept)).toBe("No pick from this old run. | Its scores are unchanged.");
  const bad = { ...old, evidence: "invalid" as const, evidenceReason: "never_shown" };
  expect(heading(v(bad), bad)).toBe("These old scores don't count. | Run it again.");
  expect(reason(v(bad), bad)).toContain("never shown the documents");
  for (const evidenceReason of ["open_questions", "never_asked", "no_answers", "something new", null]) {
    expect(reason(v(bad), { ...bad, evidenceReason }).length).toBeGreaterThan(20);
  }
});

test("many models and few questions: a winner may be lucky", () => {
  const warning = "With this many models and few questions, one can come first by luck.";
  const seven = sheetOf(SEVEN);
  const v = verdictOf(seven, { wording: "matches", pick: 2, runnerUp: 3, split: [1, 1], pValue: 1 });
  expect(reason(v, seven)).toContain(warning);
  const five = sheetOf(SEVEN.slice(0, 6));
  expect(reason(verdictOf(five, { ...v }), five)).not.toContain(warning);
  const twenty = sheetOf(SEVEN.map(([n, gb, tps, r, more]) => [n, gb, tps, r + r, more]));
  expect(reason(verdictOf(twenty, { wording: "matches", pick: 2, runnerUp: 3, split: [2, 2], pValue: 1 }), twenty)).not.toContain(warning);
});

test("one question", () => {
  const sheet = two("1", "0");
  const v = verdictOf(sheet, { wording: "just", pick: A, runnerUp: B, split: [1, 0], pValue: 1 });
  expect(heading(v, sheet)).toBe("Pick llama3.2:3b, | but only just.");
  expect(reason(v, sheet)).toBe("It got 1 of 1 and mistral-nemo got 0. With 1 question, that gap could be luck.");
});

test("how sure is this", () => {
  const sheet = two("1111111110", "1111111100");
  const sure = (more: Partial<Verdict>) => sureWords(verdictOf(sheet, { pick: A, runnerUp: B, ...more }), sheet);
  expect(sure({ wording: "just", split: [2, 1], pValue: 1 })).toBe(
    "llama3.2:3b and mistral-nemo disagree on 3 of 10 questions. llama3.2:3b alone was right on 2; mistral-nemo alone was right on 1. A split like that can still happen by chance, so accuracy cannot separate them yet. Memory and speed can. More questions would help.");
  expect(sure({ wording: "clear", split: [8, 0], pValue: 0.0078 })).toContain("unlikely to be chance");
  expect(sure({ wording: "matches", split: [0, 0], pValue: 1 })).toContain("were right and wrong on the same questions");
  const open = two("1111111100", "11111110u0");
  expect(sureWords(verdictOf(open, { pick: A, runnerUp: B, wording: "just", split: [0, 0], pValue: 1 }), open)).toContain("Leaving out unclear answers, llama3.2:3b and mistral-nemo were right and wrong on the same questions");
  expect(sure({ wording: "only", runnerUp: null, split: null })).toBeNull();
});

test("speed says what it counts", () => {
  const [model] = sheetOf([["all-minilm:latest", 0.05, 812.4, "1", { speedUnit: "texts" }]]).models;
  expect(speedWords(model)).toBe("812 texts a second");
  expect(speedWords({ ...model, speedUnit: "tokens", tps: 3.21 })).toBe("3.2 tokens a second");
  expect(speedWords({ ...model, tps: null })).toBeNull();
  const sheet = sheetOf([["a", 1, 100, "11", { speedUnit: "texts" }], ["b", 3, 40, "11", { speedUnit: "texts" }]], { task: "embedding" });
  expect(reason(verdictOf(sheet, { wording: "matches", pick: A, runnerUp: B, split: [0, 0], pValue: 1 }), sheet)).toContain("and works 2.5 times as fast");
});

test("why an answer is unclear, in plain words", () => {
  expect(reasonWords("The answer names more than one label.")).toBe("It names both labels, so EvalBench cannot be sure which one is the answer.");
  expect(reasonWords("Something nobody has worded yet.")).toBe("Something nobody has worded yet.");
});
