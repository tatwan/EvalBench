import { Fragment } from "react";
import { Link } from "wouter";
import type { RunSheet } from "@/lib/api";
import { shortName } from "@/lib/verdict-words";

export function ScoreTable({ sheet }: { sheet: RunSheet }) {
  const many = sheet.measures.length > 1;
  return (
    <section className="card" aria-labelledby="scores">
      <h2 id="scores">Every score</h2>
      <p className="mut" style={{ margin: "4px 0 12px", maxWidth: "70ch" }}>
        {many ? "Averages" : "An average"}, from 0 to 100. {sheet.lead ? `${many ? "They compare" : "It compares"} wording, not quality.` : `${many ? "They describe" : "It describes"} the writing, not its quality.`}
      </p>
      <div className="scorewrap" tabIndex={0} role="region" aria-label="Table of scores">
        <table className="sctab">
          <thead>
            <tr>
              <th scope="col"><span className="sr">Score</span></th>
              {/* A long name may break after its hyphens and colon. */}
              {sheet.models.map((m) => <th key={m.id} scope="col">{shortName(m.name).split(/(?<=[:/-])/).map((part, i) => <Fragment key={i}>{part}<wbr /></Fragment>)}</th>)}
            </tr>
          </thead>
          <tbody>
            {sheet.measures.map(({ key, label, help, values }) => (
              <tr key={key}>
                <th scope="row"><Link className="plainlink" href={`/guide?score=${key}`}>{label}</Link><small>{help}</small></th>
                {sheet.models.map((m) => <td key={m.id}>{values[m.id] == null ? "–" : Math.round(values[m.id]! * 100)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
