import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "wouter";
import { AddQuestions, NEW, draftOf, type Draft } from "@/components/pick/AddQuestions";
import { Alert } from "@/components/pick/Alert";
import { Dialog } from "@/components/pick/Dialog";
import { Icon } from "@/components/pick/Icon";
import { SayTask } from "@/components/pick/SayTask";
import { DATASETS, useAllDatasets, useOneDataset } from "@/hooks/use-library";
import { ApiError, deleteDataset, type Dataset, type DatasetDetail, type Task } from "@/lib/api";
import { ENOUGH, givesPick, taskName, taskOrder } from "@/lib/tasks";

const questions = (n: number) => `${n} question${n === 1 ? "" : "s"}`;
const usedIn = (n: number) => `${n} run${n === 1 ? "" : "s"}`;

export default function Datasets() {
  const id = Number(useParams<{ id?: string }>().id) || null;
  const { data: sets, isError, refetch } = useAllDatasets();
  const [open, setOpen] = useState<number | null>(id), [wanted, setWanted] = useState(id);
  const [draft, setDraft] = useState<Draft | null>(null), [said, setSaid] = useState("");
  const add = useRef<HTMLButtonElement>(null);
  useEffect(() => { setOpen(id); setWanted(id); }, [id]);

  function copy(set: DatasetDetail) {
    setSaid("");
    setDraft(draftOf(set));
    window.scrollTo(0, 0);
  }
  function done(made: number | null) {
    setDraft(null);
    if (made) {
      setOpen(made);
      setWanted(made);
      setSaid("Your questions are saved.");
    } else requestAnimationFrame(() => add.current?.focus());
  }

  const inOrder = [...(sets ?? [])].sort((a, b) =>
    (a.task ? taskOrder(a.task) : -1) - (b.task ? taskOrder(b.task) : -1) || Number(!a.runCount) - Number(!b.runCount) || b.itemCount - a.itemCount || a.title.localeCompare(b.title));
  const mine = inOrder.filter((d) => !d.builtIn).sort((a, b) => b.id - a.id), included = inOrder.filter((d) => d.builtIn);
  const part = (name: string, about: string | null, list: Dataset[]) => list.length > 0 && (
    <section className="section" aria-label={name}>
      <h2>{name}</h2>
      {about && <p>{about}</p>}
      <ul className="card list">
        {list.map((set) => (
          <Row key={set.id} set={set} isOpen={open === set.id} isWanted={wanted === set.id && !draft} onOpen={() => setOpen(open === set.id ? null : set.id)}
            onCopy={copy} canCopy={!draft} onDeleted={() => { setOpen(null); setSaid(`${set.title} is deleted.`); add.current?.focus(); }} />
        ))}
      </ul>
    </section>
  );

  return (
    <div className="page">
      <div className="top">
        <div><h1 className="t1" tabIndex={-1}>Datasets</h1><p className="lede">The questions your models are tested on. Your own tell you the most.</p></div>
        {!draft && <button type="button" ref={add} className="btn b-brand" onClick={() => { setSaid(""); setDraft(NEW); }}><Icon name="plus" />Add your own</button>}
      </div>
      <div className="sr" role="status">{said}</div>
      {draft && <AddQuestions start={draft} onSaved={done} onCancel={() => done(null)} />}
      {!sets ? (isError
        ? <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read your questions. They are still saved.</Alert>
        : <p className="mut" aria-busy="true">Reading your questions</p>) : (
        <>
          {id !== null && !sets.some((d) => d.id === id) && <p className="card">There are no such questions. They may have been deleted.</p>}
          {mine.length > 0 ? part("Yours", null, mine) : !draft && (
            <section className="card" aria-label="Yours">
              <h2>Yours</h2>
              <p className="mut" style={{ marginTop: 4, maxWidth: "62ch" }}>None yet. Ten questions from your real work show how models do on that work.</p>
            </section>
          )}
          {part("These can name a pick", "Every answer is right or wrong.", included.filter((d) => givesPick(d.task!)))}
          {part("These give scores only", "There are many good answers, so you compare them yourself.", included.filter((d) => !givesPick(d.task!)))}
        </>
      )}
    </div>
  );
}

type RowProps = { set: Dataset; isOpen: boolean; isWanted: boolean; canCopy: boolean; onOpen: () => void; onCopy: (set: DatasetDetail) => void; onDeleted: () => void };

function Row({ set, isOpen, isWanted, onOpen, ...rest }: RowProps) {
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!isWanted) return;
    button.current?.focus({ preventScroll: true });
    button.current?.scrollIntoView({ block: "center" });
  }, [isWanted]);
  const few = set.itemCount < ENOUGH && set.task && givesPick(set.task);
  return (
    <li>
      <h3 className="row-h">
        <button type="button" ref={button} className="rowb dt" aria-expanded={isOpen} aria-controls={isOpen ? `set-${set.id}` : undefined} onClick={onOpen}>
          <span>
            <span className="nm1">{set.title}</span>
            <span className="facts">
              {!set.task && <span className="notechip">Say how it is checked</span>}
              {few && <span>Too few for a clear lead</span>}
              {set.runCount > 0 && <span>Used in {usedIn(set.runCount)}</span>}
            </span>
          </span>
          <span className="facts tk">{set.task && taskName(set.task)}</span>
          <span className="num">{questions(set.itemCount)}</span>
          <Icon name="down" />
        </button>
      </h3>
      {isOpen && <Details set={set} {...rest} />}
    </li>
  );
}

