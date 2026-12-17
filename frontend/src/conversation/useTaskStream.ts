import { useEffect, useEffectEvent, useRef, useState } from "react";
import type { AgentEvent, Task } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";
import { running, type TaskEventHistory } from "./taskEvents";

const retryDelays = [750, 1500, 3000, 5000];

type Options = {
  scope: WorkspaceScope;
  latestTask: Task | undefined;
  onTask: (task: Task) => void;
  onRunning: (taskId: string) => void;
  refreshResources: () => Promise<void>;
  fail: (error: unknown) => void;
};

export function useTaskStream({
  scope,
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
  const watch = useRef<(task: Task) => void>(() => undefined);
  const forgetTerminal = useRef<(id: string) => void>(() => undefined);
  const taskId = latestTask && running(latestTask) ? latestTask.id : undefined;

  useEffect(() => {
    if (scope.signal.aborted) return;
    if (typeof EventSource === "undefined") {
      reportError(
        new Error("当前浏览器无法接收任务进度，请刷新页面查看任务状态"),
      );
      return;
    }

    const subscriptions = new Map<string, () => void>();
    const completed = new Set<string>();
    const cursors = new Map<string, number>();
    forgetTerminal.current = (id) => {
      completed.delete(id);
      cursors.delete(id);
    };
    const controller = new AbortController();
    function subscribe(task: Task) {
      const id = task.id;
      if (
        !running(task) ||
        !!task.file_confirmation ||
        !!task.session_confirmation ||
        completed.has(id) ||
        subscriptions.has(id) ||
        controller.signal.aborted
      )
        return;
      let source: EventSource | undefined;
      let retry: ReturnType<typeof setTimeout> | undefined;
      let cursor = cursors.get(id) ?? 0;
      let attempts = 0;
      let disposed = false;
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
          cursors.set(id, cursor);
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
        }
      }

      function receiveTask(task: Task) {
        updateTask(task);
        if (running(task) && !task.file_confirmation && !task.session_confirmation) return;
        dispose();
        subscriptions.delete(id);
        if (task.file_confirmation || task.session_confirmation) return;
        completed.add(id);
        setEventHistory((old) => ({
          ...old,
          [id]: { rows: old[id]?.rows ?? [], complete: true },
        }));
        reloadResources().catch((error) => {
          if (!scope.signal.aborted) reportError(error);
        });
      }

      function scheduleRetry() {
        const delay = retryDelays[attempts];
        if (delay === undefined) {
          subscriptions.delete(id);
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
        connection.onopen = () => {
          if (current()) attempts = 0;
        };
        connection.addEventListener("events", (event) => {
          if (!current()) return;
          try {
            attempts = 0;
            accept(JSON.parse(event.data) as AgentEvent[]);
          } catch {
            close();
            scheduleRetry();
          }
        });
        connection.addEventListener("task", (event) => {
          if (!current()) return;
          try {
            attempts = 0;
            receiveTask(JSON.parse(event.data) as Task);
          } catch {
            close();
            scheduleRetry();
          }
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

      subscriptions.set(id, dispose);
      connect();
    }
    watch.current = subscribe;
    // Recover only in-flight work once; there is no subscription or polling for idle workspaces.
    workspaceRequest<Task[]>(scope, "/tasks", { signal: controller.signal })
      .then((tasks) => {
        if (!controller.signal.aborted) tasks.forEach(subscribe);
      })
      .catch((error) => {
        if (!scope.signal.aborted && !controller.signal.aborted)
          reportError(error);
      });
    const disposeAll = () => {
      controller.abort();
      subscriptions.forEach((dispose) => dispose());
      subscriptions.clear();
    };
    scope.signal.addEventListener("abort", disposeAll, { once: true });
    return () => {
      scope.signal.removeEventListener("abort", disposeAll);
      disposeAll();
      watch.current = () => undefined;
      forgetTerminal.current = () => undefined;
    };
  }, [scope]);

  useEffect(() => {
    if (latestTask && taskId) watch.current(latestTask);
  }, [scope, latestTask, taskId]);

  return {
    eventHistory,
    resumeTask(task: Task) {
      forgetTerminal.current(task.id);
      setEventHistory((old) => ({
        ...old,
        [task.id]: { rows: [], complete: false },
      }));
      watch.current(task);
    },
  };
}
