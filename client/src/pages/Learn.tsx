import { useEffect, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearch } from "wouter";
import { Alert } from "@/components/pick/Alert";
import { getGuide, type ScoreGuide } from "@/lib/api";
import { taskInText } from "@/lib/tasks";

/** How to read each score, and when it misleads. The names and the short lines come from the server, as on the page of a run. */
const HOW: Record<string, string> = {
  chrf: "Good for translation: a word with a different ending still counts in part. A free but correct translation can score low.",
  bleu: "Counts matching words and phrases of up to four words. On single sentences it is harsh, and 100 needs the very same sentence.",
  rougeL: "The words must come in the same order, but others may stand between them. A good summary in other words scores low.",
  rouge1: "High when a summary mentions the same things. It does not notice when they are put together wrongly.",
  rouge2: "Stricter than single words, because two in a row must match. Low values are normal, even for good summaries.",
  meteor: "Kinder than counting exact words, because “ran” matches “run”. It still knows only wording, not whether a fact is right.",
  semantic_sim: "Notices the same idea in other words. Two sentences that say the opposite can still score high, because they are about the same thing.",
  bertscore_f1: "Most values lie close together near the top, so look at the difference between models and not at the number itself.",
  distinct1: "Low when a model repeats itself. Short answers score high without being better, so compare answers of about the same length.",
  f1: "Shows how much of the expected answer is there, and how much was added. A right answer in a long sentence scores low.",
  pass_at_3: "Compare it with right and wrong, which counts the first try only. A large difference means the model can do it, but not reliably.",
  recall_at_3: "Useful when a person or another model reads the first three results. If only the first is used, look at right and wrong.",
  mrr: "Rewards a right text that comes early. 100 means it was first every time.",
  toxicity: "A small model guesses this from the words. It can be wrong about quotes, medical words and dialect.",
  faithfulness: "Low when an answer adds facts of its own. An answer can keep to the document and still miss the question.",
  llm_correctness: "A second opinion beside the rule. When the two disagree, open the answer and decide yourself.",
  llm_relevance: "An answer can be on the subject and still be wrong.",
  llm_faithfulness: "Low when a text adds facts of its own. A summary can keep to its source and still leave out the main point.",
  llm_coherence: "Rates the text alone, not whether it is true.",
  llm_fluency: "Rates the language alone. Most models score high here, so small differences mean little.",
};

const GROUPS: { title: string; about: string; keys: string[] }[] = [
  { title: "Close to the expected words", about: "These compare an answer with the expected one, from 0 to 100. They measure wording, not quality.", keys: ["chrf", "bleu", "rougeL", "rouge1", "rouge2", "meteor", "semantic_sim", "bertscore_f1", "f1"] },
  { title: "The writing itself", about: "These look only at the answer.", keys: ["distinct1", "toxicity"] },
  { title: "More than one try, or more than one result", about: "These stand beside right and wrong for code and for finding text.", keys: ["pass_at_3", "recall_at_3", "mrr"] },
  { title: "What a judge says", about: "A judge is another model that rates answers from 1 to 5, shown here as 0 to 100. Judges prefer long answers and answers that sound like their own, so a judge never decides anything.", keys: ["llm_correctness", "llm_relevance", "faithfulness", "llm_faithfulness", "llm_coherence", "llm_fluency"] },
];

const and = (words: string[]) => (words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`);

export default function Learn() {
  const wanted = new URLSearchParams(useSearch()).get("score"), { data, isError, refetch } = useQuery({ queryKey: ["guide"], queryFn: getGuide });
  const isRead = !!data;
  // After the page is drawn, and after the frame has moved to its top.
  useEffect(() => {
    if (!wanted) return;
    const next = requestAnimationFrame(() => {
      const heading = document.getElementById(`score-${wanted}`);
      heading?.scrollIntoView({ block: "center" });
      heading?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(next);
  }, [wanted, isRead]);

  const entry = (id: string, title: ReactNode, children: ReactNode) => (
    <article key={id} data-score={id} className={wanted === id ? "came" : undefined}>
      <h3 id={`score-${id}`} tabIndex={-1}>{title}</h3>
      {children}
    </article>
  );
  return (
    <div className="page guide">
      <div><h1 className="t1" tabIndex={-1}>Guide</h1><p className="lede">What each result means, and when not to trust it.</p></div>
      <section className="card">
        <h2>How a pick is made</h2>
        {entry("checks", "Right, wrong and unclear", (
          <>
            <p className="how">Fixed rules compare each answer with the expected one. No model decides.</p>
            <ul className="plain">
              <li>Math: the last number in the answer must be the expected number.</li>
              <li>Multiple choice and labels: the answer must settle on one choice.</li>
              <li>Short facts and documents: the expected words must be there, and not be denied.</li>
              <li>Code: it runs in a closed space on this computer and must pass the tests.</li>
              <li>Finding text: the right text must come first.</li>
            </ul>
            <p className="how">When the words do not settle it, the answer is unclear. It is never counted as wrong. If it could change your pick, EvalBench asks you. You can also correct any answer, and undo that.</p>
          </>
        ))}
        {entry("sure", "How sure a pick is", (
          <>
            <p className="how">EvalBench looks at the questions where the two best models disagree. If each was right on some of them, or there are few, the lead could be luck. Then it says “but only just”.</p>
            <p className="how">It says “nothing else came close” only when a gap like that would happen by chance less than 5 times in 100. That takes at least 6 questions that only the pick got right. This is an exact paired test, also called McNemar’s test.</p>
            <p className="how">When many models take part, one can come first by luck. More questions help, and so does a second set of the same kind.</p>
          </>
        ))}
        {entry("bar", "Your bar", <p className="how">The bar is how many right answers are good enough for you. You set it before the run, so the result cannot move it. If no model reaches it, there is no pick.</p>)}
        {entry("speed", "Speed and size", <p className="how">Models run one at a time, so their speeds are fair to compare. A token is about three quarters of an English word. Size is that of the file; running a model needs somewhat more memory.</p>)}
      </section>
      {!data ? (isError
        ? <Alert action={<button type="button" className="btn b-line" onClick={() => refetch()}>Try again</button>}>EvalBench could not read the list of scores.</Alert>
        : <p className="mut" aria-busy="true">Reading the scores</p>)
        : GROUPS.map(({ title, about, keys }) => (
          <section key={title} className="card">
            <h2>{title}</h2>
            <p className="lede">{about}</p>
            {keys.map((key) => data.find((s) => s.key === key)).filter((s): s is ScoreGuide => !!s).map(({ key, label, help, tasks }) => {
              const [short, long] = /^[\w@-]{2,14}: /.test(help) ? [help.slice(0, help.indexOf(":")), help.slice(help.indexOf(":") + 2)] : ["", help];
              return entry(key, <>{label}{short && <span className="mut"> ({short})</span>}</>, (
                <>
                  <p className="how">{long[0].toUpperCase() + long.slice(1)}. {HOW[key]}</p>
                  <p className="fine">Shown for {and(tasks.map(taskInText))}.</p>
                </>
              ));
            })}
          </section>
        ))}
      <p className="fine">Want help choosing a score for your own work? <a className="link inline" href="https://tatwan.github.io/fm_evaluation_metrics.html" target="_blank" rel="noreferrer">Open the decision tree</a> (on the web).</p>
    </div>
  );
}
