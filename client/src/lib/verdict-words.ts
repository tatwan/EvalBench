/**
 * The sentence that says which model to pick, and how sure that is. The server decides; this only words it.
 * The short forms in backend/services/export.py say the same. If one changes, change both.
 */
import type { RunSheet, SheetModel, Task, Verdict } from "@/lib/api";

export type Words = { title: string; model?: string; accent: string; reason: string };

const NUMBERS = ["", "", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
const NO_PICK_TASKS: Partial<Record<Task, string>> = { translation: "translation", summarization: "summaries", chat: "chat" };

export const shortName = (name: string) => name.replace(/:latest$/, "");
export const sizeWords = (gb: number) => (gb < 0.1 ? `${Math.round(gb * 1000)} MB` : `${gb.toFixed(1)} GB`);
const list = (names: string[], last = "and") =>
  names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} ${last} ${names[names.length - 1]}`;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const speed = (tps: number) => (tps < 10 ? tps.toFixed(1) : String(Math.round(tps)));

export function speedWords(model: Pick<SheetModel, "tps" | "speedUnit">): string | null {
  return model.tps ? `${speed(model.tps)} ${model.speedUnit} a second` : null;
}

/** For the table, where there is little room. */
export function shortSpeed(model: Pick<SheetModel, "tps" | "speedUnit">): string | null {
  return model.tps ? `${speed(model.tps)} ${model.speedUnit === "texts" ? "texts/s" : "tok/s"}` : null;
}

function timesBigger(ratio: number): string {
  if (ratio < 2) return "a bigger model.";
  const whole = Math.floor(ratio);
  return `a model ${ratio % 1 > 0.15 ? "over " : ""}${NUMBERS[whole] ?? whole} times its size.`;
}

/** Compared with the runner-up: ", though it writes more slowly", or nothing when they are alike or a speed is missing. */
function fasterWords(a: SheetModel, b: SheetModel): string {
  if (!a.tps || !b.tps) return "";
  const times = a.tps / b.tps, does = a.speedUnit === "texts" ? "works" : "writes";
  if (times >= 1.8) return ` and ${does} ${times < 2.4 ? "about twice" : `${times.toFixed(1)} times`} as fast`;
  return times < 0.7 ? `, though it ${does} more slowly` : "";
}

/** The rule after a tie: smaller, then faster. */
function tieBreak(a: SheetModel, b: SheetModel): { accent: string; why: string } {
  if (a.sizeGb && b.sizeGb && sizeWords(a.sizeGb) !== sizeWords(b.sizeGb)) {
    return {
      accent: timesBigger(b.sizeGb / a.sizeGb),
      why: `It wins because it needs ${sizeWords(a.sizeGb)} instead of ${sizeWords(b.sizeGb)}${fasterWords(a, b)}.`,
    };
  }
  const accent = "another model.";
  if (a.sizeGb && !b.sizeGb) return { accent, why: `It wins because EvalBench knows its size, ${sizeWords(a.sizeGb)}, and not the other's.` };
  if ((a.tps ?? 0) > (b.tps ?? 0)) {
    return { accent, why: a.sizeGb ? "They are the same size, and it is faster." : "Their sizes are not known, and it is faster." };
  }
  if (a.sizeGb && b.sizeGb && (a.tps ?? 0) < (b.tps ?? 0)) return { accent, why: `They are almost the same size, so either will do. ${shortName(b.name)} is faster.` };
  return { accent, why: "Size and speed do not separate them either, so either will do." };
}

const INVALID: Record<string, string> = {
  never_shown: "The models were never shown the documents they were asked about, so their scores are hidden. Their answers are below. A new run gives each model the document.",
  open_questions: "These open questions were scored by matching words, which is not a fair test, so the scores are hidden.",
  never_asked: "The models got each text but were never asked to summarise it, so their scores are hidden. A new run asks them.",
  no_answers: "This run kept no answers, so there is nothing to score.",
};

