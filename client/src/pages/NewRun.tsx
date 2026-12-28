import { useRef, useState, type FormEvent, type RefObject } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useSearch } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { NoModels, OllamaOff } from "@/components/pick/Ollama";
import { SayTask } from "@/components/pick/SayTask";
import { COMPANIES, DATASETS, FACTS, JUDGE_CHECK, MODELS, SETTINGS, SUMMARIES, useAllDatasets, useAllModels, useCompanies, useFacts, useOllamaOff, useSummaries } from "@/hooks/use-library";
import { ApiError, checkCompany, getSettings, lookAgain, startRun, type CloudModel, type Company, type Dataset, type Model, type NewRunFacts, type RunSummary, type Task } from "@/lib/api";
import { speedOf, timeWords } from "@/lib/past-runs";
import { PROVIDERS, jsonIn, matching, needsYou, priceWords, providerName, withoutCompany } from "@/lib/providers";
import { ENOUGH, TASKS, givesPick } from "@/lib/tasks";
import { shortName, shortSpeed, sizeWords } from "@/lib/verdict-words";

const USUAL_BAR = 0.7;
const JUDGE_FAILED = "The judge cannot score now."; // how the server begins, before it says why

/** What the address asks for: /new?dataset=4&models=1,2&cloud=name&task=reasoning */
type Wish = { dataset: number | null; models: number[]; cloud: string[]; task: Task | null };
function wishIn(search: string): Wish {
  const query = new URLSearchParams(search), task = query.get("task");
  return {
    dataset: Number(query.get("dataset")) || null,
    models: (query.get("models") ?? "").split(",").map(Number).filter(Boolean),
    cloud: query.getAll("cloud"),
    task: TASKS.find((t) => t.id === task)?.id ?? null,
  };
}

export default function NewRun() {
  const search = useSearch();
  const models = useAllModels(), datasets = useAllDatasets(), facts = useFacts(), runs = useSummaries();
  const parts = [models, datasets, facts], ready = models.data && datasets.data && facts.data;
  return (
    <div className="page">
      <h1 className="t1" tabIndex={-1}>New run</h1>
      {ready ? <Form key={search} wish={wishIn(search)} models={models.data!} datasets={datasets.data!} facts={facts.data!} runs={runs.data ?? []} />
        : parts.some((p) => p.isError) ? (
          <Alert action={<button type="button" className="btn b-line" onClick={() => parts.forEach((p) => p.isError && p.refetch())}>Try again</button>}>
            EvalBench could not read your models and questions.
          </Alert>
        ) : <p className="mut" aria-busy="true">Reading your models and questions</p>}
    </div>
  );
}

/** The smallest set with enough questions for a clear lead comes first. */
function inOrder(sets: Dataset[]): Dataset[] {
  return [...sets].sort((a, b) => Number(a.itemCount < ENOUGH) - Number(b.itemCount < ENOUGH) || a.itemCount - b.itemCount || a.title.localeCompare(b.title));
}

type Kind = Model["kind"];
type FormProps = { wish: Wish; models: Model[]; datasets: Dataset[]; facts: NewRunFacts; runs: RunSummary[] };