function power(set: Dataset): string {
  if (!set.task) return "Nothing yet. EvalBench does not know how to check these answers.";
  if (!givesPick(set.task)) return "There is no right or wrong here. You get answers to read and compare, but no pick.";
  return set.itemCount < ENOUGH
    ? `With ${questions(set.itemCount)}, no lead can be called clear. One model would have to be right on at least ${ENOUGH} that the other gets wrong.`
    : `A lead is clear when one model is right on at least ${ENOUGH} questions that the other gets wrong, and never the reverse.`;
}

/** Tests and candidates are kept as JSON. Here they are shown as a person would write them. */
function materialOf(task: Task | null, context: string | null | undefined): string | null {
  if (!context) return null;
  if (task !== "code" && task !== "embedding") return context;
  try {
    const { tests, candidates } = JSON.parse(context);
    return task === "code" ? tests ?? null : `Among: ${candidates.join(" / ")}`;
  } catch {
    return context;
  }
}

function Details({ set, canCopy, onCopy, onDeleted }: Omit<RowProps, "isOpen" | "isWanted" | "onOpen">) {
  const client = useQueryClient(), { data, isError, refetch } = useOneDataset(set.id);
  const [asking, setAsking] = useState(false), [problem, setProblem] = useState("");
  const long = !!data?.items.some((i) => i.expectedOutput.length > 60 || i.context);

  async function remove() {
    setAsking(false);
    try {
      await deleteDataset(set.id);
      onDeleted();
      client.invalidateQueries({ queryKey: DATASETS });
    } catch (error) {
      setProblem((error instanceof ApiError && error.detail) || "It was not deleted. Try it again.");
    }
  }
  return (
    <div className="open" id={`set-${set.id}`}>
      <div>
        {!set.task && <SayTask set={set} onSaved={() => undefined} />}
        <h4>{questions(set.itemCount)}</h4>
        {data ? (
          <ol className={`qs${long ? " long" : ""}`} tabIndex={0} role="region" aria-label="Questions">
            {data.items.map((item, i) => {
              const material = materialOf(set.task, item.context);
              return (
                <li key={item.id}>
                  <span className="n">{i + 1}</span>
                  <span className="q">{item.input.replace(/^Q: /, "")}{material && <><br /><span className="mut">{material}</span></>}</span>
                  <span className="a">{long ? "Expected: " : <span className="sr">Expected: </span>}{item.expectedOutput}</span>
                </li>
              );
            })}
          </ol>
        ) : isError ? <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read these questions.</Alert>
          : <p className="mut">Reading the questions</p>}
      </div>
      <div>
        <h4>What it can tell you</h4>
        <p className="mut" style={{ fontSize: 14 }}>{power(set)}</p>
        <dl className="spec" style={{ marginTop: 10 }}>
          {set.task && <div><dt>Task</dt><dd>{taskName(set.task)}</dd></div>}
          {set.benchmark && <div><dt>Taken from</dt><dd>{set.benchmark}</dd></div>}
          <div><dt>Used in</dt><dd>{set.runCount ? <Link className="link" style={{ padding: 0 }} href={`/runs?dataset=${set.id}`}>{usedIn(set.runCount)}</Link> : "No runs yet"}</dd></div>
        </dl>
        <div className="acts">
          <Link className="btn b-brand" href={`/new?dataset=${set.id}`}>Start a run</Link>
          <button type="button" className="btn b-line" disabled={!data || !canCopy} onClick={() => onCopy(data!)}>Copy and edit</button>
          {!set.builtIn && !set.runCount && <button type="button" className="btn b-line" onClick={() => setAsking(true)}>Delete</button>}
        </div>
        <p className="fine" style={{ marginTop: 12 }}>
          {set.builtIn ? "Included with EvalBench, so it cannot be changed or deleted. A copy is yours to edit."
            : set.runCount ? `It was used in ${usedIn(set.runCount)}, so it cannot be changed or deleted. Those runs would lose their questions. A copy is yours to edit.`
            : "To change these questions, make a copy and delete this set."}
        </p>
        <p className="warn" role="alert" style={{ marginTop: 8 }}>{problem}</p>
      </div>
      {asking && (
        <Dialog title={`Delete ${set.title}?`} onClose={() => setAsking(false)} close="Keep it"
          action={<button type="button" className="btn b-brand" onClick={remove}>Delete {questions(set.itemCount)}</button>}>
          <p className="mut">The questions are gone for good. This cannot be undone.</p>
        </Dialog>
      )}
    </div>
  );
}
