import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTheme } from "next-themes";
import { Alert } from "@/components/pick/Alert";
import { Dialog } from "@/components/pick/Dialog";
import { JUDGES, OFFERS, SETTINGS, useSummaries } from "@/hooks/use-library";
import { deleteResults, getJudges, getOffers, getSettings, saveSetting, testSetting, type CloudOffer, type Setting } from "@/lib/api";
import { PROVIDERS, jsonIn, providerName, type Provider } from "@/lib/providers";

const THEMES = [["light", "Light"], ["dark", "Dark"], ["system", "Same as this computer"]] as const;
const USUAL_ADDRESS = "http://localhost:11434";
const OFF = ["", "0", "false", "no", "off"];

export default function Settings() {
  const { data, isError, refetch } = useQuery({ queryKey: SETTINGS, queryFn: getSettings, staleTime: 0 });
  return (
    <div className="page">
      <div><h1 className="t1" tabIndex={-1}>Settings</h1><p className="lede">Everything is kept on this computer.</p></div>
      <Look />
      {data ? <Form saved={data} />
        : isError ? <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read your settings.</Alert>
        : <p className="mut" aria-busy="true">Reading your settings</p>}
      <DeleteAll />
      <p className="fine">EvalBench {__APP_VERSION__}</p>
    </div>
  );
}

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

// ── What is saved with the button ─────────────────────────

type Values = {
  host: string; judgeOn: boolean; judge: string;
  keys: Partial<Record<Provider, string>>; // only what was typed: a saved key stays on the server
  offered: Provider[]; only: Record<string, string[]>;
};

function read(saved: Setting[]): Values {
  const value = (key: string) => saved.find((s) => s.key === key)?.value;
  const judge = value("judge_model") ?? "", on = value("judge_enabled");
  return {
    host: value("ollama_host") ?? "", judge, judgeOn: on == null ? !!judge : !OFF.includes(on.toLowerCase()), keys: {},
    offered: jsonIn(value("allowed_eval_providers"), PROVIDERS.map((p) => p.id)), only: jsonIn(value("allowed_eval_models"), {}),
  };
}

/** What the server keeps for these values. */
const written = (v: Values): Record<string, string> => ({
  ollama_host: v.host.trim(), judge_enabled: String(v.judgeOn), judge_model: v.judge,
  allowed_eval_providers: JSON.stringify(v.offered), allowed_eval_models: JSON.stringify(v.only),
  ...Object.fromEntries(Object.entries(v.keys).filter(([, key]) => key.trim()).map(([id, key]) => [`${id}_api_key`, key.trim()])),
});

function Form({ saved }: { saved: Setting[] }) {
  const client = useQueryClient();
  const [now, setNow] = useState(() => read(saved)), [state, setState] = useState<{ busy?: boolean; said?: string; problem?: string }>({});
  const offers = useQuery({ queryKey: OFFERS, queryFn: getOffers }), judges = useQuery({ queryKey: JUDGES, queryFn: getJudges });
  const hasKey = (id: Provider) => saved.some((s) => s.key === `${id}_api_key` && s.isSet);
  const change = (part: Partial<Values>) => { setNow((was) => ({ ...was, ...part })); setState({}); };

  // What was typed for a key is not kept on the page once the server has it.
  async function store(values: Record<string, string>) {
    for (const [key, value] of Object.entries(values)) await saveSetting(key, value);
    await Promise.all([client.invalidateQueries({ queryKey: SETTINGS }), client.invalidateQueries({ queryKey: OFFERS }), client.invalidateQueries({ queryKey: JUDGES })]);
  }
  async function save(e: FormEvent) {
    e.preventDefault();
    if (state.busy) return;
    setState({ busy: true });
    try {
      await store(written(now));
      setNow((was) => ({ ...was, keys: {} }));
      setState({ said: "Saved." });
    } catch {
      setState({ problem: "Not everything was saved. Try it again." });
    }
  }
  async function remove(id: Provider, input: HTMLInputElement | null) {
    try {
      await store({ [`${id}_api_key`]: "" });
      input?.focus(); // the button that was used is gone
      setState({ said: `The ${providerName(id)} key is removed.` });
    } catch {
      setState({ problem: "The key was not removed. Try it again." });
    }
  }

  const judged = PROVIDERS.map((p) => ({ ...p, models: judges.data?.[p.id] ?? [] })).filter((p) => p.models.length);
  const listed = judged.some((p) => p.models.some((m) => m.id === now.judge));
  return (
    <form className="page" onSubmit={save}>
      <section className="card">
        <h2>Ollama</h2>
        <p className="lede">Ollama runs the models on this computer. Change the address only if yours is somewhere else.</p>
        <div style={{ marginTop: 14, maxWidth: 560 }}>
          <label className="l" htmlFor="host">Address of Ollama</label>
          <div className="withbtn">
            <input id="host" className="field mono" type="url" spellCheck={false} placeholder={USUAL_ADDRESS} value={now.host} onChange={(e) => change({ host: e.target.value })} />
            <Test name="Test Ollama" what={{ target: "ollama", ...(now.host.trim() && { ollamaHost: now.host.trim() }) }} />
          </div>
        </div>
      </section>

      <section className="card">
        <h2>Cloud models</h2>
        <p className="lede">With a key you can compare your models with one in the cloud, or let one judge answers. Your questions then go to that company, and it may cost money. Keys are stored encrypted and never shown again.</p>
        <div className="clouds">
          {PROVIDERS.map((p) => (
            <Cloud key={p.id} {...p} hasKey={hasKey(p.id)} typed={now.keys[p.id] ?? ""} offers={offers.data?.[p.id] ?? []} isReading={offers.isFetching}
              isOffered={now.offered.includes(p.id)} only={now.only[p.id] ?? []} onKey={(key) => change({ keys: { ...now.keys, [p.id]: key } })} onRemove={(input) => remove(p.id, input)}
              onOffer={(yes) => change({ offered: yes ? [...now.offered, p.id] : now.offered.filter((id) => id !== p.id) })}
              onOnly={(ids) => change({ only: { ...now.only, [p.id]: ids } })} />
          ))}
        </div>
      </section>

      <section className="card">
        <h2>Judge</h2>
        <p className="lede">A judge is a cloud model that rates how well answers are written. Its scores are shown beside the result. It never decides right or wrong.</p>
        <label className="tick" style={{ marginTop: 8 }}><input type="checkbox" checked={now.judgeOn} onChange={(e) => change({ judgeOn: e.target.checked })} />Let a judge score answers</label>
        <div style={{ marginTop: 8, maxWidth: 560 }}>
          <label className="l" htmlFor="judge">Judge model</label>
          <div className="withbtn">
            <select id="judge" className="field" disabled={!now.judgeOn} value={now.judge} onChange={(e) => change({ judge: e.target.value })}>
              <option value="">None chosen</option>
              {now.judge && !listed && <option value={now.judge}>{now.judge}</option>}
              {judged.map((p) => <optgroup key={p.id} label={p.name}>{p.models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}</optgroup>)}
            </select>
            {now.judgeOn && now.judge && <Test name="Test the judge" what={{ target: "judge", judgeModel: now.judge, ...typedKeys(now) }} />}
          </div>
          {now.judgeOn && !judged.length && <p className="fine" style={{ marginTop: 8 }}>{judges.isFetching ? "Reading which models you can use" : "Save a key above first. Then its models are listed here."}</p>}
        </div>
      </section>

      <div className="saving">
        <button className="btn b-brand" aria-disabled={state.busy}>{state.busy ? "Saving" : "Save settings"}</button>
        <span role="status">{state.said}</span>
        <span className="warn" role="alert">{state.problem}</span>
      </div>
    </form>
  );
}

