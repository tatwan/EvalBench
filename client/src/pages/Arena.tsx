import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { OllamaOff } from "@/components/pick/Ollama";
import { Markdown } from "@/components/pick/Markdown";
import { MODELS, useOllamaOff } from "@/hooks/use-library";
import { ApiError, getArenaModels, getPair, vote, type Pair, type Winner } from "@/lib/api";
import { shortName } from "@/lib/verdict-words";

export const RANKING = ["arena", "ranking"];
type State = { at: "setup" | "asking" } | { at: "voting" | "failed"; pair: Pair } | { at: "voted"; pair: Pair; winner: Winner };

/** Two models, one question, and no names until you have chosen. */
export default function Arena() {
  const client = useQueryClient(), models = useQuery({ queryKey: ["arena", "models"], queryFn: getArenaModels, staleTime: 0 });
  const isOff = useOllamaOff();
  const [question, setQuestion] = useState(""), [choosing, setChoosing] = useState(false), [ids, setIds] = useState<[number, number]>([0, 0]);
  const [state, setState] = useState<State>({ at: "setup" }), [problem, setProblem] = useState(""), [saving, setSaving] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null), asking = useRef<AbortController>();
  useEffect(() => () => asking.current?.abort(), []);
  const at = state.at;
  useEffect(() => { if (at !== "setup") heading.current?.focus(); }, [at]);

  const list = [...models.data ?? []].sort((a, b) => a.name.localeCompare(b.name)), ready = !choosing || (ids[0] > 0 && ids[1] > 0 && ids[0] !== ids[1]);

  async function begin(e?: FormEvent) {
    e?.preventDefault();
    if (!ready) return setProblem("Choose two different models.");
    setProblem("");
    const stop = asking.current = new AbortController();
    setState({ at: "asking" });
    try {
      const pair = await getPair(question, choosing ? ids : null, stop.signal);
      setState({ at: pair.problemA || pair.problemB ? "failed" : "voting", pair });
    } catch (error) {
      if (stop.signal.aborted) return;
      setState({ at: "setup" });
      setProblem((error instanceof ApiError && error.detail) || "EvalBench got no answers. Try it again.");
    }
  }
  function cancel() {
    asking.current?.abort();
    setState({ at: "setup" });
  }
  async function choose(pair: Pair, winner: Winner) {
    if (saving) return;
    setSaving(true);
    setProblem("");
    try {
      await vote(pair, winner);
      client.invalidateQueries({ queryKey: RANKING });
      client.invalidateQueries({ queryKey: MODELS });
      setState({ at: "voted", pair, winner });
    } catch {
      setProblem("Your vote was not saved. Try it again.");
    }
    setSaving(false);
  }
  const change = <button type="button" className="btn b-line" onClick={() => { setState({ at: "setup" }); setProblem(""); }}>Change the question or models</button>;
  const next = <button type="button" className="btn b-brand" onClick={() => begin()}>Another pair</button>;

  return (
    <div className="page">
      <div className="top">
        <div><h1 className="t1" tabIndex={-1}>Blind vote</h1><p className="lede">Two models answer the same question. You choose the better answer before you see who wrote it.</p></div>
        <Link className="btn b-line" href="/arena/leaderboard">See the ranking</Link>
      </div>

      {at === "setup" && isOff && <OllamaOff />}
      {at === "setup" && (models.data && list.length < 2 ? !isOff && (
        <section className="card">
          <h2>Not enough models</h2>
          <p className="lede">A blind vote needs two models that write answers. {list.length ? "There is only one." : "There are none now."}</p>
          <div className="acts"><Link className="btn b-brand" href="/models">See your models</Link></div>
        </section>
      ) : (
        <form className="card" onSubmit={begin}>
          <label className="l" htmlFor="question">Your question</label>
          <input id="question" className="field" value={question} maxLength={2000} placeholder="Leave it empty, and EvalBench asks one of its own" onChange={(e) => setQuestion(e.target.value)} />
          <fieldset style={{ marginTop: 18 }}>
            <legend className="ask">Which models?</legend>
            <div className="seg2">
              <label><input type="radio" name="pair" checked={!choosing} onChange={() => setChoosing(false)} />Any two</label>
              <label><input type="radio" name="pair" checked={choosing} onChange={() => setChoosing(true)} />Two that I choose</label>
            </div>
          </fieldset>
          {choosing && (
            <div className="versus" style={{ marginTop: 16 }}>
              {(["First model", "Second model"] as const).map((name, i) => (
                <label key={name} className="l">{name}
                  <select className="field" value={ids[i]} onChange={(e) => setIds(i ? [ids[0], Number(e.target.value)] : [Number(e.target.value), ids[1]])}>
                    <option value={0}>Choose a model</option>
                    {list.map((m) => <option key={m.id} value={m.id} disabled={m.id === ids[1 - i]}>{shortName(m.name)}{m.family === "cloud" ? " (cloud, may cost money)" : ""}</option>)}
                  </select>
                </label>
              ))}
            </div>
          )}
          {!choosing && list.some((m) => m.family === "cloud") && <p className="fine" style={{ marginTop: 12 }}>One of the two can be a cloud model. That sends it the question and may cost money.</p>}
          <div className="acts"><button className="btn b-brand">Get two answers</button></div>
          <p className="warn" role="alert" style={{ marginTop: 10 }}>{problem}</p>
        </form>
      ))}

      {at === "asking" && (
        <section className="card" aria-busy="true">
          <h2 ref={heading} tabIndex={-1}>Two models are answering</h2>
          <p className="lede">This can take a minute. Nothing is saved until you vote.</p>
          <div className="acts"><button type="button" className="btn b-line" onClick={cancel}>Stop waiting</button></div>
        </section>
      )}

      {"pair" in state && (
        <>
          <section className="card">
            <p className="ot" style={{ marginTop: 0 }}>The question</p>
            <p className="big-q">{state.pair.prompt}</p>
          </section>
          {state.at === "failed" ? <Failed pair={state.pair} heading={heading} actions={<>{next}{change}</>} /> : (
            <>
              <div className="duel">
                {(["A", "B"] as const).map((side) => {
                  const won = state.at === "voted" && state.winner === (side === "A" ? "model_a" : "model_b"), model = side === "A" ? state.pair.modelA : state.pair.modelB;
                  return (
                    <section key={side} className={`card${won ? " won" : ""}`} aria-label={`Answer ${side}`}>
                      <h3>{side}{state.at === "voted" && <>: <span className="mono">{shortName(model.name)}</span></>}</h3>
                      <div className="out said-by" tabIndex={0} role="region" aria-label={`Words of ${side}`}><Markdown text={side === "A" ? state.pair.outputA : state.pair.outputB} /></div>
                    </section>
                  );
                })}
              </div>
              <section className="card">
                {state.at === "voting" ? (
                  <>
                    <h2 ref={heading} tabIndex={-1}>Which answer is better?</h2>
                    <div className="votes">
                      {([["model_a", "A is better"], ["model_b", "B is better"], ["tie", "Neither"]] as const).map(([winner, words]) => (
                        <button key={winner} type="button" className={`btn ${winner === "tie" ? "b-line" : "b-brand"}`} aria-disabled={saving} onClick={() => choose(state.pair, winner)}>{words}</button>
                      ))}
                    </div>
                    <p className="warn" role="alert" style={{ marginTop: 10 }}>{problem}</p>
                  </>
                ) : (
                  <>
                    <h2 ref={heading} tabIndex={-1}>{state.at === "voted" && chosenWords(state)}</h2>
                    <p className="lede">Your vote counts in the ranking. It never changes your pick for a task.</p>
                    <div className="acts">{next}{change}</div>
                  </>
                )}
              </section>
            </>
          )}
        </>
      )}
    </div>
  );
}

function chosenWords({ pair, winner }: { pair: Pair; winner: Winner }) {
  const a = <span className="mono">{shortName(pair.modelA.name)}</span>, b = <span className="mono">{shortName(pair.modelB.name)}</span>;
  if (winner === "tie") return <>You chose neither {a} nor {b}</>;
  return winner === "model_a" ? <>You chose {a} over {b}</> : <>You chose {b} over {a}</>;
}

/** No vote is asked for, so the names can be told. */
function Failed({ pair, heading, actions }: { pair: Pair; heading: React.RefObject<HTMLHeadingElement>; actions: React.ReactNode }) {
  const names = [pair.problemA && pair.modelA, pair.problemB && pair.modelB].filter((m) => !!m).map((m) => shortName((m as Pair["modelA"]).name));
  return (
    <section className="card">
      <h2 ref={heading} tabIndex={-1}>No vote this time</h2>
      <div style={{ marginTop: 12 }}><Alert>{names.join(" and ")} did not answer, so there is nothing to vote on.</Alert></div>
      <p className="mut" style={{ marginTop: 10, overflowWrap: "anywhere" }}>{pair.problemA ?? pair.problemB}</p>
      <div className="acts">{actions}</div>
    </section>
  );
}
