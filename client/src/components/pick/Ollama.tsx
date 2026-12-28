/** What to say when there is no model to work with: Ollama is off, or it has none. */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { MODELS } from "@/hooks/use-library";
import { ApiError, lookAgain, startOllama } from "@/lib/api";
import { Alert } from "./Alert";
import { Command } from "./Command";

export function OllamaOff({ more }: { more?: string }) {
  const client = useQueryClient();
  const [state, setState] = useState<{ busy: boolean; problem?: string }>({ busy: false });

  async function start() {
    if (state.busy) return;
    setState({ busy: true });
    try {
      const { running, message } = await startOllama();
      if (running) {
        await client.fetchQuery({ queryKey: MODELS, queryFn: lookAgain, staleTime: 0 });
        client.invalidateQueries({ queryKey: ["arena"] });
      }
      setState({ busy: false, problem: running ? undefined : message });
    } catch (error) {
      setState({ busy: false, problem: (error instanceof ApiError && error.detail) || "Ollama did not start. Open it yourself, then look again." });
    }
  }
  return (
    <Alert action={<button type="button" className="btn b-line" aria-disabled={state.busy} onClick={start}>{state.busy ? "Starting" : "Start Ollama"}</button>}>
      <b>Ollama is not running.</b> EvalBench cannot see which models are on this computer, or test them.{more && ` ${more}`}
      {state.problem && <><br />{state.problem}</>}
    </Alert>
  );
}

/** `finding`: the task needs a model that finds text, and those are not the ones that write. */
export function NoModels({ onLook, finding = false }: { onLook: () => void; finding?: boolean }) {
  return (
    <>
      <h2>{finding ? "No model here finds text yet" : "No models on this computer yet"}</h2>
      <p className="mut" style={{ margin: "8px 0 0", maxWidth: "60ch" }}>
        {finding ? "Finding text needs a model made for it. " : "Ollama is running, but it has no models. "}
        Download one in a terminal, then come back. This one is small and quick to try:
      </p>
      <div style={{ maxWidth: 460 }}><Command text={`ollama pull ${finding ? "all-minilm" : "qwen3:1.7b"}`} /></div>
      <div className="acts">
        <button type="button" className="btn b-brand" onClick={onLook}>Look again</button>
        <a className="btn b-line" href="https://ollama.com/library" target="_blank" rel="noreferrer">Browse models at ollama.com</a>
      </div>
    </>
  );
}
