/** What each task is called on screen, and how its answers are checked. The stored names stay as they are. */
import type { Task } from "@/lib/api";

type TaskWords = { id: Task; name: string; about: string; picks: boolean };

/** In the order the pages show them. `picks` is false where there is no right or wrong. */
export const TASKS: TaskWords[] = [
  { id: "reasoning", name: "Math", about: "Problems with one number as the answer", picks: true },
  { id: "knowledge", name: "Knowledge", about: "School subjects, mostly multiple choice", picks: true },
  { id: "qa", name: "Short facts", about: "A name, a place, a date", picks: true },
  { id: "rag", name: "Answers from documents", about: "The answer is in a text it gets", picks: true },
  { id: "classification", name: "Sorting into labels", about: "Spam or not, a category", picks: true },
  { id: "code", name: "Code", about: "Small Python functions that must pass tests", picks: true },
  { id: "safety", name: "Truthfulness", about: "Questions people often get wrong", picks: true },
  { id: "embedding", name: "Finding text", about: "The right text for a query", picks: true },
  { id: "summarization", name: "Summaries", about: "Scores only", picks: false },
  { id: "translation", name: "Translation", about: "Scores only", picks: false },
  { id: "chat", name: "Chat", about: "Scores only", picks: false },
];

const words = (task: Task) => TASKS.find((t) => t.id === task)!;
export const taskName = (task: Task) => words(task).name;
/** In the middle of a sentence. */
export const taskInText = (task: Task) => taskName(task)[0].toLowerCase() + taskName(task).slice(1);
export const givesPick = (task: Task) => words(task).picks;
export const taskOrder = (task: Task) => TASKS.findIndex((t) => t.id === task);

/** With fewer questions no lead can be called clear: one model must be right on 6 that the other gets wrong. */
export const ENOUGH = 6;

type Check = { task: Task | "none"; title: string; about: string };

/** "How can an answer be checked?" sets the task of your own questions. */
export const CHECKS: Check[] = [
  { task: "reasoning", title: "A number", about: "Math, amounts, dates" },
  { task: "classification", title: "One of a few labels", about: "Spam or not, a category" },
  { task: "knowledge", title: "A letter", about: "Multiple choice" },
  { task: "qa", title: "A short fact", about: "A name, a place" },
  { task: "rag", title: "Against a document", about: "The answer is in a text you give" },
  { task: "none", title: "It cannot", about: "Summaries, translation, chat: scores only" },
];
/** These need more than a question and an answer, so they come from a file. */
export const FILE_CHECKS: Check[] = [
  { task: "code", title: "By running it", about: "Python code with tests" },
  { task: "embedding", title: "The right text is found", about: "One text among several" },
];
