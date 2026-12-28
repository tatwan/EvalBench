import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTheme } from "next-themes";
import { Link, useParams } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { Dialog } from "@/components/pick/Dialog";
import { Icon } from "@/components/pick/Icon";
import { COMPANIES, FACTS, JUDGE_CHECK, SETTINGS, useCompanies, useSummaries } from "@/hooks/use-library";
import { checkCompany, deleteResults, getSettings, saveSetting, testSetting, type Company, type Setting, type Tested } from "@/lib/api";
import { PROVIDERS, STATE_WORDS, jsonIn, matching, monthWords, needsYou, priceWords, whenWords, withoutCompany } from "@/lib/providers";

const THEMES = [["light", "Light"], ["dark", "Dark"], ["system", "Same as this computer"]] as const;
const USUAL_ADDRESS = "http://localhost:11434";
const OFF = ["", "0", "false", "no", "off"];
const PARTS = [["keys", "Keys and cloud models"], ["judge", "Judge"], ["ollama", "Ollama"], ["look", "Look"], ["data", "Your data"]] as const;

export default function Settings() {
  const wanted = useParams<{ part?: string }>().part, part = PARTS.find(([id]) => id === wanted)?.[0] ?? "keys";
  const { data, isError, refetch } = useQuery({ queryKey: SETTINGS, queryFn: getSettings, staleTime: 0 });
  const saved = !data ? (isError
    ? <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read your settings.</Alert>
    : <p className="mut" aria-busy="true">Reading your settings</p>) : null;
  return (
    <div className="page">
      <div><h1 className="t1" tabIndex={-1}>Settings</h1><p className="lede">Everything is kept on this computer.</p></div>
      <nav className="parts" aria-label="Parts of Settings">
        {PARTS.map(([id, name]) => <Link key={id} href={`/settings/${id}`} aria-current={id === part ? "page" : undefined}>{name}</Link>)}
      </nav>
      {part === "keys" && (saved ?? <Keys saved={data!} />)}
      {part === "judge" && (saved ?? <Judge saved={data!} />)}
      {part === "ollama" && (saved ?? <OllamaAddress saved={data!} />)}
      {part === "look" && <Look />}
      {part === "data" && <><DeleteAll /><p className="fine">EvalBench {__APP_VERSION__}</p></>}
    </div>
  );
}

const valueOf = (saved: Setting[], key: string) => saved.find((s) => s.key === key)?.value;
const isOn = (value: string | null | undefined, usually: boolean) => (value == null || value === "" ? usually : !OFF.includes(value.toLowerCase()));

/** Saves a choice at once, one after another, so two quick ones never overtake each other. */
function useSaving() {
  const client = useQueryClient(), last = useRef<Promise<unknown>>(Promise.resolve());
  const [state, setState] = useState<{ said?: string; problem?: string }>({});
  /** `undo` puts the page back when the server did not take it. */
  function save(key: string, value: string, undo: () => void) {
    setState({});
    last.current = last.current.then(async () => {
      try {
        await saveSetting(key, value);
        setState({ said: "Saved." });
      } catch {
        undo();
        setState({ problem: "That was not saved, so it is as it was. Try it again." });
      }
      await client.invalidateQueries({ queryKey: SETTINGS });
      client.invalidateQueries({ queryKey: FACTS });
    });
    return last.current;
  }
  const note = <p className="saved"><span role="status">{state.said}</span><span className="warn" role="alert">{state.problem}</span></p>;
  return { save, note };
}

// ── Keys and cloud models ─────────────────────────────────