function Form({ wish, models, datasets, facts, runs }: FormProps) {
  const client = useQueryClient(), [, navigate] = useLocation();
  // Some old runs tested one task with questions that now count for another. When the address names both, the task wins.
  const wished = datasets.find((d) => d.id === wish.dataset && (!wish.task || !d.task || d.task === wish.task));
  const usable = (id: Task) => id !== "code" || !facts.codeProblem;

  // "own": a set of your own that does not say yet what it tests.
  const [task, setTask] = useState<Task | "own">(() => {
    if (wished && !wished.task) return "own";
    const asked = models.filter((m) => wish.models.includes(m.id));
    const wanted = wished?.task ?? wish.task ?? (asked.length && asked.every((m) => m.kind === "embeddings") ? "embedding" : "reasoning");
    return usable(wanted) ? wanted : "reasoning";
  });
  const [sets, setSets] = useState<Partial<Record<Task | "own", number>>>(() => (wished ? { [wished.task ?? "own"]: wished.id } : {}));
  const [chosen, setChosen] = useState<Partial<Record<Kind, number[]>>>({}); // nothing for a kind: all of them
  const [cloud, setCloud] = useState<string[]>(wish.cloud);
  const [judge, setJudge] = useState(true);
  const [share, setShare] = useState(USUAL_BAR);
  const [state, setState] = useState<{ busy: boolean; problem: string }>({ busy: false, problem: "" });
  const form = useRef<HTMLFormElement>(null);
  const clear = () => setState((s) => (s.problem ? { ...s, problem: "" } : s));

  const untold = datasets.filter((d) => !d.task);
  const options = inOrder(datasets.filter((d) => (task === "own" ? !d.task : d.task === task)));
  const set = options.find((d) => d.id === sets[task]) ?? options[0], total = set?.itemCount ?? 0;
  const picks = task === "own" || givesPick(task);
  const barCount = Math.max(1, Math.ceil(share * total - 1e-9)); // the same sum as on the server

  const kind: Kind = task === "embedding" ? "embeddings" : "answers";
  const isOff = useOllamaOff();
  const local = models.filter((m) => m.family !== "cloud" && m.isInstalled && m.kind === kind).sort((a, b) => a.name.localeCompare(b.name));
  const asked = local.filter((m) => wish.models.includes(m.id)).map((m) => m.id);
  const wanted = chosen[kind] ?? (asked.length ? asked : local.map((m) => m.id));
  const competing = local.filter((m) => wanted.includes(m.id));

  const clouds = useCloudModels(task === "embedding", facts.judge?.ref);
  // An address from an earlier version names a model without its company.
  const usableIds = cloud.map((id) => clouds.models.find((m) => m.id === id || withoutCompany(m.id) === id)?.id);
  const yardsticks = usableIds.filter((id) => !!id) as string[];
  const leftOut = clouds.isRead ? cloud.filter((_, i) => !usableIds[i]) : [];
  const answers = (competing.length + yardsticks.length) * total;
  const time = task === "own" ? null : timeWords(runs, task, answers);
  const judged = !!facts.judge && task !== "own" && facts.judgedTasks.includes(task);
  const check = useJudgeCheck(facts.judge, judged), [refused, setRefused] = useState(""); // what the judge said when the run was to start
  const judgeProblem = !judged ? "" : refused || (check.data ? check.data.problem : facts.judge!.problem) || "";
  const isJudged = judged && judge && !judgeProblem, requests = task === "own" ? 0 : answers * (facts.judgeRequests[task] ?? 0);
  const judgeTitle = useRef<HTMLHeadingElement>(null);
  async function checkJudge() {
    if (facts.judge!.provider) {
      const company = await checkCompany(facts.judge!.provider, true).catch(() => null);
      if (company) client.setQueryData(COMPANIES, (was: Company[] | undefined) => was?.map((c) => (c.id === company.id ? company : c)));
      client.setQueryData([...JUDGE_CHECK, facts.judge!.ref], company ? said(company) : { problem: "EvalBench could not check it. Is it still running?", isSure: false });
    }
    await client.invalidateQueries({ queryKey: FACTS });
    setRefused("");
    judgeTitle.current?.focus({ preventScroll: true }); // the button may be gone
  }

  function toggle(id: number) {
    clear();
    setChosen({ ...chosen, [kind]: wanted.includes(id) ? wanted.filter((x) => x !== id) : [...wanted, id] });
  }
  async function look() {
    await client.fetchQuery({ queryKey: MODELS, queryFn: lookAgain, staleTime: 0 }).catch(() => client.invalidateQueries({ queryKey: MODELS }));
  }
  function stop(problem: string, focusOn?: string) {
    setState({ busy: false, problem });
    if (focusOn) form.current?.querySelector<HTMLElement>(focusOn)?.focus();
  }

  async function start(event: FormEvent) {
    event.preventDefault();
    if (state.busy) return;
    if (task === "own") return stop("Say how these answers can be checked first.", "[name=how]");
    if (!set) return stop("There are no questions for this task yet.");
    if (isOff) return stop("Start Ollama first.");
    if (!competing.length) return stop("Choose at least one local model.", "[name=model]");
    if (cloud.length && !clouds.isRead && !clouds.isError) return stop("EvalBench is still reading which cloud models you can use. Try again in a moment.");
    setState({ busy: true, problem: "" });
    try {
      const { id } = await startRun({
        modelIds: competing.map((m) => m.id), cloudModels: yardsticks, taskType: task, datasetId: set.id,
        bar: picks ? barCount / total : USUAL_BAR, useJudge: isJudged,
      });
      client.invalidateQueries({ queryKey: SUMMARIES });
      client.invalidateQueries({ queryKey: DATASETS });
      navigate(`/runs/${id}`);
    } catch (error) {
      const why = (error instanceof ApiError && error.status === 409 && error.detail) || "";
      if (isJudged && why.startsWith(JUDGE_FAILED)) {
        client.invalidateQueries({ queryKey: COMPANIES });
        setRefused(why.slice(JUDGE_FAILED.length).trim());
        return stop("The run did not start, because the judge cannot score now. You can start without it.");
      }
      stop((error instanceof ApiError && error.detail) || "The run did not start. Your choices are still here; try again.");
    }
  }

  return (
    <form className="setup" ref={form} onSubmit={start} noValidate>
      <div className="stack">
        <fieldset className="card">
          <legend className="sr">Task</legend>
          <h2 style={{ marginBottom: 14 }}>What do you need a model for?</h2>
          <div className="opts tasks">
            {TASKS.map((t) => (
              <label key={t.id} className="opt">
                <input type="radio" name="task" checked={task === t.id} disabled={!usable(t.id)} onChange={() => { clear(); setTask(t.id); }} />
                <b>{t.name}</b><span>{usable(t.id) ? t.about : facts.codeProblem}</span>
              </label>
            ))}
            {untold.length > 0 && (
              <label className="opt">
                <input type="radio" name="task" checked={task === "own"} onChange={() => { clear(); setTask("own"); }} />
                <b>Your own questions</b><span>From before, without a task</span>
              </label>
            )}
          </div>
        </fieldset>

        <fieldset className="card">
          <legend className="sr">Questions</legend>
          <div className="head" style={{ marginBottom: 14 }}>
            <h2>Which questions?</h2>
            <Link className="link" href="/datasets">Add your own</Link>
          </div>
          <div className="opts">
            {options.map((d) => (
              <label key={d.id} className="opt">
                <input type="radio" name="set" checked={d.id === set?.id} onChange={() => { clear(); setSets({ ...sets, [task]: d.id }); }} />
                <b>{d.title}</b><span>{d.itemCount} question{d.itemCount === 1 ? "" : "s"}{!d.builtIn && ", yours"}</span>
              </label>
            ))}
          </div>
          {task === "own" && set && <SayTask key={set.id} set={set} onSaved={(saved) => { clear(); setSets({ ...sets, [saved]: set.id }); setTask(saved); }} />}
        </fieldset>

        {isOff ? <OllamaOff /> : (
          <fieldset className="card">
            <legend className="sr">Models</legend>
            {local.length ? (
              <>
                <div className="head" style={{ marginBottom: 6 }}>
                  <h2>Which models should compete?</h2>
                  <button type="button" className="link" onClick={() => { clear(); setChosen({ ...chosen, [kind]: competing.length === local.length ? [] : local.map((m) => m.id) }); }}>
                    {competing.length === local.length ? "Clear all" : "Select all"}
                  </button>
                </div>
                {local.map((m) => {
                  const speed = speedOf(runs, m.id);
                  return (
                    <label key={m.id} className="mrow">
                      <input type="checkbox" name="model" checked={wanted.includes(m.id)} onChange={() => toggle(m.id)} />
                      <b className="mono">{shortName(m.name)}</b>
                      <span>{m.sizeGb ? sizeWords(m.sizeGb) : ""}</span>
                      <span>{speed && shortSpeed(speed)}</span>
                    </label>
                  );
                })}
                <p className="fine" style={{ marginTop: 10 }}>
                  They run one after another, so their speeds are fair. {kind === "embeddings" ? "Only models made for finding text are listed." : "Models that only find text are listed under that task."}
                </p>
              </>
            ) : isOff === undefined ? <p className="mut" aria-busy="true">Looking for models</p> : <NoModels finding={kind === "embeddings"} onLook={look} />}
          </fieldset>
        )}

        {judged && <JudgeChoice judge={facts.judge!} on={judge} problem={judgeProblem} heading={judgeTitle} key={facts.judge!.ref} words={!facts.judge!.provider ? "" : check.isFetching ? " Checking its key." : check.data?.isSure ? " Its key works." : " Its key could not be checked now."} onChange={(on) => { clear(); setJudge(on); }} onAgain={checkJudge} />}

        <details className="card" open={wish.cloud.length > 0 || undefined}>
          <summary>More options</summary>
          <CloudChoice clouds={clouds} chosen={yardsticks} leftOut={leftOut} onToggle={(id) => setCloud(yardsticks.includes(id) ? yardsticks.filter((x) => x !== id) : [...yardsticks, id])} />
          {!judged && (
            <section className="more">
              <h3>Judge</h3>
              <p>A judge is a model that scores the answers and says why. {facts.judge || (task !== "own" && !facts.judgedTasks.includes(task)) ? "It has nothing to score in this task."
                : <>No judge is on. You can choose one in <Link className="link" href="/settings/judge">Settings</Link>.</>}</p>
            </section>
          )}
        </details>
      </div>

      <aside className="card side" aria-label="The run">
        {picks ? (
          <>
            <h2>Set your bar first</h2>
            <label htmlFor="bar">Good enough means at least <b>{barCount} of {total}</b> right</label>
            <input type="range" id="bar" min={1} max={Math.max(1, total)} value={barCount} aria-valuetext={`${barCount} of ${total}`}
              onChange={(e) => setShare(Number(e.target.value) / total)} />
            <p className="fine">Deciding before you see results keeps the verdict honest.{total < ENOUGH && ` With ${total} question${total === 1 ? "" : "s"}, no lead can be called clear.`}</p>
          </>
        ) : (
          <>
            <h2>Scores only</h2>
            <p className="fine">There is no right or wrong here. You get answers to read side by side, but no pick.</p>
          </>
        )}
        <div>
          <span className="big">{answers}</span>
          <p className="mut">answer{answers === 1 ? "" : "s"} to {picks ? "check" : "collect"}</p>
          {time && <p className="fine" style={{ marginTop: 6 }}>{time}</p>}
        </div>
        {task === "summarization" && facts.summariesDownload && <p className="fine">The first run of summaries downloads a scoring model of more than 1 GB. It is needed once.</p>}
        {isJudged && facts.judge!.provider && (
          <p className="fine">The judge, <span className="mono">{facts.judge!.model}</span>, gets the questions and answers through {providerName(facts.judge!.provider)}: about {requests + 1} small requests, one of them now to see that it works. This costs money.</p>
        )}
        <p className="warn" role="alert">{state.problem}</p>
        <button className="btn b-brand" aria-disabled={state.busy}>{state.busy ? (isJudged && facts.judge!.provider ? "Trying the judge" : "Starting") : judgeProblem ? "Start without the judge" : "Start the run"}</button>
      </aside>
    </form>
  );
}

