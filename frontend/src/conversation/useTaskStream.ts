import { useEffect, useEffectEvent, useState } from "react";
import type { AgentEvent, Conversation, Task } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";
import { readTaskEvents, running, type TaskEventHistory } from "./taskEvents";

type Options = {
  scope: WorkspaceScope;
  conversationId: string;
  latestTask: Task | undefined;
  onTask: (task: Task) => void;
  onRunning: (taskId: string) => void;
  onTitle: (title: Pick<Conversation, "id" | "title">) => void;
  refreshResources: () => Promise<void>;
  fail: (error: unknown) => void;
};

export function useTaskStream({
  scope,
  conversationId,
  latestTask,
  onTask,
  onRunning,
  onTitle,
  refreshResources,
  fail,
}: Options) {
  const [eventHistory, setEventHistory] = useState<
    Record<string, TaskEventHistory>
  >({});
  const isInitiallyRunning = useEffectEvent(
    () => !!latestTask && running(latestTask),
  );
  const updateTask = useEffectEvent(onTask);
  const markRunning = useEffectEvent(onRunning);
  const updateTitle = useEffectEvent(onTitle);
  const reloadResources = useEffectEvent(refreshResources);
  const reportError = useEffectEvent(fail);
  const taskId = latestTask?.id;

  useEffect(() => {
    if (
      !taskId ||
      !conversationId ||
      !isInitiallyRunning() ||
      scope.signal.aborted
    )
      return;
    const id = taskId;
    const controller = new AbortController();
    const path = `/tasks/${id}`;
    let source: EventSource | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let finish: ReturnType<typeof setTimeout> | undefined;
    let cursor = 0;
    let failures = 0;
    let terminal = false;
    let reconnectedAfterTerminal = false;
    let changedResources = false;
    const alive = () => !controller.signal.aborted && !scope.signal.aborted;

    function close() {
      source?.close();
      source = undefined;
      clearTimeout(retry);
      clearTimeout(finish);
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
          complete: terminal,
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
      if (running(task) || terminal) return;
      terminal = true;
      clearTimeout(retry);
      setEventHistory((old) => ({
        ...old,
        [id]: { rows: old[id]?.rows ?? [], complete: true },
      }));
      if (changedResources)
        reloadResources().catch((error) => {
          if (alive()) reportError(error);
        });
      // The stream may still deliver a generated title before its done event.
      finish = setTimeout(close, 12000);
    }

    function scheduleRetry() {
      if (!alive() || terminal) return;
      const delay = Math.min(750 * 2 ** failures, 5000);
      failures = Math.min(failures + 1, 4);
      retry = setTimeout(poll, delay);
    }

    async function poll() {
      if (!alive() || terminal) return;
      try {
        const options = { signal: controller.signal };
        const task = await workspaceRequest<Task>(scope, path, options);
        const rows = await readTaskEvents(scope, id, cursor, controller.signal);
        if (!alive()) return;
        accept(rows);
        receiveTask(task);
        if (typeof EventSource !== "undefined") {
          // A recovered terminal task gets at most one final stream for its title.
          connect();
        } else {
          scheduleRetry();
        }
      } catch {
        scheduleRetry();
      }
    }

    function connect() {
      if (!alive()) return;
      if (terminal) {
        if (reconnectedAfterTerminal) return;
        reconnectedAfterTerminal = true;
        clearTimeout(finish);
        finish = setTimeout(close, 12000);
      }
      const connection = new EventSource(
        `${scope.base}${path}/stream?after=${cursor}`,
      );
      source = connection;
      const current = () => alive() && source === connection;
      connection.onopen = () => {
        if (current()) failures = 0;
      };
      connection.addEventListener("events", (event) => {
        if (current()) accept(JSON.parse(event.data) as AgentEvent[]);
      });
      connection.addEventListener("task", (event) => {
        if (current()) receiveTask(JSON.parse(event.data) as Task);
      });
      connection.addEventListener("title", (event) => {
        if (current())
          updateTitle(
            JSON.parse(event.data) as Pick<Conversation, "id" | "title">,
          );
      });
      connection.addEventListener("done", () => {
        if (current()) close();
      });
      connection.onerror = () => {
        if (!current()) return;
        close();
        if (terminal) connect();
        else scheduleRetry();
      };
    }

    function dispose() {
      controller.abort();
      close();
    }

    scope.signal.addEventListener("abort", dispose, { once: true });
    if (typeof EventSource !== "undefined") connect();
    else scheduleRetry();
    return () => {
      scope.signal.removeEventListener("abort", dispose);
      dispose();
    };
  }, [scope, conversationId, taskId]);

  return { eventHistory, resetEvents: () => setEventHistory({}) };
}
