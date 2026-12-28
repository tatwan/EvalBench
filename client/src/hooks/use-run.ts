import { useCallback } from "react";
import { keepPreviousData, useQueries, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { getItem, getSheet, getVerdict, type RunSheet, type Verdict } from "@/lib/api";

const FINISHED = ["completed", "failed", "cancelled"];
export const isGoing = (sheet: RunSheet) => !FINISHED.includes(sheet.status);

export const sheetKey = (id: number) => ["run", id, "sheet"];
export const itemKey = (id: number, itemId: number) => ["run", id, "item", itemId];
/** `round` goes up each time the run is going again, so a verdict from before that is never shown after it. */
const verdictKey = (id: number, maxGb: number | null, round: number) => ["run", id, "verdict", maxGb, round];
/** With the limit it was asked under, so the words always match the answer they are about. */
const askVerdict = async (id: number, maxGb: number | null) => ({ maxGb, verdict: await getVerdict(id, maxGb) });

export function useSheet(id: number) {
  return useQuery({ queryKey: sheetKey(id), queryFn: () => getSheet(id), staleTime: 0,
    refetchInterval: (query) => (query.state.data?.judge?.state === "going" ? 1500 : false) });
}

export function useVerdict(id: number, maxGb: number | null, round: number, enabled: boolean) {
  return useQuery({
    queryKey: verdictKey(id, maxGb, round), queryFn: () => askVerdict(id, maxGb), enabled, staleTime: 0,
    // Another size keeps the old answer in view until the new one is there. Another run does not.
    placeholderData: (before, query) => (query?.queryKey[1] === id && query.queryKey[4] === round ? keepPreviousData(before) : undefined),
  });
}

/** While a run is going there is no verdict yet, but its bar is known. */
export function useBar(id: number, enabled: boolean) {
  return useQuery({ queryKey: ["run", id, "bar"], queryFn: () => getVerdict(id, null), enabled });
}

export function useItem(id: number, itemId: number) {
  return useQuery({ queryKey: itemKey(id, itemId), queryFn: () => getItem(id, itemId), staleTime: 0 });
}

/** One question with every model's answer, also when the models come from two runs. */
export function useItemOf(sheet: RunSheet, itemId: number) {
  const runIds = Array.from(new Set(sheet.models.map((m) => m.runId)));
  return useQueries({
    queries: runIds.map((id) => ({ queryKey: itemKey(id, itemId), queryFn: () => getItem(id, itemId), staleTime: 0 })),
    combine: (all) => ({
      data: all.every((q) => q.data) && all.length
        ? { item: all[0].data!.item, answers: all.flatMap((q, i) => q.data!.answers.filter((a) => sheet.models.some((m) => m.id === a.modelId && m.runId === runIds[i]))) } : undefined,
      isError: all.some((q) => q.isError), refetch: () => all.forEach((q) => q.refetch()),
    }),
  });
}

/** Asks the server now. A question that is already on its way was asked before the latest change, so its answer is waited for and not used. */
export async function readNow<T>(client: QueryClient, queryKey: unknown[], queryFn: () => Promise<T>): Promise<T> {
  await client.getQueryCache().find({ queryKey })?.promise?.catch(() => {});
  return client.fetchQuery({ queryKey, queryFn, staleTime: 0 });
}

/** Read everything about a run again, and give back what it says now. */
export function useReadAgain(id: number, maxGb: number | null, round: number) {
  const client = useQueryClient();
  return useCallback(async (): Promise<{ sheet: RunSheet; verdict: Verdict }> => {
    const [sheet, { verdict }] = await Promise.all([
      readNow(client, sheetKey(id), () => getSheet(id)),
      readNow(client, verdictKey(id, maxGb, round), () => askVerdict(id, maxGb)),
      client.invalidateQueries({ queryKey: ["run", id, "item"] }),
    ]);
    client.removeQueries({ queryKey: ["run", id, "verdict"], type: "inactive" });
    return { sheet, verdict };
  }, [client, id, maxGb, round]);
}
