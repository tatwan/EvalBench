import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { DATASETS, datasetKey } from "@/hooks/use-library";
import { ApiError, setTask as saveTask, type Dataset, type Task } from "@/lib/api";
import { HowChecked } from "./HowChecked";

/** A set from before version 2 does not say what it tests. It is asked once, and kept. */
export function SayTask({ set, onSaved }: { set: Dataset; onSaved: (task: Task) => void }) {
  const client = useQueryClient();
  const [task, setTask] = useState<Task | null>(null), [problem, setProblem] = useState("");
  async function save() {
    if (!task) return;
    setProblem("");
    try {
      await saveTask(set.id, task);
      await Promise.all([DATASETS, datasetKey(set.id)].map((queryKey) => client.invalidateQueries({ queryKey })));
      onSaved(task);
    } catch (error) {
      setProblem((error instanceof ApiError && error.detail) || "That was not saved. Try it again.");
    }
  }
  return (
    <div style={{ margin: "20px 0" }}>
      <HowChecked value={task} onChange={setTask} withFiles />
      <div className="acts"><button type="button" className="btn b-line" disabled={!task} onClick={save}>Save how they are checked</button></div>
      <p className="warn" role="alert" style={{ marginTop: 8 }}>{problem}</p>
    </div>
  );
}
