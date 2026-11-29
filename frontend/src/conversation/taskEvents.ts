import type { AgentEvent, Task } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

export type TaskEventHistory = { rows: AgentEvent[]; complete: boolean };

export const running = (task: Task) =>
  task.status === "queued" || task.status === "running";
const eventPageSize = 200;

export async function readTaskEvents(
  scope: WorkspaceScope,
  taskId: string,
  after: number,
  signal: AbortSignal,
) {
  const events: AgentEvent[] = [];
  for (;;) {
    const page = await workspaceRequest<AgentEvent[]>(
      scope,
      `/tasks/${taskId}/events?after=${after}`,
      { signal },
    );
    const fresh = page.filter((event) => event.seq > after);
    events.push(...fresh);
    if (page.length < eventPageSize || fresh.length === 0) return events;
    after = fresh.at(-1)!.seq;
  }
}
