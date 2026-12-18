import { ChevronDown, ChevronRight, LoaderCircle, Sparkles } from "lucide-react";
import { useEffect, useRef } from "react";
import type { AgentEvent, Task } from "../api";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import type { TaskEventHistory } from "./taskEvents";
import { useTaskActivity } from "./useTaskActivity";

type ThoughtChunk = { key: string; text: string };

function assembleThoughts(rows: AgentEvent[]): ThoughtChunk[] {
  const chunks: ThoughtChunk[] = [];
  let openIndex: number | null = null;

  for (const event of rows) {
    if (event.kind === "reasoning_delta") {
      const piece = typeof event.payload.text === "string" ? event.payload.text : "";
      if (piece) {
        if (openIndex === null) {
          openIndex = chunks.length;
          chunks.push({ key: `delta-${event.seq}`, text: piece });
        } else {
          chunks[openIndex].text += piece;
        }
      }
      if (event.payload.done) {
        openIndex = null;
      }
      continue;
    }

    openIndex = null;
    if (event.kind === "reasoning" && typeof event.payload.text === "string") {
      const trimmed = event.payload.text.trim();
      if (trimmed) chunks.push({ key: `full-${event.seq}`, text: trimmed });
    } else if (
      event.kind === "model_summary" &&
      event.payload.public_summary?.source === "provider_public_summary" &&
      event.payload.public_summary.text
    ) {
      const trimmed = event.payload.public_summary.text.trim();
      if (trimmed) chunks.push({ key: `summary-${event.seq}`, text: trimmed });
    }
  }

  return chunks
    .map((chunk) => ({ ...chunk, text: chunk.text.trim() }))
    .filter((chunk) => chunk.text.length > 0);
}

export function ThinkingPanel({
  task,
  scope,
  live,
  running,
}: {
  task: Task;
  scope: WorkspaceScope;
  live?: TaskEventHistory;
  running: boolean;
}) {
  const { rows, loaded, error, open, setOpen, retry } = useTaskActivity(
    scope,
    task.id,
    running,
    live,
    task.status,
  );
  const bodyRef = useRef<HTMLDivElement>(null);

  const thoughts = assembleThoughts(rows);
  const lastThought = thoughts.at(-1)?.text ?? "";
  const latestLine =
    lastThought
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .at(-1) ?? "";

  useEffect(() => {
    if (open && bodyRef.current) {
      bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
    }
  }, [open, thoughts.length, lastThought]);

  if (!running && task.status === "cancelled" && thoughts.length === 0) {
    return null;
  }

  return (
    <details
      className="thinking-panel"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="thinking-summary">
        {open ? <ChevronDown className="icon-sm" /> : <ChevronRight className="icon-sm" />}
        {running ? (
          <LoaderCircle className="spin icon-sm" aria-hidden="true" />
        ) : (
          <Sparkles className="icon-sm" aria-hidden="true" />
        )}
        <span className="thinking-label">{running ? "思考中" : "思考过程"}</span>
        {latestLine && <span className="thinking-preview">{latestLine}</span>}
      </summary>
      {open && (
        <div className="thinking-body" ref={bodyRef} role="log" aria-label="模型思考过程">
          {thoughts.map((entry) => (
            <p className="thinking-chunk" key={entry.key}>
              {entry.text}
            </p>
          ))}
          {!thoughts.length && !running && !loaded && !error && (
            <p className="thinking-empty">正在加载思考记录…</p>
          )}
          {!thoughts.length && (running || loaded) && (
            <p className="thinking-empty">
              {running ? "正在推理分析中，稍候将显示思考内容…" : "本轮未输出思维链"}
            </p>
          )}
          {error && (
            <div className="thinking-empty">
              <span>{error}</span>{" "}
              <button type="button" className="text-button" onClick={retry}>
                重试
              </button>
            </div>
          )}
        </div>
      )}
    </details>
  );
}