// ── More options ──────────────────────────────────────────

type CloudChoiceModel = CloudModel & { provider: string };
type Clouds = { models: CloudChoiceModel[]; isRead: boolean; isError: boolean; hasKey: boolean };

/** Cloud models with a key, from the companies that Settings allows. The judge does not compete. */
function useCloudModels(finding: boolean, judge: string | undefined): Clouds {
  const settings = useQuery({ queryKey: SETTINGS, queryFn: getSettings, staleTime: 0 }), companies = useCompanies();
  const value = (key: string) => settings.data?.find((s) => s.key === key)?.value;
  const allowed = jsonIn<string[]>(value("allowed_eval_providers"), PROVIDERS.map((p) => p.id)), only = jsonIn<Record<string, string[]>>(value("allowed_eval_models"), {});
  const models = (companies.data ?? []).filter((c) => allowed.includes(c.id)).flatMap((c) => {
    const chosen = c.models.filter((m) => only[c.id]?.includes(m.id)); // when none of them is left, all are offered
    return (chosen.length ? chosen : c.models).map((m) => ({ ...m, provider: c.id }));
  }).filter((m) => m.id !== judge && m.capabilities.includes("embedding") === finding);
  return { models, isRead: !!settings.data && !!companies.data, isError: settings.isError || companies.isError, hasKey: !!companies.data?.some((c) => c.hasKey) };
}

