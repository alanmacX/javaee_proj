import { BookOpen, LoaderCircle } from "lucide-react";
import { useEffect, useRef } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import type { Artifact, Doc, Task } from "../api";
import { ArtifactVersionTimeline } from "../preview/ArtifactVersionTimeline";
import { ArtifactRow } from "../preview/ArtifactRow";
import { ArtifactAwareLink } from "../preview/ArtifactDownloads";
import type { OpenPreview } from "../preview/usePreview";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { IntakeQuestionnaire } from "./IntakeQuestionnaire";
import { MemoryDecisionCard } from "./TaskDecisions";
import { TaskActivity } from "./TaskActivity";
import { ThinkingPanel } from "./ThinkingPanel";
import { running, type TaskEventHistory } from "./taskEvents";

function visibleTurnArtifacts(artifacts?: Artifact[]): Artifact[] {
  if (!artifacts?.length) return [];
  const latestByGroup = new Map<string, Artifact>();
  for (const artifact of artifacts) {
    const sourceId = artifact.report?.document_id ?? artifact.report?.template_id;
    const ext = artifact.name.includes(".")
      ? artifact.name.split(".").pop()!.toLowerCase()
      : "";
    const key = sourceId ? `${sourceId}:${ext}` : artifact.id;
    latestByGroup.delete(key);
    latestByGroup.set(key, artifact);
  }
  return [...latestByGroup.values()];
}