function Keys({ saved }: { saved: Setting[] }) {
  const companies = useCompanies(), { save, note } = useSaving();
  const [offered, setOffered] = useState<string[]>(() => jsonIn(valueOf(saved, "allowed_eval_providers"), PROVIDERS.map((p) => p.id)));
  const [only, setOnly] = useState<Record<string, string[]>>(() => jsonIn(valueOf(saved, "allowed_eval_models"), {}));
  const [isPrivate, setPrivate] = useState(() => isOn(valueOf(saved, "openrouter_private"), true));
  return (
    <section className="card">
      <h2>Keys and cloud models</h2>
      <p className="lede">With a key you can compare your models with one in the cloud, or let one judge answers. Your questions then go to that company, and it may cost money. Keys are stored encrypted and never shown again.</p>
      {note}
      {!companies.data ? (companies.isError
        ? <Alert action={<button type="button" className="btn b-line" onClick={() => companies.refetch()}>Try again</button>}>EvalBench could not read what your keys can use.</Alert>
        : <p className="mut" aria-busy="true">Asking each company which models you can use</p>)
        : companies.data.map((c) => (
          <OneCompany key={c.id} company={c} isOffered={offered.includes(c.id)} only={only[c.id] ?? []}
            onOffer={(yes) => { const now = yes ? [...offered, c.id] : offered.filter((id) => id !== c.id); setOffered(now); save("allowed_eval_providers", JSON.stringify(now), () => setOffered(offered)); }}
            onOnly={(ids) => { const now = { ...only, [c.id]: ids }; setOnly(now); save("allowed_eval_models", JSON.stringify(now), () => setOnly(only)); }}>
            {c.id === "openrouter" && (
              <>
                <p className="mut">One key for many companies. Your questions go to OpenRouter, and from there to the company that runs the model.</p>
                <label className="tick"><input type="checkbox" checked={isPrivate} onChange={(e) => { const yes = e.target.checked; setPrivate(yes); save("openrouter_private", String(yes), () => setPrivate(!yes)); }} />Only use companies that do not keep my questions</label>
              </>
            )}
          </OneCompany>
        ))}
    </section>
  );
}

type CompanyProps = {
  company: Company; isOffered: boolean; only: string[]; onOffer: (yes: boolean) => void; onOnly: (ids: string[]) => void; children?: ReactNode;
};

function OneCompany({ company, isOffered, only, onOffer, onOnly, children }: CompanyProps) {
  const client = useQueryClient(), input = useRef<HTMLInputElement>(null);
  const { id, name, hasKey, state, models } = company, looks = PROVIDERS.find((p) => p.id === id)?.looks ?? "";
  const [open, setOpen] = useState(needsYou(state)), [typed, setTyped] = useState("");
  const [now, setNow] = useState<{ busy?: boolean; problem?: string; checked?: boolean }>({});
  const isFine = state === "works" || state === "unchecked" || state === "no_key";

  async function ask(step: () => Promise<unknown>, otherwise: string) {
    if (now.busy) return;
    setNow({ busy: true });
    try {
      await step();
      setNow({ checked: true });
    } catch {
      setNow({ problem: otherwise });
    }
    client.removeQueries({ queryKey: JUDGE_CHECK }); // what New run knew was about the key before
    await Promise.all([COMPANIES, SETTINGS, FACTS].map((queryKey) => client.invalidateQueries({ queryKey })));
  }
  const put = (known: Company) => client.setQueryData<Company[]>(COMPANIES, (was) => was?.map((c) => (c.id === id ? known : c)));
  const check = () => ask(async () => {
    if (typed.trim()) await saveSetting(`${id}_api_key`, typed.trim());
    if (!hasKey && !isOffered) onOffer(true); // a first key is there to be used
    setTyped(""); // once the server has it, it is not kept on the page
    put(await checkCompany(id, true));
  }, "The key could not be checked. Is EvalBench still running?");
  // Never saves what is typed: half a key would replace the good one.
  const refresh = () => ask(async () => put(await checkCompany(id)), `The models of ${name} could not be read. Is EvalBench still running?`);
  const remove = () => ask(async () => {
    await saveSetting(`${id}_api_key`, "");
    input.current?.focus(); // the button that was used is gone
  }, "The key was not removed. Try it again.");

  const listed = models.length === 1 ? "1 model" : `${models.length} models`;
  return (
    <details className="co" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <b>{name}</b>
        <span className="st"><span className={isFine ? (state === "works" ? "good" : "mut") : "bad"}>{STATE_WORDS[state]}</span>{models.length > 0 && <span className="mut">{listed}</span>}</span>
        <Icon name="down" />
      </summary>
      <div className="in">
        {children}
        <form className="withbtn" onSubmit={(e: FormEvent) => { e.preventDefault(); if (typed.trim() || hasKey) check(); else input.current?.focus(); }}>
          <input ref={input} className="field mono" type="password" autoComplete="off" aria-label={`${name} key`} placeholder={hasKey ? "A key is saved. Type a new one to replace it" : looks}
            value={typed} onChange={(e) => { setTyped(e.target.value); setNow({}); }} />
          <button className="btn b-line" aria-disabled={now.busy}>{now.busy ? "Checking" : hasKey && !typed.trim() ? "Check the key" : "Save and check"}<span className="sr"> for {name}</span></button>
          {hasKey && <button type="button" className="link" onClick={remove}>Remove<span className="sr"> the {name} key</span></button>}
        </form>
        <div role="status">
          {now.problem ? <p className="warn">{now.problem}</p> : hasKey && !now.busy && !typed && (
            <p className={state === "works" ? "why ok" : "why"}>
              {state === "works" ? `The key works. ${name} listed ${listed}. This check is free, so it cannot see whether you have credit.` : company.message}
              {state === "no_credit" && " When you have added some, check the key again."}
              {company.said && <span className="quoted"> {name} said: “{company.said}”</span>}
            </p>
          )}
        </div>
        {hasKey && (models.length > 0 ? <Models company={company} only={isOffered ? only : null} onOnly={onOnly} onRefresh={refresh} isBusy={!!now.busy} />
          : !now.busy && state === "works" && <p className="mut">{name} lists no model that EvalBench can use.</p>)}
        {hasKey && <label className="tick"><input type="checkbox" checked={isOffered} onChange={(e) => onOffer(e.target.checked)} />Offer its models in New run</label>}
      </div>
    </details>
  );
}

