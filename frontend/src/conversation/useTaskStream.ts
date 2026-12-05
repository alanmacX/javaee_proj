import { useEffect, useEffectEvent, useState } from "react";
import type { AgentEvent, Task } from "../api";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { running, type TaskEventHistory } from "./taskEvents";

const retryDelays = [750, 1500, 3000, 5000];

type Options = {
  scope: WorkspaceScope;
  conversationId: string;
  latestTask: Task | undefined;
  onTask: (task: Task) => void;
  onRunning: (taskId: string) => void;
  refreshResources: () => Promise<void>;
  fail: (error: unknown) => void;
};

export function useTaskStream({
  scope,
  conversationId,
  latestTask,
  onTask,
  onRunning,
  refreshResources,
  fail,
}: Options) {
  const [eventHistory, setEventHistory] = useState<
    Record<string, TaskEventHistory>
  >({});
  const updateTask = useEffectEvent(onTask);
  const markRunning = useEffectEvent(onRunning);
  const reloadResources = useEffectEvent(refreshResources);
  const reportError = useEffectEvent(fail);
  const taskId = latestTask && running(latestTask) ? latestTask.id : undefined;

  useEffect(() => {
    if (!taskId || !conversationId || scope.signal.aborted) return;
    if (typeof EventSource === "undefined") {
      reportError(
        new Error("当前浏览器无法接收任务进度，请刷新页面查看任务状态"),
      );
      return;
    }

    const id = taskId;
    let source: EventSource | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let cursor = 0;
    let attempts = 0;
    let disposed = false;
    let changedResources = false;
    const alive = () => !disposed && !scope.signal.aborted;

    function close() {
      source?.close();
      source = undefined;
      clearTimeout(retry);
    }

    function accept(rows: AgentEvent[]) {
      const fresh: AgentEvent[] = [];
      for (const row of rows) {
        if (row.seq <= cursor) continue;
        cursor = row.seq;
        fresh.push(row);
      }
      if (!fresh.length) return;
      setEventHistory((old) => ({
        ...old,
        [id]: {
          rows: [...(old[id]?.rows ?? []), ...fresh],
          complete: false,
        },
      }));
      for (const event of fresh) {
        if (event.kind === "status" && event.payload.status === "running")
          markRunning(id);
        if (
          event.kind === "tool_end" &&
          (event.payload.name === "remember_user_fact" ||
            event.payload.name === "save_extraction")
        )
          changedResources = true;
      }
    }

    function receiveTask(task: Task) {
      updateTask(task);
      if (running(task)) return;
      close();
      setEventHistory((old) => ({
        ...old,
        [id]: { rows: old[id]?.rows ?? [], complete: true },
      }));
      if (changedResources)
        reloadResources().catch((error) => {
          if (!scope.signal.aborted) reportError(error);
        });
    }

    function scheduleRetry() {
      const delay = retryDelays[attempts];
      if (delay === undefined) {
        reportError(new Error("任务进度连接已中断，请刷新页面查看任务状态"));
        return;
      }
      attempts += 1;
      retry = setTimeout(connect, delay);
    }

    function connect() {
      if (!alive()) return;
      const connection = new EventSource(
        `${scope.base}/tasks/${id}/stream?after=${cursor}`,
      );
      source = connection;
      const current = () => alive() && source === connection;
      connection.addEventListener("events", (event) => {
        if (current()) accept(JSON.parse(event.data) as AgentEvent[]);
      });
      connection.addEventListener("task", (event) => {
        if (current()) receiveTask(JSON.parse(event.data) as Task);
      });
      connection.addEventListener("done", () => {
        if (!current()) return;
        close();
        scheduleRetry();
      });
      connection.onerror = () => {
        if (!current()) return;
        close();
        scheduleRetry();
      };
    }

    function dispose() {
      disposed = true;
      close();
    }

    scope.signal.addEventListener("abort", dispose, { once: true });
    connect();
    return () => {
      scope.signal.removeEventListener("abort", dispose);
      dispose();
    };
  }, [scope, conversationId, taskId]);

  return { eventHistory, resetEvents: () => setEventHistory({}) };
}
