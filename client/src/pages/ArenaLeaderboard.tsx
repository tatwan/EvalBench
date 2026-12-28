import { useQuery } from "@tanstack/react-query";
import { Link } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { Way } from "@/components/pick/RunParts";
import { getRanking } from "@/lib/api";
import { sizeWords, shortName } from "@/lib/verdict-words";
import { RANKING } from "./Arena";

const FEW = 10; // with fewer votes a rating still jumps around

export default function ArenaLeaderboard() {
  const { data, isError, refetch } = useQuery({ queryKey: RANKING, queryFn: getRanking, staleTime: 0 });
  return (
    <div className="page">
      <Way to="/arena" name="Blind vote" here="Ranking" />
      <div className="top">
        <div><h1 className="t1" tabIndex={-1}>Ranking</h1><p className="lede">From your blind votes only. It says what you like to read, not which answers are right.</p></div>
        <Link className="btn b-brand" href="/arena">Vote again</Link>
      </div>
      {!data ? (isError
        ? <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read the ranking. Your votes are still saved.</Alert>
        : <p className="mut" aria-busy="true">Reading your votes</p>)
        : !data.length ? <section className="card"><h2>No votes yet</h2><p className="lede">After your first blind vote, the models are ranked here.</p></section> : (
          <section className="card">
            <div className="scorewrap" tabIndex={0} role="region" aria-label="Ranking">
              <table className="sctab">
                <thead><tr><th scope="col" style={{ fontFamily: "var(--body)" }}>Model</th><th scope="col" style={{ fontFamily: "var(--body)" }}>Rating</th><th scope="col" style={{ fontFamily: "var(--body)" }}>Votes</th></tr></thead>
                <tbody>
                  {data.map(({ model, rating }, i) => (
                    <tr key={model.id}>
                      <th scope="row"><span className="mut">{i + 1}.</span> <span className="mono" style={{ overflowWrap: "anywhere" }}>{shortName(model.name)}</span><small>{model.family === "cloud" ? "Cloud" : model.sizeGb ? sizeWords(model.sizeGb) : ""}</small></th>
                      <td>{rating.rating}</td>
                      <td>{rating.gamesPlayed}{rating.gamesPlayed < FEW && <small>too few to trust</small>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="fine" style={{ marginTop: 12 }}>Everyone starts at 1200. A win adds points and a loss takes them away, more so when it was not expected. This is an Elo rating, as in chess.</p>
          </section>
        )}
    </div>
  );
}
