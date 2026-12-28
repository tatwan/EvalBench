import { useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAskBeforeLeaving } from "@/hooks/use-ask-before-leaving";
import { DATASETS } from "@/hooks/use-library";
import { ApiError, createDataset, importDataset, previewImport, type Preview, type Question, type Task } from "@/lib/api";
import { ENOUGH, FILE_CHECKS, givesPick } from "@/lib/tasks";
import { Alert } from "./Alert";
import { Dialog } from "./Dialog";
import { HowChecked } from "./HowChecked";

type Line = { question: string; answer: string; more: string }; // more: a document, tests, or texts to choose from
export type Draft = { name: string; task: Task; lines: Line[] };

const EMPTY: Line = { question: "", answer: "", more: "" };
export const NEW: Draft = { name: "", task: "reasoning", lines: [EMPTY, EMPTY, EMPTY] };

/** What some tasks need besides a question and an answer. */
const MORE: Partial<Record<Task, string>> = { rag: "Document", code: "Tests", embedding: "Texts to choose from, one on each line" };
const isFileTask = (task: Task) => FILE_CHECKS.some((c) => c.task === task);
const rowsFor = (text: string, most: number) => Math.min(most, Math.max(1, text.split("\n").length, Math.ceil(text.length / 46)));

function jsonIn(text: string | null | undefined): Record<string, unknown> {
  try {
    const found = JSON.parse(text ?? "");
    return found && typeof found === "object" ? found : {};
  } catch {
    return {};
  }
}

/** A copy of a set, ready to be changed. */
export function draftOf(set: { title: string; task: Task | null; items: Question[] }): Draft {
  return {
    name: `${set.title}, my copy`, task: set.task ?? "reasoning",
    lines: set.items.map(({ input, expectedOutput, context }) => {
      const kept = jsonIn(context);
      const more = set.task === "code" ? String(kept.tests ?? "") : set.task === "embedding" ? ((kept.candidates as string[]) ?? []).join("\n") : context ?? "";
      return { question: input, answer: expectedOutput, more };
    }),
  };
}

function questionOf({ question, answer, more }: Line, task: Task): Question {
  const texts = more.split("\n").map((t) => t.trim()).filter(Boolean);
  const context = !more.trim() ? null : task === "code" ? JSON.stringify({ tests: more })
    : task === "embedding" ? JSON.stringify({ candidates: texts, answer_index: texts.indexOf(answer.trim()) }) : more;
  return { input: question.trim(), expectedOutput: answer.trim(), context };
}

