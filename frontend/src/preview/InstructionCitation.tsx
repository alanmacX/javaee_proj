import { MessageSquare } from "lucide-react";
import { useEffect, useState } from "react";
import type { Citation, Task } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

export function InstructionCitation({
  source,
  scope,
}: {
  source: Citation;
  scope: WorkspaceScope;
}) {
  const [open, setOpen] = useState(false);
  const [response, setResponse] = useState<{
    taskId: string;
    request?: string;
    error?: string;
  }>();
  const current =
    response?.taskId === source.source_task_id ? response : undefined;
  useEffect(() => {
    if (!open || !source.source_task_id) return;
    const taskId = source.source_task_id;
    setResponse(undefined);
    const controller = new AbortController();
    workspaceRequest<Task>(scope, `/tasks/${source.source_task_id}`, {
      signal: controller.signal,
    })
      .then((task) => {
        if (!controller.signal.aborted && !scope.signal.aborted)
          setResponse({ taskId, request: task.request });
      })
      .catch(() => {
        if (!controller.signal.aborted && !scope.signal.aborted)
          setResponse({ taskId, error: "来源指令已不可用" });
      });
    return () => controller.abort();
  }, [open, scope, source.source_task_id]);
  return (
    <div>
      <button
        className="citation"
        disabled={!source.source_task_id}
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <MessageSquare size="var(--icon-sm)" />
        <span>
          {source.source_task_id
            ? `来源指令 · ${source.source_task_id}`
            : "历史指令（轮次未记录）"}
          {source.quote && <q>{source.quote}</q>}
        </span>
      </button>
      {open && (
        <p className="sheet-context">
          {current?.error || current?.request || "正在加载来源指令…"}
        </p>
      )}
    </div>
  );
}