const typedKeys = (v: Values) => Object.fromEntries(Object.entries(v.keys).filter(([, key]) => key.trim()).map(([id, key]) => [`${id}ApiKey`, key.trim()]));

type CloudProps = {
  id: Provider; name: string; looks: string; hasKey: boolean; typed: string; offers: CloudOffer[]; isReading: boolean; isOffered: boolean; only: string[];
  onKey: (key: string) => void; onRemove: (input: HTMLInputElement | null) => void; onOffer: (yes: boolean) => void; onOnly: (ids: string[]) => void;
};

function Cloud({ id, name, looks, hasKey, typed, offers, isReading, isOffered, only, onKey, onRemove, onOffer, onOnly }: CloudProps) {
  const input = useRef<HTMLInputElement>(null), count = only.filter((model) => offers.some((o) => o.id === model)).length;
  return (
    <fieldset>
      <legend className="ask">{name}</legend>
      {hasKey && <p className="haskey"><span>A key is saved.</span><button type="button" className="link" onClick={() => onRemove(input.current)}>Remove<span className="sr"> the {name} key</span></button></p>}
      <div className="withbtn">
        <input ref={input} className="field mono" type="password" autoComplete="off" aria-label={hasKey ? "Key, to replace the saved one" : "Key"} placeholder={hasKey ? "Type a new key to replace it" : looks} value={typed} onChange={(e) => onKey(e.target.value)} />
        {(hasKey || typed.trim()) && <Test name="Test" about={`the ${name} key`} what={{ target: id, ...(typed.trim() && { [`${id}ApiKey`]: typed.trim() }) }} />}
      </div>
      <label className="tick"><input type="checkbox" checked={isOffered} onChange={(e) => onOffer(e.target.checked)} />Offer its models in New run</label>
      {hasKey && isOffered && (offers.length ? (
        <details>
          <summary>Offer only some of its models <span className="mut">{count ? `${count} of ${offers.length} models offered` : `all ${offers.length} offered`}</span></summary>
          <div className="picks">
            {offers.map((m) => (
              <label key={m.id} className="tick"><input type="checkbox" checked={only.includes(m.id)} onChange={(e) => onOnly(e.target.checked ? [...only, m.id] : only.filter((x) => x !== m.id))} />{m.label}</label>
            ))}
          </div>
        </details>
      ) : <p className="fine">{isReading ? "Reading its models" : `${name} sent no list of models. Check the key and the connection.`}</p>)}
    </fieldset>
  );
}

/** Tries what is in the form now, saved or not. */
function Test({ name, about, what }: { name: string; about?: string; what: { target: string; [value: string]: string } }) {
  const [state, setState] = useState<{ busy?: boolean; ok?: boolean; said?: string }>({}), asked = JSON.stringify(what);
  useEffect(() => setState({}), [asked]); // the answer was about what was there before
  async function test() {
    if (state.busy) return;
    setState({ busy: true });
    try {
      const { ok, message, details } = await testSetting(what);
      setState({ ok, said: details ? `${message} ${details}` : message });
    } catch {
      setState({ ok: false, said: "The test did not work. Is EvalBench still running?" });
    }
  }
  return (
    <>
      <button type="button" className="btn b-line" aria-disabled={state.busy} onClick={test}>{state.busy ? "Testing" : name}{about && <span className="sr"> {about}</span>}</button>
      <span className={`tested ${state.ok ? "good" : "bad"}`} role="log">{state.said}</span>
    </>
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
            <li>Every blind vote and rating from the Arena</li>
          </ul>
          <p className="mut">Your models, questions, keys and settings stay.</p>
        </Dialog>
      )}
    </section>
  );
}
