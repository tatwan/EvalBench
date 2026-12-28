import { useState, type RefObject } from "react";
import { useItemOf } from "@/hooks/use-run";
import type { ItemAnswer, RunSheet, SheetModel } from "@/lib/api";
import { isIn, type Asked } from "@/lib/live-run";
import { shortName, shortSpeed, sizeWords } from "@/lib/verdict-words";
import { Alert } from "./Alert";
import { Icon } from "./Icon";
import { JudgeSaid } from "./JudgeCard";

const ACROSS = 3;       // models that fit next to each other
const LONG = 260;       // characters; a longer question scrolls in its own box

type Props = {
  sheet: RunSheet; noun: string; itemId: number; onChoose: (itemId: number) => void; heading: RefObject<HTMLHeadingElement>;
  live: boolean; current?: Asked;
};

/** A question in a list: without the instruction that all of them share. */
const inList = (question: string) => question.replace(/^Q: /, "").replace(/^Translate to \w+: /, "").replace(/^Summari[sz]e this [^.]*\.\s+/, "");
const words = (text: string) => text.trim().split(/\s+/).filter(Boolean).length;
const capital = (word: string) => word[0].toUpperCase() + word.slice(1);

/** One question with what each model said, next to each other. */
export function SideBySide({ sheet, noun, itemId, onChoose, heading, live, current }: Props) {
  const { items, models } = sheet, at = items.findIndex((i) => i.id === itemId);
  const [shown, setShown] = useState<number[]>(() => {
    const lead = sheet.lead?.values;
    const best = lead ? [...models].sort((a, b) => (lead[b.id] ?? -1) - (lead[a.id] ?? -1)) : models;
    return (models.length > ACROSS ? best : models).slice(0, ACROSS).map((m) => m.id);
  });
  const step = (by: number) => onChoose(items[(at + by + items.length) % items.length].id);
  const inFor = (id: number) => sheet.cells.filter((c) => c.itemId === id && isIn(c)).length;

  /** A model that is in another column already changes places with this one. */
  function swap(column: number, modelId: number) {
    setShown((was) => was.map((id, i) => (i === column ? modelId : id === modelId ? was[column] : id)));
  }

  return (
    <section className="card" aria-labelledby="side-by-side">
      <div className="head">
        <h2 id="side-by-side" ref={heading} tabIndex={-1}>Side by side</h2>
        <span className="mut" style={{ fontSize: 14 }}>{capital(noun)} {at + 1} of {items.length}</span>
      </div>
      <div className="step" style={{ marginBottom: 16 }}>
        <button type="button" className="btn b-line" aria-label={`Previous ${noun}`} onClick={() => step(-1)}><Icon name="before" /></button>
        <select className="field" aria-label={`Choose a ${noun}`.replace("a article", "an article")} value={itemId} onChange={(e) => onChoose(Number(e.target.value))}>
          {items.map((item, i) => <option key={item.id} value={item.id}>{i + 1}. {inList(item.question).slice(0, 60)}</option>)}
        </select>
        <button type="button" className="btn b-line" aria-label={`Next ${noun}`} onClick={() => step(1)}><Icon name="after" /></button>
      </div>
      {models.length > ACROSS && (
        <fieldset className="across">
          <legend>Three of {models.length} models at a time</legend>
          {shown.map((id, column) => (
            <select key={column} className="field" aria-label={`Model in place ${column + 1}`} value={id} onChange={(e) => swap(column, Number(e.target.value))}>
              {models.map((m) => <option key={m.id} value={m.id}>{shortName(m.name)}</option>)}
            </select>
          ))}
        </fieldset>
      )}
      <div className="reader">
        <nav className="pickq" aria-label={`Every ${noun}`}>
          {items.map((item, i) => (
            <button key={item.id} type="button" aria-current={item.id === itemId || undefined} onClick={() => onChoose(item.id)}>
              <span>{i + 1}</span>
              <span>{inList(item.question)}</span>
              {live && <small>{inFor(item.id)} of {models.length} in</small>}
            </button>
          ))}
        </nav>
        <Reading key={itemId} sheet={sheet} noun={noun} itemId={itemId} live={live} current={current} shown={shown.map((id) => models.find((m) => m.id === id)!)} />
      </div>
    </section>
  );
}

function Reading({ sheet, noun, itemId, shown, live, current }: {
  sheet: RunSheet; noun: string; itemId: number; shown: SheetModel[]; live: boolean; current?: Asked;
}) {
  const { data, isError, refetch } = useItemOf(sheet, itemId);
  if (isError && !data) {
    return <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read these answers.</Alert>;
  }
  if (!data) return <p className="mut settling">Reading the answers</p>;
  const { item, answers } = data, question = item.question.replace(/^Q: /, ""), long = question.length > LONG;
  const number = sheet.items.findIndex((i) => i.id === itemId) + 1;
  return (
    <div style={{ minWidth: 0 }}>
      <h3 className="sr">{capital(noun)} {number}</h3>
      {item.context && (
        <>
          <p className="ot" style={{ marginTop: 0 }}>{sheet.evidenceReason === "never_shown" ? "The document they should have seen" : "The document they were given"}</p>
          <div className="mut out" style={{ marginBottom: 14 }} tabIndex={0} role="region" aria-label="The document">{item.context}</div>
        </>
      )}
      <p className={`big-q${long ? " long-q" : ""}`} {...(long && { tabIndex: 0, role: "region", "aria-label": `The ${noun}` })}>{question}</p>
      <div className="exp"><span>Expected</span><p>{item.expected}</p></div>
      <div className="two">
        {shown.map((model) => {
          const answer = answers.find((a) => a.modelId === model.id);
          const asked = current?.modelId === model.id && current.itemId === itemId;
          return <Said key={model.id} model={model} answer={answer} waits={live && (!answer || answer.status === "missing") ? (asked ? "now" : "later") : null} />;
        })}
      </div>
    </div>
  );
}

function Said({ model, answer, waits }: { model: SheetModel; answer: ItemAnswer | undefined; waits: "now" | "later" | null }) {
  const name = shortName(model.name), about = [model.sizeGb ? sizeWords(model.sizeGb) : model.cloud ? "cloud" : null, shortSpeed(model)].filter(Boolean).join(", ");
  const given = !!answer && (answer.status === "answered" || answer.status === "cut_off"), count = given ? words(answer.text) : 0;
  return (
    <div>
      <h3>{name}{given && answer.score !== null && <span>{Math.round(answer.score * 100)} of 100</span>}</h3>
      <p className="meta">{about}{about && given && ". "}{given && `This answer: ${count} word${count === 1 ? "" : "s"}`}</p>
      {given ? (
        <div className="out" tabIndex={0} role="region" aria-label={`Answer from ${name}`}>{answer.text || <span className="mut">It gave an empty answer.</span>}</div>
      ) : (
        <p className="mut">{waits === "now" ? "It is answering now." : waits ? "Not asked yet." : answer?.status === "failed" ? "The model could not answer this." : "The run ended before the model reached this."}</p>
      )}
      <JudgeSaid judged={answer?.judged} />
      {answer?.cutShort && <p className="fine" style={{ marginTop: 8 }}>Old runs kept only the start of long answers.</p>}
      {answer?.status === "cut_off" && <p className="fine" style={{ marginTop: 8 }}>It ran out of room, so its answer stops early.</p>}
    </div>
  );
}