/** Every model of one company. `only`: those that are offered; none means all, and null that none is. */
function Models({ company, only, onOnly, onRefresh, isBusy }: { company: Company; only: string[] | null; onOnly: (ids: string[]) => void; onRefresh: () => void; isBusy: boolean }) {
  const [typed, setTyped] = useState(""), { name, models } = company, shown = matching(models, typed);
  const chosen = only?.filter((id) => models.some((m) => m.id === id)) ?? [], hasDates = models.some((m) => m.created), hasPrices = models.some((m) => m.price);
  return (
    <>
      <div className="found">
        <span className="mut">{company.readAt && `Read from ${name} ${whenWords(company.readAt)}, ${hasDates ? "newest first" : `highest version first, because ${name} gives no dates`}`}</span>
        <button type="button" className="btn b-line" aria-disabled={isBusy} onClick={() => !isBusy && onRefresh()}>{isBusy ? "Reading" : "Refresh"}<span className="sr"> the models of {name}</span></button>
      </div>
      {models.length > 2 && <input className="field" type="search" aria-label={`Search the models of ${name}`} placeholder={`Search ${models.length} models`} value={typed} onChange={(e) => setTyped(e.target.value)} />}
      {shown.length > 0 ? (
        <div className="mlist" tabIndex={0} role="group" aria-label={`Models of ${name}`}>
          {shown.map((m) => (
            <label key={m.id}>
              <input type="checkbox" disabled={!only} checked={chosen.includes(m.id)} onChange={(e) => onOnly(e.target.checked ? [...chosen, m.id] : chosen.filter((x) => x !== m.id))} />
              <b>{m.label}{m.label !== withoutCompany(m.id) && <small className="mono">{withoutCompany(m.id)}</small>}</b>
              <span className="r d">{monthWords(m.created)}</span>
              <span className="r">{priceWords(m.price)}</span>
            </label>
          ))}
        </div>
      ) : <p className="mut">No model has that in its name.</p>}
      <p className="fine">
        {!only ? "None is offered in New run." : chosen.length ? `${chosen.length} of ${models.length} are offered in New run.` : "All are offered in New run. Tick some to offer only those."}
        {hasPrices && " Prices are for a million tokens, a little less than a million words: what you send, then what comes back."}
      </p>
    </>
  );
}

// ── The judge ─────────────────────────────────────────────

const MANY = 25; // models; then a search is quicker than scrolling

