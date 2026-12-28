/** A run that is going: its progress events, one after another, turned into the sheet the page draws. */
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { isGoing, itemKey, sheetKey, useSheet } from "@/hooks/use-run";
import { ApiError, getSheet, type CellResult, type RunSheet, type SheetCell } from "@/lib/api";

export type RunEvent = {
  type: "watching" | "status" | "start" | "progress" | "done" | "keepalive" | "info" | "warning" | "error";
  status?: string;
  phase?: string;
  modelId?: number | null;
  itemId?: number | null;
  result?: CellResult | null;
  found?: string | null;
  tps?: number | null;
};
export type Asked = { modelId: number; itemId: number };

const CONNECT_AGAIN_MS = 2000;

/** Whether an answer is in, or will not come. */
export const isIn = (cell: SheetCell) => cell.result !== "none" || cell.failed;
const isFor = (cell: SheetCell, at: Asked) => cell.modelId === at.modelId && cell.itemId === at.itemId;

/** Which answer this event brings, if any. */
function landing(e: RunEvent): Asked | null {
  const finished = e.type === "progress" && (!!e.result || e.phase === "failed");
  return finished && e.modelId != null && e.itemId != null ? { modelId: e.modelId, itemId: e.itemId } : null;
}

/** The sheet after this event. An event that the sheet already contains changes nothing. */
export function withEvent(sheet: RunSheet, e: RunEvent): RunSheet {
  if (e.type === "status" && e.status) return { ...sheet, status: e.status };
  if (e.type !== "progress") return sheet;
  const phase = e.phase === "warming_up" ? "warming_up" : "running";
  const now = sheet.phase === phase ? sheet : { ...sheet, phase };
  const at = landing(e), cell = at && now.cells.find((c) => isFor(c, at));
  if (!at || !cell || isIn(cell)) return now;

  const result = e.result ?? "none", speeds = now.cells.filter((c) => c.modelId === at.modelId && c.result !== "none").length;
  const next: SheetCell = { ...cell, result, found: e.found ?? null, failed: result === "none", decidedBy: e.result ? "rule" : null };
  return {
    ...now,
    cells: now.cells.map((c) => (c === cell ? next : c)),
    models: e.tps
      ? now.models.map((m) => (m.id === at.modelId ? { ...m, tps: ((m.tps ?? 0) * speeds + e.tps!) / (speeds + 1) } : m))
      : now.models,
  };
}

/** Models are asked one after another: local ones first, in the order they were added. */
export const inAskingOrder = (sheet: RunSheet) => [...sheet.models].sort((a, b) => Number(a.cloud) - Number(b.cloud) || a.id - b.id);

/** After a refresh, what is being asked follows from what is missing. */
function nextUp(sheet: RunSheet): Asked | undefined {
  for (const { id } of inAskingOrder(sheet)) {
    const cell = sheet.cells.find((c) => c.modelId === id && !isIn(c));
    if (cell) return { modelId: cell.modelId, itemId: cell.itemId };
  }
}

/** One run, kept up to date while it goes. `round` counts how often this page saw it going. */
export function useLiveRun(runId: number) {
  const client = useQueryClient();
  const { data: sheet, error, refetch } = useSheet(runId);
  const live = !!sheet && isGoing(sheet);
  const [asked, setAsked] = useState<Asked>();
  const [lost, setLost] = useState(false);
  const [round, setRound] = useState(0);

  useEffect(() => {
    if (!live) return;
    setRound((n) => n + 1);
    client.removeQueries({ queryKey: ["run", runId, "verdict"] });
    let source: EventSource | undefined, timer: number | undefined, over = false;
    let queue = Promise.resolve();

    const read = () => client.fetchQuery({ queryKey: sheetKey(runId), queryFn: () => getSheet(runId), staleTime: 0 });
    async function take(e: RunEvent) {
      if (over) return;
      // Read the run when watching begins, when a second try has cleared the failed answers, and at the end.
      if (e.type === "watching" || e.type === "start" || e.type === "done") {
        await read();
        client.invalidateQueries({ queryKey: ["run", runId, "item"] });
        if (!over) setLost(false);
        return;
      }
      client.setQueryData<RunSheet>(sheetKey(runId), (now) => now && withEvent(now, e));
      const at = landing(e);
      if (at) client.invalidateQueries({ queryKey: itemKey(runId, at.itemId) });
      else if (e.type === "progress" && e.modelId != null && e.itemId != null) setAsked({ modelId: e.modelId, itemId: e.itemId });
    }
    function later() {
      source?.close();
      if (over) return;
      setLost(true);
      window.clearTimeout(timer);
      timer = window.setTimeout(connect, CONNECT_AGAIN_MS);
    }
    function connect() {
      const mine = source = new EventSource(`/api/eval-runs/${runId}/progress`);
      mine.onmessage = ({ data }) => {
        const event = JSON.parse(data) as RunEvent;
        if (event.type === "done") mine.close();
        // In turn: an event must wait for a sheet that is being read, which may be older than it.
        queue = queue.then(() => take(event)).catch((problem) => {
          if (!(problem instanceof ApiError && problem.status === 404)) later();
        });
      };
      // The browser connects again by itself after a lost connection, but not after an error from the server.
      mine.onerror = () => { if (mine.readyState === EventSource.CLOSED) later(); else setLost(true); };
    }
    connect();
    return () => { over = true; source?.close(); window.clearTimeout(timer); setLost(false); setAsked(undefined); };
  }, [client, runId, live]);

  const waiting = sheet && asked && sheet.cells.some((c) => isFor(c, asked) && !isIn(c));
  const begun = !!sheet && !!sheet.phase && sheet.phase !== "warming_up";
  return {
    sheet, live, error, refetch, lost, round,
    current: live ? (waiting ? asked : begun ? nextUp(sheet) : undefined) : undefined,
    completed: sheet?.cells.filter(isIn).length ?? 0,
    total: sheet?.cells.length ?? 0,
  };
}
export type LiveRun = ReturnType<typeof useLiveRun>;