function noPick(sheet: RunSheet, v: Verdict): Words {
  const name = (id: number) => shortName(sheet.models.find((m) => m.id === id)!.name);
  if (sheet.evidence === "invalid") {
    return {
      title: "These old scores don't count.", accent: "Run it again.",
      reason: INVALID[sheet.evidenceReason ?? ""] ?? "The answers were not a fair test, so their scores are hidden.",
    };
  }

  const task = NO_PICK_TASKS[sheet.task];
  if (task) {
    const words = { title: `No pick for ${task}.`, accent: "Read and compare." };
    if (sheet.task === "chat" || !sheet.lead) {
      return { ...words, reason: `Open answers have no right or wrong here, and no score that says which is better. ${plural(sheet.items.length, "question")} ${sheet.items.length === 1 ? "is" : "are"} ready to read side by side.` };
    }
    const start = sheet.task === "translation"
      ? "A sentence can be translated well in many ways, so nothing here is marked right or wrong."
      : "There is no single right summary, so nothing here is marked right or wrong.";
    const [first, second] = Object.entries(sheet.lead.values).flatMap(([id, value]) => (value === null ? [] : [{ id: +id, value: Math.round(value * 100) }]))
      .sort((a, b) => b.value - a.value);
    if (!second) return { ...words, reason: start };
    if (first.value === second.value) return { ...words, reason: `${start} The two closest are level on the expected wording, at ${first.value} of 100.` };
    const but = sheet.task === "translation"
      ? "That does not make it better: a model that gives the right sentence and then explains it scores lower."
      : "That is a hint, not a verdict.";
    return { ...words, reason: `${start} ${name(first.id)} stays closer to the expected wording, at ${first.value} against ${second.value} of 100. ${but}` };
  }

  const scored = Object.entries(v.scores).flatMap(([id, right]) => (right === null ? [] : [{ id: +id, right }])).sort((a, b) => b.right - a.right);
  const got = scored.slice(0, 3).map(({ id, right }, i) => `${name(id)} got ${right}${i ? "" : ` of ${v.total}`}`);
  const corrected = sheet.evidence === "rescored";
  return {
    title: "No pick from this old run.", accent: `Its scores are ${corrected ? "corrected" : "unchanged"}.`,
    reason: [
      corrected ? "EvalBench checked its saved answers again." : "Its answers were scored correctly at the time.",
      got.length ? `${list(got)}.` : "", "It gives no pick because no bar was set and the models ran under different settings.",
    ].filter(Boolean).join(" "),
  };
}