function Judge({ saved }: { saved: Setting[] }) {
  const client = useQueryClient(), companies = useCompanies(), { save, note } = useSaving();
  const [ref, setRef] = useState(valueOf(saved, "judge_model") ?? ""), [on, setOn] = useState(() => isOn(valueOf(saved, "judge_enabled"), !!valueOf(saved, "judge_model")));
  const [typed, setTyped] = useState(""), [test, setTest] = useState<{ busy?: boolean; of?: string; result?: Tested; problem?: string }>({});
  const groups = (companies.data ?? []).map((c) => ({ ...c, models: c.models.filter((m) => m.capabilities.includes("text")) })).filter((c) => c.hasKey && c.models.length);
  const count = groups.reduce((n, g) => n + g.models.length, 0), company = companies.data?.find((c) => ref.startsWith(`${c.id}::`));
  const found = groups.map((g) => ({ ...g, models: matching(g.models, typed) })).filter((g) => g.models.length);
  const isListed = found.some((g) => g.models.some((m) => m.id === ref)), isCloud = ref !== withoutCompany(ref);

  const choose = (id: string) => { setRef(id); save("judge_model", id, () => setRef(ref)); };
  async function tryIt() {
    if (test.busy) return;
    setTest({ busy: true });
    try {
      setTest({ of: ref, result: await testSetting({ target: "judge", judgeModel: ref }) });
    } catch {
      setTest({ of: ref, problem: "The test did not work. Is EvalBench still running?" });
    }
    client.removeQueries({ queryKey: JUDGE_CHECK });
    client.invalidateQueries({ queryKey: COMPANIES });
    client.invalidateQueries({ queryKey: FACTS });
  }
  const { result, problem } = test.of === ref ? test : { result: undefined, problem: undefined }; // it was about the judge that was asked
  return (
    <section className="card">
      <h2>Judge</h2>
      <p className="lede">A judge is a model that rates how well answers are written, and says why. Its scores are shown beside the result. It never decides right or wrong.</p>
      <label className="tick" style={{ marginTop: 8 }}><input type="checkbox" checked={on} onChange={(e) => { const yes = e.target.checked; setOn(yes); save("judge_enabled", String(yes), () => setOn(!yes)); }} />Let a judge score answers</label>
      {on && (
        <div className="judgeform">
          {count > MANY && <input className="field" type="search" aria-label="Search the models that can judge" placeholder={`Search ${count} models`} value={typed} onChange={(e) => setTyped(e.target.value)} />}
          <div>
            <label className="l" htmlFor="judge">Judge model</label>
            <div className="withbtn">
              <select id="judge" className="field" value={ref} onChange={(e) => choose(e.target.value)}>
                <option value="">None chosen</option>
                {ref && !isListed && <option value={ref}>{withoutCompany(ref)}</option>}
                {found.map((g) => <optgroup key={g.id} label={g.name}>{g.models.map((m) => <option key={m.id} value={m.id}>{m.label}{m.price ? ` (${priceWords(m.price)})` : ""}</option>)}</optgroup>)}
              </select>
              {ref && <button type="button" className="btn b-line" aria-disabled={test.busy} onClick={tryIt}>{test.busy ? "Testing" : "Test the judge"}</button>}
            </div>
          </div>
          {!count && <p className="fine">{companies.isFetching ? "Reading which models you can use" : <>No key gives you a model that can judge yet. Add one under <Link className="link inline" href="/settings/keys">Keys and cloud models</Link>.</>}</p>}
          {isCloud && <p className="fine">The test asks it to score one short sentence. It is a real request to {company?.name ?? "that company"}, so it costs a little: usually less than one cent.</p>}
          <div role="status">
            {problem && <p className="warn">{problem}</p>}
            {result && (result.ok ? (
              <div className="jr">
                <p className="good"><b>{result.message}</b></p>
                <p>It read: “{result.sample}”</p>
                <p>It gave <b>{result.score} of 5</b>{result.reason && <> and said: “{result.reason}”</>}</p>
              </div>
            ) : (
              <p className="why"><b>The judge could not score.</b> {result.message}{result.details && <span className="quoted"> It said: “{result.details}”</span>} {company && needsYou(company.state) && <Link className="link inline" href="/settings/keys">Go to the key</Link>}</p>
            ))}
          </div>
        </div>
      )}
      {note}
    </section>
  );
}

