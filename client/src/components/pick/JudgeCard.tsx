/** What a judge thought of a run, why it could not say, and asking it about answers that are saved. It never decides. */
import { Fragment, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "wouter";
import { sheetKey } from "@/hooks/use-run";
import { ApiError, judgeSaved, stopJudging, type Judged, type JudgeSheet, type RunSheet } from "@/lib/api";
import { providerName } from "@/lib/providers";
import { shortName } from "@/lib/verdict-words";
import { Alert } from "./Alert";

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
/** Beside a judge's other scores, its name need not be said each time. */
const plain = (label: string) => { const words = label.replace(/^Judge: /, ""); return words[0].toUpperCase() + words.slice(1); };

export function JudgeCard({ sheet }: { sheet: RunSheet }) {
  const judge = sheet.judge, client = useQueryClient(), title = useRef<HTMLHeadingElement>(null);
  const [state, setState] = useState<{ busy?: boolean; problem?: string }>({}), [isStopping, setStopping] = useState(false);
  const isGoing = judge?.state === "going", was = useRef(isGoing);
  useEffect(() => {
    if (was.current && !isGoing) {
      client.invalidateQueries({ queryKey: ["run", sheet.runId, "item"] }); // its reasons are there now
      setStopping(false);
      if (document.activeElement === document.body) (title.current ?? document.querySelector("main"))?.focus({ preventScroll: true }); // the heading it was on is gone
    }
    was.current = isGoing;
  }, [isGoing, client, sheet.runId]);
  if (!judge || !judge.total) return null;

  async function tell(request: () => Promise<unknown>) {
    if (state.busy) return;
    setState({ busy: true });
    try {
      await request();
      setState({});
    } catch (error) {
      setState({ problem: (error instanceof ApiError && error.detail) || "The judge could not be asked. Try it again." });
    }
    await client.invalidateQueries({ queryKey: sheetKey(sheet.runId) });
    title.current?.focus({ preventScroll: true }); // the button that was used is gone
  }
  const start = () => tell(() => judgeSaved(sheet.runId)), stop = () => { if (!isStopping) { setStopping(true); tell(() => stopJudging(sheet.runId)); } };

  if (isGoing) {
    return (
      <section className="card" aria-labelledby="judge">
        <h2 id="judge" ref={title} tabIndex={-1}>The judge is reading</h2>
        <p className="mut" style={{ marginTop: 6 }}>{judge.done} of {judge.asking} scores are in. {isStopping ? "It stops after the score it is working on. Every score that is in is kept." : "You can leave this page; it goes on."}</p>
        <div className="acts"><button type="button" className="btn b-line" aria-disabled={isStopping} onClick={stop}>{isStopping ? "Stopping" : "Stop the judge"}</button></div>
        <Scores sheet={sheet} judge={judge} />
      </section>
    );
  }
  const canAsk = !judge.whyNot && judge.requests > 0;
  // Without a judge in Settings there is nothing to offer, and nothing went wrong.
  const isQuiet = judge.state === "none" && !judge.problem && !canAsk;
  if (isQuiet) return state.problem ? <Alert>{state.problem}</Alert> : null;
  const left = judge.state === "done" ? null : (
    <Alert calm={!judge.problem} action={canAsk
      ? <button type="button" className="btn b-line" aria-disabled={state.busy} onClick={start}>Judge the saved answers</button>
      : <Link className="btn b-line" href={/choose/i.test(judge.whyNot ?? "") ? "/settings/judge" : "/settings/keys"}>Fix it in Settings</Link>}>
      {judge.problem ? <b>{judge.state === "none" ? "There are no judge scores." : `The judge scored only ${judge.scored} of ${judge.total} answers.`}</b>
        : <b>{judge.state === "none" ? "This run had no judge." : `The judge scored ${judge.scored} of ${judge.total} answers.`}</b>}
      {judge.problem && ` ${judge.problem}`}
      {!canAsk && judge.whyNot && judge.whyNot !== judge.problem && ` ${judge.whyNot}`}
      {" "}{plural(judge.total, "answer")} {judge.total === 1 ? "is" : "are"} saved.
      {canAsk && ` ${judge.now} can score them now, and your models are not asked again. That takes about ${plural(judge.requests, "small request")}${judge.provider ? ` to ${providerName(judge.provider)}, and costs money` : " on this computer"}.`}
      {canAsk && judge.problem && <> You can also <Link className="link inline" href="/settings/judge">choose another judge</Link>.</>}
      {state.problem && <> <b>{state.problem}</b></>}
    </Alert>
  );
  return (
    <>
      {left}
      {judge.measures.length > 0 && (
        <section className="card" aria-labelledby="judge">
          <h2 id="judge" ref={title} tabIndex={-1}>What the judge thought</h2>
          <Scores sheet={sheet} judge={judge} />
        </section>
      )}
    </>
  );
}

function Scores({ sheet, judge }: { sheet: RunSheet; judge: JudgeSheet }) {
  if (!judge.measures.length) return null;
  return (
    <>
      <p className="mut" style={{ margin: "6px 0 12px", maxWidth: "70ch" }}>
        Averages from 1 to 5{judge.model && <>, by <span className="mono">{judge.model}</span></>}. {judge.scored === judge.total ? `Every answer was scored.` : `${judge.scored} of ${judge.total} answers have every score.`} Its reasons are beside each answer. It never decides right or wrong.
      </p>
      <div className="scorewrap" tabIndex={0} role="region" aria-label="Scores by the judge">
        <table className="sctab">
          <thead>
            <tr>
              <th scope="col"><span className="sr">Score</span></th>
              {sheet.models.map((m) => <th key={m.id} scope="col">{shortName(m.name).split(/(?<=[:/-])/).map((part, i) => <Fragment key={i}>{part}<wbr /></Fragment>)}</th>)}
            </tr>
          </thead>
          <tbody>
            {judge.measures.map(({ key, label, help, values }) => (
              <tr key={key}>
                <th scope="row"><Link className="plainlink" href={`/guide?score=${key}`}>{plain(label)}</Link><small>{help}</small></th>
                {sheet.models.map((m) => <td key={m.id}>{values[m.id] == null ? "–" : (1 + 4 * values[m.id]!).toFixed(1)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/** Beside one answer: each score, and the judge's own words for it. */
export function JudgeSaid({ judged }: { judged: Judged[] | undefined }) {
  if (!judged?.length) return null;
  const [first, ...rest] = judged.filter((j) => j.reason);
  return (
    <div className="jr" role="group" aria-label="The judge">
      <p className="ot">The judge</p>
      <ul>{judged.map((j) => <li key={j.key}>{plain(j.label)} <b>{j.score} of 5</b></li>)}</ul>
      {first && <p><b>{plain(first.label)}:</b> {first.reason}</p>}
      {rest.length > 0 && (
        <details>
          <summary>{rest.length === 1 ? "Its other reason" : `Its other ${rest.length} reasons`}</summary>
          {rest.map((j) => <p key={j.key}><b>{plain(j.label)}:</b> {j.reason}</p>)}
        </details>
      )}
    </div>
  );
}
