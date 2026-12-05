import { BookOpen, LoaderCircle } from "lucide-react";
import { useEffect, useRef } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import type { Artifact, Task } from "../api";
import { ArtifactRow } from "../preview/ArtifactRow";
import type { OpenPreview } from "../preview/usePreview";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { TaskActivity } from "./TaskActivity";
import { running, type TaskEventHistory } from "./taskEvents";

function formatDuration(ms?: number | null) {
  if (!ms || ms <= 0) return "";
  return `${(ms / 1000).toFixed(1)}s`;
}

function taskStatusLabel(task: Task, stopping: boolean) {
  if (task.status === "cancelled") return "已停止";
  if (stopping) return "正在停止…";
  if (task.status === "queued") return "排队中";
  if (task.status === "running") return "处理中";
  return formatDuration(task.duration_ms ?? task.result?.duration_ms);
}

function Markdown({ children }: { children: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children, ...props }) => (
            <a {...props} target="_blank" rel="noopener noreferrer">
              {children}
            </a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}

type TurnsProps = {
  scope: WorkspaceScope;
  tasks: Task[];
  eventHistory: Record<string, TaskEventHistory>;
  stoppingTaskId?: string;
  openPreview: OpenPreview;
  continueArtifact: (artifact: Artifact) => void;
  setDraft: (draft: string) => void;
  focusComposer: () => void;
};

export function Turns({
  scope,
  tasks,
  eventHistory,
  stoppingTaskId,
  openPreview,
  continueArtifact,
  setDraft,
  focusComposer,
}: TurnsProps) {
  const bottomRef = useRef<HTMLDivElement>(null);
  const latestTask = tasks.at(-1);
  const lastStatus = latestTask?.status;
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [tasks.length, lastStatus]);
  return (
    <div className="turns">
      {tasks.map((task) => {
        const stopping = task.id === stoppingTaskId;
        const taskRunning = running(task);
        return (
          <article className="turn" key={task.id}>
            <div className="user-message">{task.request}</div>
            <div className="assistant-header">
              <BookOpen size="var(--icon-md)" />
              <strong>Folio</strong>
              <span role="status">
                {taskRunning && (
                  <LoaderCircle size="var(--icon-sm)" className="spin" />
                )}
                {taskStatusLabel(task, stopping)}
              </span>
            </div>
            <TaskActivity
              task={task}
              scope={scope}
              live={eventHistory[task.id]}
            />
            {task.result?.message ? (
              <Markdown>
                {typeof task.result.message === "string"
                  ? task.result.message
                  : JSON.stringify(task.result.message)}
              </Markdown>
            ) : taskRunning ? (
              <div className="working-message">
                {task.id === latestTask?.id
                  ? eventHistory[task.id]?.rows
                      .filter((e) => e.kind === "assistant_message")
                      .map((e) =>
                        typeof e.payload.text === "string"
                          ? e.payload.text
                          : "",
                      )
                      .join("\n") || (stopping ? "" : "正在检索资料并生成内容…")
                  : "处理中…"}
              </div>
            ) : task.status !== "cancelled" ? (
              <div className="task-error">
                {task.error || "未能生成回复"}
                <button
                  className="text-button"
                  onClick={() => {
                    setDraft(task.request);
                    focusComposer();
                  }}
                >
                  重试
                </button>
              </div>
            ) : null}
            {task.artifacts?.map((artifact) => (
              <ArtifactRow
                key={artifact.id}
                artifact={artifact}
                onPreview={(showMissing) =>
                  openPreview({
                    kind: "artifact",
                    id: artifact.id,
                    showMissing,
                  })
                }
                onContinue={() => continueArtifact(artifact)}
              />
            ))}
          </article>
        );
      })}
      <div ref={bottomRef} />
    </div>
  );
}