// ── Ollama ────────────────────────────────────────────────

function OllamaAddress({ saved }: { saved: Setting[] }) {
  const client = useQueryClient(), [host, setHost] = useState(valueOf(saved, "ollama_host") ?? "");
  const [state, setState] = useState<{ busy?: boolean; ok?: boolean; said?: string }>({});
  async function check(e: FormEvent) {
    e.preventDefault();
    if (state.busy) return;
    setState({ busy: true });
    try {
      await saveSetting("ollama_host", host.trim());
      const { ok, message, details } = await testSetting({ target: "ollama", ...(host.trim() && { ollamaHost: host.trim() }) });
      setState({ ok, said: `Saved. ${message}${details ? ` ${details}` : ""}` });
    } catch {
      setState({ ok: false, said: "That did not work. Is EvalBench still running?" });
    }
    client.invalidateQueries();
  }
  return (
    <section className="card">
      <h2>Ollama</h2>
      <p className="lede">Ollama runs the models on this computer. Change the address only if yours is somewhere else.</p>
      <form onSubmit={check} noValidate style={{ marginTop: 14, maxWidth: 620 }}>
        <label className="l" htmlFor="host">Address of Ollama</label>
        <div className="withbtn">
          <input id="host" className="field mono" type="url" spellCheck={false} placeholder={USUAL_ADDRESS} value={host} onChange={(e) => { setHost(e.target.value); setState({}); }} />
          <button className="btn b-line" aria-disabled={state.busy}>{state.busy ? "Checking" : "Save and check"}</button>
          <span className={`tested ${state.ok ? "good" : "bad"}`} role="status">{state.said}</span>
        </div>
      </form>
    </section>
  );
}

// ── The rest ──────────────────────────────────────────────

function Look() {
  const { theme, setTheme } = useTheme();
  return (
    <section className="card">
      <fieldset>
        <legend className="ask">Light or dark</legend>
        <div className="seg2">
          {THEMES.map(([id, name]) => <label key={id}><input type="radio" name="theme" checked={theme === id} onChange={() => setTheme(id)} />{name}</label>)}
        </div>
      </fieldset>
    </section>
  );
}

function DeleteAll() {
  const client = useQueryClient(), runs = useSummaries().data;
  const [open, setOpen] = useState(false), [state, setState] = useState<{ busy?: boolean; said?: string; problem?: string }>({});
  async function wipe() {
    if (state.busy) return;
    setState({ busy: true });
    try {
      await deleteResults();
      // Run numbers start again, so nothing about an old run may be left to stand in for a new one.
      client.removeQueries({ type: "inactive" });
      await client.invalidateQueries();
      setState({ said: "All results are deleted." });
    } catch {
      setState({ problem: "Nothing was deleted. Try it again." });
    }
    setOpen(false);
  }
  return (
    <section className="card">
      <h2>Start again</h2>
      <p className="lede">Delete every result and begin with an empty list of runs.</p>
      <div className="acts"><button type="button" className="btn no" onClick={() => { setState({}); setOpen(true); }}>Delete all results</button></div>
      <p role="status" style={{ marginTop: state.said ? 10 : 0 }}>{state.said}</p>
      {state.problem && <p className="warn" role="alert" style={{ marginTop: 10 }}>{state.problem}</p>}
      {open && (
        <Dialog title="Delete all results?" close="Keep them" onClose={() => setOpen(false)}
          action={<button type="button" className="btn no" aria-disabled={state.busy} onClick={wipe}>{state.busy ? "Deleting" : "Delete them"}</button>}>
          <p>This cannot be undone. It deletes:</p>
          <ul>
            <li>{runs ? `${runs.length} run${runs.length === 1 ? "" : "s"}` : "Every run"}, with their answers and your corrections</li>
            <li>Every blind vote and rating</li>
          </ul>
          <p className="mut">Your models, questions, keys and settings stay.</p>
        </Dialog>
      )}
    </section>
  );
}
