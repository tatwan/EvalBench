import type { Task } from "@/lib/api";
import { CHECKS, FILE_CHECKS, TASKS } from "@/lib/tasks";

type Props = { value: Task | null; onChange: (task: Task) => void; withFiles: boolean };
const NO_CHECK = TASKS.filter((t) => !t.picks);

/** How an answer can be checked says which task the questions are for. */
export function HowChecked({ value, onChange, withFiles }: Props) {
  const scoresOnly = NO_CHECK.some((t) => t.id === value);
  return (
    <>
      <fieldset>
        <legend className="ask">How can an answer be checked?</legend>
        <div className="opts">
          {[...CHECKS, ...(withFiles ? FILE_CHECKS : [])].map(({ task, title, about }) => (
            <label key={task} className="opt">
              <input type="radio" name="how" checked={task === "none" ? scoresOnly : task === value} onChange={() => onChange(task === "none" ? "summarization" : task)} />
              <b>{title}</b><span>{about}</span>
            </label>
          ))}
        </div>
      </fieldset>
      {scoresOnly && (
        <fieldset style={{ marginTop: 14 }}>
          <legend className="ask">What are they for?</legend>
          <div className="seg2">
            {NO_CHECK.map((t) => (
              <label key={t.id}><input type="radio" name="only" checked={value === t.id} onChange={() => onChange(t.id)} />{t.name}</label>
            ))}
          </div>
        </fieldset>
      )}
    </>
  );
}
