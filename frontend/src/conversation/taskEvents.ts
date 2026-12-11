import type { AgentEvent, Task } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

export type TaskEventHistory = { rows: AgentEvent[]; complete: boolean };
export type ActivityStep = {
  event: AgentEvent;
  outcome?: AgentEvent;
  correctedBy?: AgentEvent;
};

export function activitySteps(rows: AgentEvent[]) {
  const steps: ActivityStep[] = [];
  const calls = new Map<string, ActivityStep>();
  const legacy = new Map<string, ActivityStep>();
  for (const event of rows) {
    const key = JSON.stringify([event.payload.actor, event.payload.name]);
    if (event.kind === "tool_start" || event.kind === "delegation") {
      const step = { event };
      steps.push(step);
      if (event.kind === "tool_start") {
        if (event.payload.call_id) calls.set(event.payload.call_id, step);
        else legacy.set(key, step);
      }
    } else if (event.kind === "tool_end" || event.kind === "tool_error") {
      const step = event.payload.call_id
        ? calls.get(event.payload.call_id)
        : legacy.get(key);
      if (step) step.outcome = event;
      else {
        const standalone = { event, outcome: event };
        steps.push(standalone);
        if (event.payload.call_id) calls.set(event.payload.call_id, standalone);
      }
      if (!event.payload.call_id) legacy.delete(key);
    }
  }
  // Keep the rejected attempts inspectable. Only an explicitly linked successful
  // retry can change their display state; a success on another file cannot.
  for (const step of steps) {
    const success = step.outcome;
    if (success?.kind !== "tool_end" || success.payload.status === "error") continue;
    let retry = success.payload.retry_of ?? step.event.payload.retry_of;
    const visited = new Set<string>();
    while (retry && !visited.has(retry)) {
      visited.add(retry);
      const previous = calls.get(retry);
      if (
        previous?.outcome?.kind !== "tool_error" ||
        previous.event.payload.actor !== step.event.payload.actor ||
        previous.event.payload.name !== step.event.payload.name ||
        previous.outcome.seq >= success.seq
      ) break;
      previous.correctedBy ??= success;
      retry = previous.outcome.payload.retry_of ?? previous.event.payload.retry_of;
    }
  }
  return steps;
}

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