type Upload = { name: string; format: "csv" | "json"; content: string };
const formatOf = (name: string, content: string): Upload["format"] => (/\.json$/i.test(name) || /^\s*[[{]/.test(content) ? "json" : "csv");

type Props = { start: Draft; onSaved: (id: number) => void; onCancel: () => void };

export function AddQuestions({ start, onSaved, onCancel }: Props) {
  const client = useQueryClient();
  const [name, setName] = useState(start.name), [task, setTask] = useState(start.task), [lines, setLines] = useState(start.lines);
  const [way, setWay] = useState<"write" | "file">("write");
  const [upload, setUpload] = useState<Upload | null>(null), [read, setRead] = useState<{ preview?: Preview; problem?: string }>({});
  const [state, setState] = useState<{ busy: boolean; problem: string; warnings: string[] }>({ busy: false, problem: "", warnings: [] });
  const box = useRef<HTMLFormElement>(null), heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);

  const changed = upload !== null || name !== start.name || JSON.stringify(lines) !== JSON.stringify(start.lines);
  const [saved, setSaved] = useState(false);
  const guard = useAskBeforeLeaving(changed && !saved);

  // A file is read again when the way to check it changes, because that decides what it must hold.
  useEffect(() => {
    if (!upload) return;
    let current = true;
    setRead({});
    previewImport({ ...upload, name: name.trim() || "Untitled", task }).then(
      (preview) => current && setRead({ preview }),
      (error) => current && setRead({ problem: (error instanceof ApiError && error.detail) || "This file could not be read. Try it again." }));
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the name says nothing about the file
  }, [upload, task]);

  const quiet = () => setState((s) => (s.problem || s.warnings.length ? { ...s, problem: "", warnings: [] } : s));
  function change(at: number, part: Partial<Line>) {
    quiet();
    setLines(lines.map((line, i) => (i === at ? { ...line, ...part } : line)));
  }
  function add() {
    setLines([...lines, EMPTY]);
    requestAnimationFrame(() => box.current?.querySelector<HTMLElement>(`[data-line="${lines.length}"]`)?.focus());
  }
  function choose(next: "write" | "file") {
    quiet();
    setWay(next);
    if (next === "write" && isFileTask(task) && !isFileTask(start.task)) setTask("reasoning");
  }
  function take(content: string, from: string) {
    quiet();
    setUpload({ name: from, format: formatOf(from, content), content });
    if (!name.trim() && from) setName(from.replace(/\.\w+$/, ""));
  }
  function stop(problem: string, focusOn?: string) {
    setState({ busy: false, problem, warnings: [] });
    if (focusOn) box.current?.querySelector<HTMLElement>(focusOn)?.focus();
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (state.busy) return;
    if (!name.trim()) return stop("Give these questions a name.", "#set-name");
    const used = lines.map((line, at) => ({ line, at })).filter(({ line }) => line.question.trim() || line.answer.trim() || line.more.trim());
    if (way === "write") {
      if (!used.length) return stop("Write at least one question.", '[data-line="0"]');
      for (const { line, at } of used) {
        if (!line.question.trim()) return stop(`Question ${at + 1} is empty.`, `[data-line="${at}"]`);
        if (!line.answer.trim()) return stop(`Question ${at + 1} has no expected answer.`, `[data-answer="${at}"]`);
        if (MORE[task] && !line.more.trim()) return stop(`Question ${at + 1} has no ${task === "rag" ? "document" : task === "code" ? "tests" : "texts to choose from"}.`, `[data-more="${at}"]`);
      }
    } else if (!upload) return stop("Choose a file first.");

    setState({ ...state, busy: true, problem: "" });
    try {
      const items = used.map(({ line }) => questionOf(line, task));
      if (way === "write" && !state.warnings.length) {
        // The same look at the answers as for a file. It warns once, and then it is your call.
        const rows = items.map((i) => ({ question: i.input, answer: i.expectedOutput, context: i.context }));
        const { warnings } = await previewImport({ name: name.trim(), task, format: "json", content: JSON.stringify(rows) });
        if (warnings.length) return setState({ busy: false, problem: "", warnings });
      }
      const made = await (way === "write" ? createDataset({ name: name.trim(), task, items }) : importDataset({ ...upload!, name: name.trim(), task }));
      setSaved(true);
      await client.invalidateQueries({ queryKey: DATASETS });
      onSaved(made.id);
    } catch (error) {
      stop((error instanceof ApiError && error.detail) || "These questions were not saved. They are still here; try again.");
    }
  }

  const count = read.preview?.count;
  return (
    <form className="card" id="add" ref={box} onSubmit={save} noValidate aria-labelledby="add-title">
      <div className="head">
        <h2 id="add-title" ref={heading} tabIndex={-1}>{start.name ? "Copy and edit" : "Add your own questions"}</h2>
        <button type="button" className="link" onClick={() => guard.ask(onCancel)}>Cancel</button>
      </div>
      <div className="addgrid">
        <div>
          <label className="l" htmlFor="set-name">Name</label>
          <input className="field" id="set-name" placeholder="Support emails" value={name} onChange={(e) => { quiet(); setName(e.target.value); }} />
          <div style={{ marginTop: 20 }}>
            <HowChecked value={task} onChange={(t) => { quiet(); setTask(t); }} withFiles={way === "file" || isFileTask(start.task)} />
          </div>
        </div>
        <div>
          <fieldset>
            <legend className="sr">How to add them</legend>
            <div className="seg2">
              <label><input type="radio" name="way" checked={way === "write"} onChange={() => choose("write")} />Write them</label>
              <label><input type="radio" name="way" checked={way === "file"} onChange={() => choose("file")} />Import a file</label>
            </div>
          </fieldset>
          {way === "write" ? (
            <>
              <div style={{ marginTop: 12 }}>
                {lines.map((line, i) => (
                  <div key={i} className="pairrow">
                    <textarea className="field" data-line={i} aria-label={`Question ${i + 1}`} placeholder={`Question ${i + 1}`} rows={rowsFor(line.question, 8)} value={line.question} onChange={(e) => change(i, { question: e.target.value })} />
                    <textarea className="field" data-answer={i} aria-label={`Expected answer ${i + 1}`} placeholder="Expected answer" rows={rowsFor(line.answer, 4)} value={line.answer} onChange={(e) => change(i, { answer: e.target.value })} />
                    {MORE[task] && (
                      <textarea className={`field wide${task === "code" ? " mono" : ""}`} data-more={i} aria-label={`${MORE[task]}, question ${i + 1}`} placeholder={MORE[task]} rows={Math.max(2, rowsFor(line.more, 6))} value={line.more} onChange={(e) => change(i, { more: e.target.value })} />
                    )}
                  </div>
                ))}
                <button type="button" className="link" style={{ marginTop: 8 }} onClick={add}>Add another</button>
              </div>
              {givesPick(task) && <p className="fine" style={{ marginTop: 10 }}>Write at least 10 if you can. With fewer than {ENOUGH}, no lead can be called clear.</p>}
            </>
          ) : (
            <FromFile task={task} upload={upload} read={read} onTake={take} />
          )}
          {state.warnings.length > 0 && <Warnings list={state.warnings} />}
          <p className="warn" role="alert" style={{ marginTop: 12 }}>{state.problem}</p>
          <div className="acts">
            <button className="btn b-brand" aria-disabled={state.busy} disabled={way === "file" && !count}>
              {state.busy ? "Saving" : way === "file" && count ? `Save ${count} question${count === 1 ? "" : "s"}` : state.warnings.length ? "Save anyway" : "Save"}
            </button>
          </div>
        </div>
      </div>
      {guard.leaving && (
        <Dialog title="Leave without saving?" onClose={guard.stay} close="Keep writing"
          action={<button type="button" className="btn b-brand" onClick={guard.leave}>Leave without saving</button>}>
          <p className="mut">What you added here is not saved yet.</p>
        </Dialog>
      )}
    </form>
  );
}

const Warnings = ({ list }: { list: string[] }) => (
  <div className="why" role="status" style={{ marginTop: 14 }}><b>Have a look.</b> {list.join(" ")} You can still save them.</div>
);

/** What a file must hold, where a question and an answer are not enough. */
const FORMATS: Partial<Record<Task, { words: string; example: string }>> = {
  rag: { words: "It also needs a column named document, with the text that holds the answer.", example: "question,answer,document" },
  code: {
    words: "It also needs a column named tests, with Python lines that fail when the code is wrong.",
    example: '[{"question": "Write add(a, b).", "answer": "a + b",\n  "tests": "assert add(1, 2) == 3"}]',
  },
  embedding: {
    words: "This needs a JSON file. Each question lists the texts to choose from as candidates, and the answer is the right one of them.",
    example: '[{"question": "Capital of Japan?", "answer": "Tokyo is in Japan.",\n  "candidates": ["Tokyo is in Japan.", "Paris is in France."]}]',
  },
};

function FromFile({ task, upload, read, onTake }: {
  task: Task; upload: Upload | null; read: { preview?: Preview; problem?: string }; onTake: (content: string, name: string) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false), [pasting, setPasting] = useState(false), [failed, setFailed] = useState(false);
  const format = FORMATS[task], { preview, problem } = read;

  async function open(file: File | undefined) {
    if (!file) return;
    setFailed(false);
    try {
      onTake(await file.text(), file.name);
    } catch {
      setFailed(true);
    }
  }
  function drop(event: DragEvent) {
    event.preventDefault();
    setOver(false);
    open(event.dataTransfer.files[0]);
  }
  return (
    <>
      <div className={`drop${over ? " over" : ""}`} style={{ marginTop: 16 }} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}>
        <b>Drop a CSV or JSON file here</b>
        <button type="button" className="btn b-line" onClick={() => input.current?.click()}>Choose a file</button>
        <input ref={input} type="file" accept=".csv,.json,text/csv,application/json" hidden aria-label="File with questions" onChange={(e) => { open(e.target.files?.[0]); e.target.value = ""; }} />
        <p className="fine">
          It needs a column for the question and one for the expected answer.{format && ` ${format.words}`} You can also <button type="button" className="link inline" aria-expanded={pasting} onClick={() => setPasting(!pasting)}>paste it</button>.
        </p>
        {format && <pre className="mono example" tabIndex={0} role="region" aria-label="Example">{format.example}</pre>}
        {pasting && <textarea className="field mono" rows={6} aria-label="Paste your questions" placeholder={"question,answer\nWhat is 40 plus 2?,42"} defaultValue={upload?.name ? "" : upload?.content} onChange={(e) => e.target.value.trim() && onTake(e.target.value, "")} />}
      </div>
      {failed && <p className="warn" role="alert" style={{ marginTop: 12 }}>This file could not be opened.</p>}
      {problem && <div style={{ marginTop: 14 }}><Alert>{upload?.name && <><b>{upload.name}</b> was not read. </>}{problem}</Alert></div>}
      {preview && (
        <>
          <p style={{ margin: "16px 0 8px" }} role="status">
            {upload?.name && <><b>{upload.name}</b> </>}<span className="mut">{preview.count} question{preview.count === 1 ? "" : "s"} read.{preview.count > 3 && " The first three:"}</span>
          </p>
          <ol className="qs">
            {preview.items.slice(0, 3).map((q, i) => <li key={i}><span className="n">{i + 1}</span><span className="q">{q.input.replace(/^Q: /, "")}</span><span className="a">{q.expectedOutput}</span></li>)}
          </ol>
          {preview.warnings.length > 0 && <Warnings list={preview.warnings} />}
          {preview.count < ENOUGH && givesPick(task) && <p className="fine" style={{ marginTop: 10 }}>With fewer than {ENOUGH} questions, no lead can be called clear.</p>}
        </>
      )}
    </>
  );
}
