import { useEffect, useState } from "react";
import type { AgentEvent } from "../api";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { readTaskEvents, type TaskEventHistory } from "./taskEvents";

export function useTaskActivity(
  scope: WorkspaceScope,
  taskId: string,
  active: boolean,
  live?: TaskEventHistory,
) {
  const [history, setHistory] = useState<AgentEvent[] | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(active);
  const complete = live?.complete === true;
  const loaded = history !== null || complete;

  useEffect(() => setOpen(active), [active]);
  useEffect(() => {
    if (!open || active || loaded || scope.signal.aborted) return;
    const controller = new AbortController();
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
  }, [scope, taskId, open, active, loaded]);

  return { rows: history ?? live?.rows ?? [], loaded, error, open, setOpen };
}
