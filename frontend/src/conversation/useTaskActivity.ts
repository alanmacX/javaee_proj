import { useEffect, useState } from "react";
import type { AgentEvent } from "../api";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { readTaskEvents, type TaskEventHistory } from "./taskEvents";

export function useTaskActivity(
  scope: WorkspaceScope,
  taskId: string,
  active: boolean,
  live?: TaskEventHistory,
  taskStatus?: string,
) {
  const [history, setHistory] = useState<AgentEvent[] | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const loaded = history !== null;

  useEffect(() => {
    if (!active) setOpen(false);
    else setHistory(null);
  }, [active, taskStatus]);
  useEffect(() => {
    if (!open || active || scope.signal.aborted) return;
    const controller = new AbortController();
    setHistory(null);
    setError("");
    readTaskEvents(scope, taskId, 0, controller.signal)
      .then((rows) => {
        if (!controller.signal.aborted && !scope.signal.aborted)
          setHistory(rows);
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && !scope.signal.aborted) {
          setError(error instanceof Error ? error.message : "无法加载执行记录");
        }
      });
    return () => controller.abort();
  }, [scope, taskId, open, active, attempt, taskStatus]);

  const merged = new Map((live?.rows ?? []).map((event) => [event.seq, event]));
  for (const event of history ?? []) merged.set(event.seq, event);
  return {
    rows: [...merged.values()].sort((a, b) => a.seq - b.seq),
    loaded,
    error,
    open,
    setOpen,
    retry: () => {
      setHistory(null);
      setAttempt((value) => value + 1);
    },
  };
}