export function verdictWords(v: Verdict, sheet: RunSheet, maxGb: number | null): Words {
  if (v.kind === "no_pick_task") return noPick(sheet, v);

  const model = (id: number) => sheet.models.find((m) => m.id === id)!;
  const name = (id: number) => shortName(model(id).name);
  const got = (id: number) => `${v.scores[id]}${v.unclear[id] ? `, with ${v.unclear[id]} still unclear` : ""}`;
  const limit = maxGb === null ? "" : ` up to ${maxGb} GB`;
  const local = sheet.models.filter((m) => !m.cloud);
  const finished = local.filter((m) => v.scores[m.id] != null);
  const fits = finished.filter((m) => maxGb === null || (m.sizeGb !== null && m.sizeGb <= maxGb));

  if (v.wording === "unfinished") {
    return {
      title: "No local model", accent: "finished.",
      reason: local.length ? "A model needs an answer to every question to get a score." : "This run had only cloud models. Only a model on your own computer can be picked.",
    };
  }

  if (v.kind === "waiting") {
    const n = v.needsYou.length, clears = (id: number) => (v.scores[id] ?? 0) >= v.barCount;
    const who = Array.from(new Set(v.needsYou.map(([id]) => id)));
    // A model that is over the bar already can be overtaken, even if none of its own answers is unclear.
    const leader = [...fits].sort((a, b) => v.scores[b.id]! - v.scores[a.id]! || (a.sizeGb ?? Infinity) - (b.sizeGb ?? Infinity))[0];
    if (leader && clears(leader.id) && !who.includes(leader.id)) who.push(leader.id);
    const names = who.map(name);
    const decides = who.length > 1 && who.some(clears) ? `between ${list(names)}` : `whether ${list(names, "or")} reaches your bar`;
    return {
      title: "Almost there.", accent: `${plural(n, "answer")} ${n === 1 ? "needs" : "need"} you.`,
      reason: `EvalBench could not tell whether ${n === 1 ? "it is" : "they are"} right. Your call decides ${decides}.${n > 1 ? " You may not need to settle them all." : ""}`,
    };
  }

  if (v.kind === "none") {
    if (v.best === null) {
      const smallest = finished.filter((m) => m.sizeGb !== null).sort((a, b) => a.sizeGb! - b.sizeGb!)[0];
      return {
        title: "None of your models is", accent: "that small.",
        reason: smallest ? `The smallest one you ran is ${name(smallest.id)}, at ${sizeWords(smallest.sizeGb!)}.` : "EvalBench does not know the size of the models in this run.",
      };
    }
    const bigger = v.bigger === null ? null : model(v.bigger);
    const other = bigger ? ` ${name(bigger.id)} clears it${bigger.sizeGb ? `, at ${sizeWords(bigger.sizeGb)}` : ""}.` : "";
    const small = v.wording === "too_small" && maxGb !== null;
    return {
      title: small ? "Nothing this small is" : "None of these is", accent: small ? "good enough." : "good enough yet.",
      reason: `The best${limit}, ${name(v.best)}, got ${v.scores[v.best]} of ${v.total}${v.unclear[v.best] ? `, with ${v.unclear[v.best]} still unclear` : ""}. Your bar is ${v.barCount}.${other}`,
    };
  }

  const pick = model(v.pick!), mine = name(pick.id), right = v.scores[pick.id];
  const unclear = v.unclear[pick.id] ? `, with ${v.unclear[pick.id]} still unclear` : "";
  if (v.wording === "only" || v.runnerUp === null) {
    const small = local.filter((m) => maxGb === null || (m.sizeGb !== null && m.sizeGb <= maxGb));
    const alone = `${limit} ${small.length > 1 ? "that finished" : "in this run"}`.trim();
    return {
      title: `Pick ${mine}.`, model: mine, accent: "It clears your bar.",
      reason: `It got ${right} of ${v.total}${unclear}. It is the only local model ${alone}, so there is nothing to compare it with.`,
    };
  }

  const other = model(v.runnerUp), theirs = name(other.id);
  const lucky = local.length > 5 && v.total < 20 ? " With this many models and few questions, one can come first by luck." : "";
  if (v.wording === "matches") {
    const { accent, why } = tieBreak(pick, other);
    return {
      title: `Pick ${mine}. It matches`, model: mine, accent,
      reason: `It ties ${theirs} at ${right} of ${v.total}, too close to call on accuracy. ${why}${lucky}`,
    };
  }
  if (v.wording === "just") {
    return {
      title: `Pick ${mine},`, model: mine, accent: "but only just.",
      reason: `It got ${right} of ${v.total}${unclear ? `${unclear},` : ""} and ${theirs} got ${got(other.id)}. With ${plural(v.total, "question")}, that gap could be luck.${lucky}`,
    };
  }
  return {
    title: `Pick ${mine}.`, model: mine, accent: "Nothing else came close.",
    reason: `It got ${right} of ${v.total}${unclear}. The next best${limit}, ${theirs}, got ${got(other.id)}.${lucky}`,
  };
}

/** "How sure is this?", or null where nothing was compared. */
export function sureWords(v: Verdict, sheet: RunSheet): string | null {
  if (v.pick === null || v.runnerUp === null || !v.split) return null;
  const name = (id: number) => shortName(sheet.models.find((m) => m.id === id)!.name);
  const a = name(v.pick), b = name(v.runnerUp), [x, y] = v.split;
  const but = v.unclear[v.pick] || v.unclear[v.runnerUp] ? "Leaving out unclear answers, " : "";
  if (x + y === 0) return `${but}${a} and ${b} were right and wrong on the same questions, so accuracy cannot separate them. Memory and speed can. Harder questions would help.`;
  const split = `${a} and ${b} disagree on ${x + y} of ${plural(v.total, "question")}. ${a} alone was right on ${x}; ${b} alone was right on ${y}.`;
  return v.wording === "clear"
    ? `${split} A split that one-sided is unlikely to be chance, so the lead looks real on questions like these. It says nothing about other kinds of task.`
    : `${split} A split like that can still happen by chance, so accuracy cannot separate them yet. Memory and speed can. More questions would help.`;
}

const PLAIN_REASONS: Record<string, string> = {
  'The label is mentioned next to words such as "not" or "unlikely".': "It uses the label beside a word like “no” or “not”, so EvalBench cannot tell which way it means it.",
  "The answer names more than one label.": "It names both labels, so EvalBench cannot be sure which one is the answer.",
  "The expected number is near the end, but it is not the final number.": "The expected number is there, but another number comes after it.",
  "The expected amount seems to be there, but it is not written as one number.": "The expected amount seems to be there, but it is written in more than one way.",
};

/** Why an answer was scored as it was. A reason with no plainer wording is shown as it is. */
export const reasonWords = (reason: string) => PLAIN_REASONS[reason] ?? reason;
