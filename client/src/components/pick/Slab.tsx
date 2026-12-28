import type { ReactNode, RefObject } from "react";
import type { Words } from "@/lib/verdict-words";
import { Names } from "./Names";

/** The one coloured place on the page. `land` is how often a verdict arrived in this visit: each time, and only then, it rises. */
export function Slab({ children, map, live = false, land = 0 }: { children: ReactNode; map?: ReactNode; live?: boolean; land?: number }) {
  const look = ["slab", !map && "solo", live ? "live" : land > 0 && "land"].filter(Boolean).join(" ");
  return <section className={look}><div key={live ? "live" : land}>{children}</div>{map}</section>;
}

type Props = { words: Words; models: { name: string }[]; heading?: RefObject<HTMLHeadingElement>; actions: ReactNode; note?: string | null };

/** The verdict: one sentence, its reason, and one yellow action. */
export function VerdictWords({ words, models, heading, actions, note }: Props) {
  return (
    <>
      <h1 ref={heading} tabIndex={-1}><Names text={words.title} models={models} /> <em>{words.accent.replace(/^(\d+) /, "$1\u00a0")}</em></h1>
      <p className="sub"><Names text={words.reason} models={models} /></p>
      <div className="act">{actions}</div>
      {note && <p className="bigbar">{note}</p>}
    </>
  );
}

/** The same place while there is nothing to show yet. No numbers, and the page does not jump when they come. */
export function SlabWaiting() {
  return <section className="slab hold" aria-busy="true"><div><h1 tabIndex={-1}>Reading the answers</h1></div></section>;
}
