import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { Command } from "@/components/pick/Command";
import { Icon } from "@/components/pick/Icon";
import { NoModels, OllamaOff } from "@/components/pick/Ollama";
import { MODELS, useAllModels, useOllamaOff, useSummaries } from "@/hooks/use-library";
import { lookAgain, type Model, type RunSummary } from "@/lib/api";
import { dayWords, isOld, isOver, newestPerTask, speedOf } from "@/lib/past-runs";
import { givesPick, taskInText, taskName, taskOrder } from "@/lib/tasks";
import { shortName, shortSpeed, sizeWords, speedWords } from "@/lib/verdict-words";

const TESTS_SHOWN = 6, PAST_SHOWN = 5, OFF_SHOWN = 8;
const and = (words: string[]) => (words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`);

/** What one run says about one model. Tasks are never added up. */
type Test = {
  run: RunSummary; state: "invalid" | "going" | "scores" | "none" | "right";
  pick: boolean; // it is the pick you have for this task now
  score: string; result: string; why: string;
};

const NOT_RELIABLE: Record<string, string> = {
  never_shown: "The models never saw the documents.", open_questions: "Open questions were scored by matching words.",
  never_asked: "The models were never asked to summarise.", no_answers: "No answers were kept.",
};

function testOf(run: RunSummary, model: Model, newest: Map<string, RunSummary>): Test {
  const v = run.verdict, right = v.scores[model.id], other = (id: number | null) => shortName(run.models.find((m) => m.id === id)?.name ?? "Another model");
  const test = (state: Test["state"], result: string, why: string, pick = false): Test => ({ run, state, pick, score: `${right} of ${v.total}`, result, why });
  if (run.evidence === "invalid") return test("invalid", "Not reliable", NOT_RELIABLE[run.evidenceReason ?? ""] ?? "It was not a fair test.");
  if (!isOver(run)) return test("going", "Running now", "It has no result yet.");
  if (!givesPick(run.task)) return test("scores", "Scores only", "This task has no right or wrong.");
  if (right == null) return test("none", "No score", "It did not answer every question.");

  const unclear = v.unclear[model.id] ? `, ${v.unclear[model.id]} unclear` : "", result = `${right} of ${v.total} right${unclear}`;
  if (isOld(run)) return test("right", result, "Old run, so it gives no pick.");
  if (model.family === "cloud") return test("right", result, "A yardstick, so it is never your pick.");
  if (v.pick === model.id) {
    const next = v.runnerUp === null ? "It was the only local model with a score." : `Next best: ${other(v.runnerUp)}.`;
    return newest.get(run.task) === run ? test("right", result, `Your pick. ${next}`, true) : test("right", result, `The pick of this run. A newer run counts now.`);
  }
  if (v.kind === "waiting") return test("right", result, "No verdict yet. Unclear answers need you.");
  if (right < v.barCount) return test("right", result, `Under your bar of ${v.barCount}.`);
  return test("right", result, v.pick === null ? "This run gave no pick." : right === v.scores[v.pick] ? `Level with ${other(v.pick)}, which won the tie.` : `${other(v.pick)} did better.`);
}

const rank = (t: Test) => (t.state === "invalid" ? 9 : (isOld(t.run) ? 4 : 0) + (t.pick ? 0 : t.state === "right" ? 1 : 2));

export default function Models() {
  const client = useQueryClient(), id = Number(useParams<{ id?: string }>().id) || null;
  const models = useAllModels(), runs = useSummaries().data ?? [];
  const [open, setOpen] = useState<number | null>(id), [find, setFind] = useState(""), [all, setAll] = useState(false);
  const isOff = useOllamaOff();
  const [state, setState] = useState<{ busy?: boolean; said?: string }>({});
  useEffect(() => setOpen(id), [id]);

  async function look() {
    setState({ busy: true });
    try {
      const found = await client.fetchQuery({ queryKey: MODELS, queryFn: lookAgain, staleTime: 0 }), here = found.filter((m) => m.isInstalled).length;
      setState({ said: found.some((m) => m.isInstalled === null) ? "Ollama is not running." : `${here} model${here === 1 ? "" : "s"} on this computer.` });
    } catch {
      setState({ said: "EvalBench could not look again. Nothing changed." });
    }
  }

  const title = <div><h1 className="t1" tabIndex={-1}>Models</h1><p className="lede">Open a model to see what it is good at and what it needs.</p></div>;
  if (!models.data) {
    return (
      <div className="page">
        {title}
        {models.isError ? <Alert action={<button type="button" className="btn b-line" onClick={() => models.refetch()}>Try again</button>}>EvalBench could not read your models.</Alert>
          : <p className="mut" aria-busy="true">Reading your models</p>}
      </div>
    );
  }

  const newest = newestPerTask(runs);
  const known = models.data.map((model) => ({
    model, speed: speedOf(runs, model.id),
    tests: runs.filter((r) => r.models.some((m) => m.id === model.id)).map((r) => testOf(r, model, newest)),
  }));
  // The models you picked come first, then those that were tested most, then the small ones.
  const worth = ({ tests }: Known) => new Set(tests.filter((t) => t.pick).map((t) => t.run.task)).size * 100 + new Set(tests.filter((t) => t.state === "right").map((t) => t.run.task)).size;
  const found = known.sort((a, b) => worth(b) - worth(a) || (a.model.sizeGb ?? 0) - (b.model.sizeGb ?? 0) || a.model.name.localeCompare(b.model.name))
    .filter(({ model }) => shortName(model.name).toLowerCase().includes(find.trim().toLowerCase()));

  const isEmpty = isOff === false && !models.data.some((m) => m.isInstalled);
  const cloud = found.filter((k) => k.model.family === "cloud"), here = found.filter((k) => k.model.isInstalled);
  const past = found.filter((k) => k.model.family !== "cloud" && !k.model.isInstalled); // with Ollama off, every local model
  const part = (name: string, about: string | null, list: Known[], most = Infinity) => {
    // What the address asks for is never hidden behind "Show all".
    const few = all || find || list.findIndex((k) => k.model.id === id) >= most ? list : list.slice(0, most);
    return list.length > 0 && (
      <section className="section" aria-label={name}>
        <h2>{name}</h2>
        {about && <p>{about}</p>}
        <ul className="card list">{few.map((k) => <Row key={k.model.id} {...k} isOpen={open === k.model.id} isWanted={id === k.model.id} onOpen={() => setOpen(open === k.model.id ? null : k.model.id)} />)}</ul>
        {few.length < list.length && <div><button type="button" className="btn b-line" onClick={() => setAll(true)}>Show all {list.length}</button></div>}
      </section>
    );
  };

  return (
    <div className="page">
      <div className="top">
        {title}
        {models.data.length > 0 && (
          <div className="tools">
            <input className="field" style={{ width: 220, flex: 1 }} type="search" placeholder="Find a model" aria-label="Find a model" value={find} onChange={(e) => setFind(e.target.value)} />
            {!isEmpty && <button type="button" className="btn b-line" aria-disabled={state.busy} onClick={look}>{state.busy ? "Looking" : "Look again"}</button>}
          </div>
        )}
      </div>
      <div className="sr" role="status">{state.said}</div>
      {isOff && <OllamaOff more="Past results are still here." />}
      {isEmpty && <section className="card"><NoModels onLook={look} /></section>}
      {id !== null && !models.data.some((m) => m.id === id) && <p className="card">There is no such model. It may have been removed.</p>}
      {find.trim() && !found.length && <p className="card">No model matches “{find.trim()}”.</p>}
      {part("On this computer", null, here)}
      {isOff ? part("Every model you have used", null, past, OFF_SHOWN) : part("From past runs", "No longer on this computer. Their results stay.", past, PAST_SHOWN)}
      {part("Cloud, for comparison", null, cloud)}
    </div>
  );
}

type Known = { model: Model; tests: Test[]; speed: ReturnType<typeof speedOf> };

/** In a line: what it is your pick for, and how it did elsewhere. */
function Facts({ model, tests }: Known) {
  const latest = tests.filter((t, i) => t.state !== "invalid" && t.state !== "going" && tests.findIndex((x) => x.run.task === t.run.task && x.state !== "invalid" && x.state !== "going") === i);
  const picks = latest.filter((t) => t.pick).sort((a, b) => taskOrder(a.run.task) - taskOrder(b.run.task)), rest = latest.filter((t) => t.state === "right" && !t.pick);
  const only = latest.filter((t) => t.state === "scores");
  if (picks.length || rest.length) {
    return (
      <>
        {picks.length > 0 && <span className="pickchip">Your pick for {and(picks.map((t) => taskInText(t.run.task)))}</span>}
        {rest.slice(0, 3).map((t) => <span key={t.run.id}>{taskName(t.run.task)} <b>{t.score}</b></span>)}
      </>
    );
  }
  if (only.length) return <span>Scores only: {and(only.map((t) => taskInText(t.run.task)))}</span>;
  if (tests.some((t) => t.state === "going")) return <span>Being tested now</span>;
  if (tests.length) return <span>{latest.length ? "No score yet" : "Old scores were not reliable"}</span>;
  return <span>{model.votes.total ? "Blind votes only" : "Not tested yet"}</span>;
}

function Row({ isOpen, isWanted, onOpen, ...known }: Known & { isOpen: boolean; isWanted: boolean; onOpen: () => void }) {
  const { model, speed } = known, place = useRef<HTMLLIElement>(null);
  useEffect(() => { if (isWanted) place.current?.scrollIntoView({ block: "nearest" }); }, [isWanted]);
  return (
    <li ref={place}>
      <h3 className="row-h">
        <button type="button" className="rowb md" aria-expanded={isOpen} aria-controls={isOpen ? `model-${model.id}` : undefined} onClick={onOpen}>
          <span className="nm1 mono">{shortName(model.name)}</span>
          <span className="facts"><Facts {...known} /></span>
          <span className="num">{model.sizeGb ? sizeWords(model.sizeGb) : model.family === "cloud" ? "Cloud" : ""}</span>
          <span className="num sp">{speed && shortSpeed(speed)}</span>
          <Icon name="down" />
        </button>
      </h3>
      {isOpen && <Details {...known} />}
    </li>
  );
}

function Details({ model, tests, speed }: Known) {
  const [all, setAll] = useState(false);
  const name = shortName(model.name), isCloud = model.family === "cloud", sorted = [...tests].sort((a, b) => rank(a) - rank(b)), shown = all ? sorted : sorted.slice(0, TESTS_SHOWN);
  const can = [
    model.kind === "embeddings" ? "Finds text by meaning. It does not write answers." : isCloud ? "Runs on someone else’s computer." : "Writes answers.",
    model.abilities.includes("thinking") && "Can think first; this is off in tests where the model allows it.", model.abilities.includes("tools") && "Can use tools.",
  ].filter(Boolean).join(" ");
  const facts: [string, string | null | undefined, boolean?][] = [
    ["File size", model.sizeGb ? sizeWords(model.sizeGb) : null], ["Speed", speed && speedWords(speed)],
    ["Parameters", isCloud ? null : model.params], ["Compression", isCloud ? null : model.quantization, true]];
  return (
    <div className="open" id={`model-${model.id}`}>
      <div>
        <h4>What it was tested on</h4>
        {shown.length ? <ul className="tests">{shown.map((t) => <TestLine key={t.run.id} test={t} />)}</ul>
          : <p className="mut">Nothing yet.{model.isInstalled && " Give it some questions to see what it is good at."}</p>}
        {shown.length < sorted.length && <button type="button" className="link" onClick={() => setAll(true)}>Show {sorted.length - shown.length} more</button>}
        {model.votes.total > 0 && <p className="fine" style={{ marginTop: 10 }}>Blind votes in the Arena: chosen {model.votes.won} of {model.votes.total} times.</p>}
      </div>
      <div>
        <h4>What it is</h4>
        <p className="mut" style={{ fontSize: 14 }}>{can}</p>
        <dl className="spec" style={{ marginTop: 8 }}>
          {facts.map(([what, value, mono]) => value && <div key={what}><dt>{what}</dt><dd className={mono ? "mono" : undefined}>{value}</dd></div>)}
        </dl>
        {!isCloud && model.sizeGb && <p className="fine" style={{ marginTop: 6 }}>Running it needs somewhat more memory than the file size.</p>}
        {model.isInstalled && <div className="acts"><Link className="btn b-brand" href={`/new?models=${model.id}`}>Test this model</Link></div>}
        {isCloud ? <p className="fine" style={{ marginTop: 12 }}>A cloud model is a yardstick. It is never your pick.</p> : (
          <>
            {model.isInstalled === false && <p style={{ marginTop: 14, fontSize: 14 }}>To test it again, download it first:</p>}
            {/* A model that finds text cannot be talked to in a terminal. */}
            {!(model.isInstalled && model.kind === "embeddings") && <Command text={`ollama ${model.isInstalled ? "run" : "pull"} ${name}`} />}
          </>
        )}
      </div>
    </div>
  );
}

function TestLine({ test: { run, pick, result, why } }: { test: Test }) {
  const day = dayWords(run);
  return (
    <li>
      <b>{taskName(run.task)}</b>
      <span>{pick ? <span className="pickchip">{result}</span> : result}<small>{why}</small></span>
      <Link className="link" href={`/runs/${run.id}`} aria-label={`See the ${taskInText(run.task)} run of ${day}`}>{day}</Link>
    </li>
  );
}
