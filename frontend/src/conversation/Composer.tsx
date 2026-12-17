import { ArrowUp, LoaderCircle, Paperclip, Square, X } from "lucide-react";
import { useLayoutEffect, type RefObject } from "react";

import type { Artifact, Doc, ThinkingMode } from "../api";
import { GlassSelect } from "../GlassSelect";
import { DocIcon } from "../library/documentLabels";

type ComposerProps = {
  active: boolean;
  loadingTasks: boolean;
  stopping: boolean;
  templates: Doc[];
  templateId: string;
  baseArtifact: Pick<Artifact, "id" | "name"> | null;
  clearBaseArtifact: () => void;
  draft: string;
  thinkingMode: ThinkingMode;
  setThinkingMode: (mode: ThinkingMode) => void;
  sending: boolean;
  uploading: boolean;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  selectTemplate: (id: string) => void;
  setDraft: (draft: string) => void;
  pickSource: () => void;
  upload: (files: FileList, role: "source") => void;
  focusComposer: () => void;
  send: () => void;
  stop: () => void;
};

function fitInputHeight(input: HTMLTextAreaElement) {
  const style = getComputedStyle(input);
  const minimum = parseFloat(style.minHeight) || 0;
  const maximum = parseFloat(style.maxHeight) || Infinity;
  // Collapse before reading scrollHeight; an empty textarea is exactly one control tall.
  input.style.height = "0";
  input.style.height = `${Math.min(maximum, Math.max(minimum, input.value ? input.scrollHeight : 0))}px`;
}

export function Composer({
  active,
  loadingTasks,
  stopping,
  templates,
  templateId,
  baseArtifact,
  clearBaseArtifact,
  draft,
  thinkingMode,
  setThinkingMode,
  sending,
  uploading,
  composerRef,
  selectTemplate,
  setDraft,
  pickSource,
  upload,
  focusComposer,
  send,
  stop,
}: ComposerProps) {
  const templateName = templates.find(({ id }) => id === templateId)?.name;
  const canAttach = !uploading && !sending && !loadingTasks;
  const canSend = !active && canAttach && !!draft.trim();
  const sendLabel = active
    ? stopping
      ? "正在停止"
      : "停止任务"
    : sending
      ? "正在发送"
      : "发送";

  useLayoutEffect(() => {
    const input = composerRef.current;
    if (!input) return;
    fitInputHeight(input);
  }, [composerRef, draft]);

  useLayoutEffect(() => {
    const input = composerRef.current;
    if (!input) return;
    const resize = () => fitInputHeight(input);
    // Opening a side rail changes the writing width without resizing the window.
    let width = input.getBoundingClientRect().width;
    const observer = new ResizeObserver(([entry]) => {
      const next = entry.target.getBoundingClientRect().width;
      if (next === width) return;
      width = next;
      resize();
    });
    observer.observe(input);
    window.addEventListener("resize", resize);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", resize);
    };
  }, [composerRef]);

  return (
    <div className="composer-wrap">
      <div
        className="composer"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          if (canAttach) upload(e.dataTransfer.files, "source");
        }}
      >
        <div className="compose-row">
          <canvas className="ornament-glass" aria-hidden="true" />
          {(baseArtifact || templateId) && (
            <div className="composer-attachments">
              {baseArtifact && (
                <div className="attached-template">
                  <span title={baseArtifact.name}>
                    续填底稿：{baseArtifact.name}
                  </span>
                  <button
                    type="button"
                    className="icon-button"
                    aria-label="移除续填底稿"
                    disabled={sending}
                    onClick={clearBaseArtifact}
                  >
                    <X className="icon-sm" />
                  </button>
                </div>
              )}
              {templateId && (
                <div className="attached-template">
                  <DocIcon name={templateName || ""} />
                  <span title={templateName}>
                    {templateName || "已选待填表格"}
                  </span>
                  <button
                    type="button"
                    className="icon-button"
                    aria-label="移除待填表格"
                    title="移除待填表格"
                    disabled={sending || loadingTasks}
                    onClick={() => {
                      selectTemplate("");
                      focusComposer();
                    }}
                  >
                    <X className="icon-sm" />
                  </button>
                </div>
              )}
            </div>
          )}
          <div className="input-surface">
            <button
              type="button"
              className="icon-button"
              aria-label={uploading ? "正在上传资料" : "上传资料"}
              title={uploading ? "正在上传资料…" : "上传资料"}
              disabled={!canAttach}
              onClick={pickSource}
            >
              {uploading ? (
                <LoaderCircle className="spin icon-md" />
              ) : (
                <Paperclip className="icon-md" />
              )}
            </button>
            <textarea
              ref={composerRef}
              aria-label="输入指令"
              placeholder="告诉 Folio 要处理什么…"
              value={draft}
              readOnly={sending}
              onChange={(e) => setDraft(e.target.value)}
              onPaste={(e) => {
                if (!canAttach) return;
                const direct = Array.from(e.clipboardData?.files ?? []);
                const itemFiles = Array.from(e.clipboardData?.items ?? [])
                  .filter((item) => item.kind === "file" && item.type.startsWith("image/"))
                  .map((item) => item.getAsFile())
                  .filter((file): file is File => file !== null);
                const imageFiles = (direct.length ? direct : itemFiles).filter(
                  (file) =>
                    file.type.startsWith("image/") || /\.(png|jpe?g)$/i.test(file.name),
                );
                if (!imageFiles.length) return;
                e.preventDefault();
                const dt = new DataTransfer();
                imageFiles.forEach((file) => dt.items.add(file));
                upload(dt.files, "source");
              }}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing &&
                  e.keyCode !== 229 &&
                  window.innerWidth > 700
                ) {
                  e.preventDefault();
                  if (canSend) send();
                }
              }}
              rows={1}
            />
            <div className="composer-thinking-wrap" title="思考等级（用于接下来发送的消息）">
              <GlassSelect
                value={thinkingMode}
                options={[
                  ...(thinkingMode === "disabled"
                    ? [{ value: "disabled", label: "思考 · 关闭" }]
                    : []),
                  { value: "low", label: "思考 · 低" },
                  { value: "medium", label: "思考 · 中" },
                  { value: "high", label: "思考 · 高" },
                  { value: "default", label: "思考 · 默认" },
                  ...(thinkingMode === "enabled"
                    ? [{ value: "enabled", label: "思考 · 开启" }]
                    : []),
                ]}
                onChange={(value) => setThinkingMode(value as ThinkingMode)}
                label="思考等级"
                disabled={sending}
              />
            </div>
          </div>
          <button
            type="button"
            className="send-button"
            aria-label={sendLabel}
            title={sendLabel}
            disabled={active ? stopping : !canSend}
            onClick={active ? stop : send}
          >
            {active ? (
              <Square className="icon-sm" fill="currentColor" />
            ) : sending ? (
              <LoaderCircle className="spin icon-md" />
            ) : (
              <ArrowUp className="icon-md" />
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
