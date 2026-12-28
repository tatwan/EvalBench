/** Models, questions and past runs: what every page outside a run reads. */
import { useQuery } from "@tanstack/react-query";
import { getCompanies, getDataset, getDatasets, getFacts, getModels, getOllamaStatus, getSummaries } from "@/lib/api";
import { isOver } from "@/lib/past-runs";

export const MODELS = ["/api/models"], DATASETS = ["/api/datasets"], SUMMARIES = ["summaries"];
export const SETTINGS = ["/api/settings"], COMPANIES = ["companies"], FACTS = ["new-run-facts"], JUDGE_CHECK = ["judge-check"];
export const datasetKey = (id: number) => ["dataset", id];

export const useAllModels = () => useQuery({ queryKey: MODELS, queryFn: getModels, staleTime: 0 });
/** Whether Ollama is off. A list without any local model does not say so itself, so then it is asked. Undefined: not known yet. */
export function useOllamaOff(): boolean | undefined {
  // The page has just read the list; reading it again here could change it under someone's pointer.
  const { data, dataUpdatedAt } = useQuery({ queryKey: MODELS, queryFn: getModels, staleTime: 0, refetchOnMount: false }), local = data?.filter((m) => m.family !== "cloud");
  const status = useQuery({ queryKey: ["ollama-status", dataUpdatedAt], queryFn: getOllamaStatus, enabled: local?.length === 0, staleTime: 0 });
  if (local?.length) return local.some((m) => m.isInstalled === null);
  return status.data ? !status.data.running : status.isError ? false : undefined;
}
export const useAllDatasets = () => useQuery({ queryKey: DATASETS, queryFn: getDatasets, staleTime: 0 });
export const useOneDataset = (id: number) => useQuery({ queryKey: datasetKey(id), queryFn: () => getDataset(id), staleTime: 0 });
/** Every company with the state of its key and its models. Reading it lets the server renew lists that are old. */
export const useCompanies = () => useQuery({ queryKey: COMPANIES, queryFn: getCompanies, staleTime: 5 * 60_000 });
export const useFacts = () => useQuery({ queryKey: FACTS, queryFn: getFacts, staleTime: 0 });

/** Every run in short, newest first. While one is going, they are read again, so its result shows up by itself. */
export function useSummaries() {
  return useQuery({
    queryKey: SUMMARIES, queryFn: getSummaries, staleTime: 0,
    refetchInterval: (query) => (query.state.data?.some((run) => !isOver(run)) ? 4000 : false),
  });
}