const MANY = 12; // models; then there is a search

function CloudChoice({ clouds, chosen, leftOut, onToggle }: { clouds: Clouds; chosen: string[]; leftOut: string[]; onToggle: (id: string) => void }) {
  const [typed, setTyped] = useState("");
  const providers = Array.from(new Set(clouds.models.map((m) => m.provider))), found = matching(clouds.models, typed);
  // What is ticked stays in view whatever is typed.
  const shown = clouds.models.filter((m) => found.includes(m) || chosen.includes(m.id));
  return (
    <section className="more">
      <h3>Compare with a cloud model</h3>
      <p>A cloud model is a yardstick. It is never picked, because it does not run on your computer.</p>
      {leftOut.length > 0 && <p>{leftOut.map(withoutCompany).join(" and ")} {leftOut.length > 1 ? "are" : "is"} left out, because {leftOut.length > 1 ? "they" : "it"} cannot be used now.</p>}
      {!clouds.isRead && <p>{clouds.isError ? "EvalBench could not read which cloud models you can use." : "Reading which cloud models you can use"}</p>}
      {clouds.isRead && !providers.length && clouds.hasKey && <p>None of your keys gives a model for this task that is offered here. See <Link className="link" href="/settings/keys">Settings</Link>.</p>}
      {clouds.isRead && !providers.length && !clouds.hasKey && <p>To compare with a cloud model, add a key in <Link className="link" href="/settings/keys">Settings</Link>.</p>}
      {clouds.models.length > MANY && <input className="field" type="search" style={{ marginTop: 12 }} aria-label="Search the cloud models" placeholder={`Search ${clouds.models.length} models`} value={typed} onChange={(e) => setTyped(e.target.value)} />}
      {clouds.models.length > 0 && !shown.length && <p>No model has that in its name.</p>}
      {providers.filter((provider) => shown.some((m) => m.provider === provider)).map((provider) => (
        <fieldset key={provider}>
          <legend>{providerName(provider)}</legend>
          <p>This sends your questions to {providerName(provider)} and may cost money.</p>
          {shown.filter((m) => m.provider === provider).map((m) => (
            <label key={m.id} className="tick"><input type="checkbox" checked={chosen.includes(m.id)} onChange={() => onToggle(m.id)} /><span>{m.label}{m.price && <span className="mut"> {priceWords(m.price)}</span>}</span></label>
          ))}
        </fieldset>
      ))}
    </section>
  );
}