function formatDuration(ms?: number | null) {
  if (!ms || ms <= 0) return "";
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const seconds = Math.floor(ms / 1000);
  return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

function taskStatusLabel(task: Task, stopping: boolean) {
  if (task.status === "cancelled") return "已停止";
  if (task.status === "interrupted") return "已中断";
  if (task.status === "failed") return "失败";
  if (task.status === "recovery_failed") return "恢复失败";
  if (stopping) return "正在停止…";
  if (task.status === "queued") return "排队中";
  if (task.file_confirmation) return "等待文件确认";
  if (task.session_confirmation) return "等待跨会话授权";
  if (task.status === "running") return "处理中";
  return formatDuration(task.duration_ms ?? task.result?.duration_ms);
}

function Markdown({ children }: { children: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => <h2>{children}</h2>,
          h2: ({ children }) => <h3>{children}</h3>,
          h3: ({ children }) => <h4>{children}</h4>,
          a: ({ children, href }) => (
            <ArtifactAwareLink href={href}>{children}</ArtifactAwareLink>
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
  documents: Doc[];
  memoriesEmpty: boolean;
  busy: boolean;
  eventHistory: Record<string, TaskEventHistory>;
  stoppingTaskId?: string;
  openPreview: OpenPreview;
  continueArtifact: (artifact: Artifact) => void;
  setDraft: (draft: string) => void;
  focusComposer: () => void;
  recoveringIds: string[];
  retryRecovery: (taskId: string) => void;
  decide: (taskId: string, kind: "memory", id: number, approved: boolean) => Promise<void>;
  onSavedMemories: () => void;
  onSubmitIntake: (
    instruction: string,
    baseArtifactId?: string | null,
    templateId?: string | null,
  ) => Promise<void>;
};

export function Turns({
  scope,
  tasks,
  documents,
  memoriesEmpty,
  busy,
  eventHistory,
  stoppingTaskId,
  openPreview,
  continueArtifact,
  setDraft,
  focusComposer,
  recoveringIds,
  retryRecovery,
  decide,
  onSavedMemories,
  onSubmitIntake,
}: TurnsProps) {
  const bottomRef = useRef<HTMLDivElement>(null);
  const latestTask = tasks.at(-1);
  const lastStatus = latestTask?.status;
  useEffect(() => {
    bottomRef.current?.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "auto"
        : "smooth",
      block: "end",
    });
  }, [latestTask?.id, lastStatus]);
  return (
    <div className="turns">
      {tasks.map((task) => {
        const stopping = task.id === stoppingTaskId;
        const taskRunning = running(task);
        const reply = task.result?.message;
        const replyText = typeof reply === "string"
          ? reply.trim()
          : reply && JSON.stringify(reply);
        const stream = taskRunning ? eventHistory[task.id] : undefined;
        const streamedMessage = stream?.rows
          .filter((event) => event.kind === "assistant_message")
          .map((event) =>
            typeof event.payload.text === "string" ? event.payload.text : "",
          )
          .filter(Boolean)
          .join("\n");
        return (
          <article className="turn" key={task.id}>
            <div className="user-message">{task.request}</div>
            <div className="assistant-header">
              <BookOpen className="icon-md" />
              <strong>Folio</strong>
              <span role="status">
                {taskRunning && !task.file_confirmation && (
                  <LoaderCircle
                    className="spin icon-sm"
                    aria-hidden="true"
                  />
                )}
                {taskStatusLabel(task, stopping)}
              </span>
            </div>
            <ThinkingPanel
              task={task}
              scope={scope}
              live={eventHistory[task.id]}
              running={taskRunning}
            />
            <TaskActivity
              task={task}
              scope={scope}
              live={eventHistory[task.id]}
              openPreview={openPreview}
            />
            {task.status === "recovery_failed" ? (
              <div className="task-error">
                <div role="alert">
                  {task.error || "任务收尾恢复失败，请重试恢复后继续对话。"}
                </div>
                <button
                  className="text-button"
                  disabled={recoveringIds.includes(task.id)}
                  onClick={() => retryRecovery(task.id)}
                >
                  {recoveringIds.includes(task.id)
                    ? "正在提交恢复…"
                    : "重试恢复"}
                </button>
              </div>
            ) : replyText ? (
              <Markdown>{replyText}</Markdown>
            ) : taskRunning ? (
              streamedMessage || !stopping ? (
                <div className="working-message">
                  {streamedMessage || (task.file_confirmation ? "等待确认文件清单" : "正在处理…")}
                </div>
              ) : null
            ) : task.status !== "cancelled" ? (
              <div className="task-error">
                <div role="alert">
                  {task.error || (task.status === "completed"
                    ? "模型未返回最终回复。"
                    : "未能生成回复")}
                </div>
                <button
                  className="text-button"
                  onClick={() => {
                    setDraft(task.request);
                    focusComposer();
                  }}
                >
                  编辑指令
                </button>
              </div>
            ) : null}
            {task.memory_suggestions?.map((item) => (
              <MemoryDecisionCard
                key={item.id}
                item={item}
                decide={(approved) => decide(task.id, "memory", item.id, approved)}
              />
            ))}
            {visibleTurnArtifacts(task.artifacts).map((artifact) => {
              const original = documents.find(({ id }) =>
                id === (artifact.report.document_id ?? artifact.report.template_id),
              );
              return (
                <div key={artifact.id}>
                  <ArtifactRow
                    artifact={artifact}
                    onPreview={(showMissing) => openPreview({
                      kind: "artifact", id: artifact.id, showMissing,
                    })}
                    onContinue={() => continueArtifact(artifact)}
                  />
                  {artifact.versions && (
                    <ArtifactVersionTimeline
                      compact
                      versions={artifact.versions}
                      activeId={artifact.id}
                      saving={false}
                      onSelect={(id) => openPreview({ kind: "artifact", id })}
                      original={original && {
                        name: original.name,
                        open: () => openPreview({ kind: "document", id: original.id }),
                      }}
                    />
                  )}
                </div>
              );
            })}
            {task.id === latestTask?.id && !busy && (
              <IntakeQuestionnaire
                key={`intake-${task.id}`}
                scope={scope}
                task={task}
                memoriesEmpty={memoriesEmpty}
                busy={busy}
                onSavedMemories={onSavedMemories}
                onSubmit={onSubmitIntake}
              />
            )}
          </article>
        );
      })}
      <div ref={bottomRef} />
    </div>
  );
}