/** What a check of the key says about the judge. A company that is busy does not stop anyone. */
const said = (c: Company) => ({ problem: needsYou(c.state) || c.state === "no_key" || c.state === "offline" ? c.message : "", isSure: c.state === "works" });

/** Whether the judge's key still works. Free, and asked once when someone opens New run. */
function useJudgeCheck(judge: NewRunFacts["judge"], wanted: boolean) {
  const client = useQueryClient(), provider = judge?.provider;
  return useQuery({
    queryKey: [...JUDGE_CHECK, judge?.ref], enabled: wanted && !!provider, staleTime: 60_000,
    queryFn: async () => {
      const company = await checkCompany(provider!);
      client.setQueryData<Company[]>(COMPANIES, (was) => was?.map((c) => (c.id === company.id ? company : c)));
      return said(company);
    },
  });
}

type JudgeProps = { judge: NonNullable<NewRunFacts["judge"]>; on: boolean; problem: string; words: string; heading: RefObject<HTMLHeadingElement>; onChange: (on: boolean) => void; onAgain: () => Promise<void> };

function JudgeChoice({ judge, on, problem, words, heading, onChange, onAgain }: JudgeProps) {
  const [isBusy, setBusy] = useState(false);
  async function again() {
    if (isBusy) return;
    setBusy(true);
    await onAgain();
    setBusy(false);
  }
  return (
    <section className="card" aria-labelledby="judge">
      <h2 id="judge" ref={heading} tabIndex={-1}>Judge</h2>
      <p className="mut" style={{ marginTop: 6 }}>It scores the answers and says why. Its scores are shown beside the result, and never decide it.</p>
      {problem ? (
        <>
          <p className="why" role="alert" style={{ marginTop: 14 }}><b><span className="mono">{judge.model}</span> is not ready.</b> {problem} You can run without it, and let a judge score the saved answers later.</p>
          <div className="acts">
            {judge.provider && <Link className="btn b-line" href="/settings/keys">Fix the key</Link>}
            <Link className="btn b-line" href="/settings/judge">Choose another judge</Link>
            <button type="button" className="btn b-line" aria-disabled={isBusy} onClick={again}>{isBusy ? "Checking" : "Check it again"}</button>
          </div>
        </>
      ) : (
        <label className="tick" style={{ marginTop: 8 }}>
          <input type="checkbox" checked={on} onChange={(e) => onChange(e.target.checked)} />
          <span>Let <span className="mono">{judge.model}</span> score the answers too.{words && <span className="mut" role="status">{words}</span>}</span>
        </label>
      )}
    </section>
  );
}
