import {
  ArrowUp,
  FileSpreadsheet,
  LoaderCircle,
  Paperclip,
  Square,
  X,
} from "lucide-react";
import { useLayoutEffect, type RefObject } from "react";

import type { Artifact, Doc } from "../api";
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
  allowMemory: boolean;
  setAllowMemory: (value: boolean) => void;
  draft: string;
  sending: boolean;
  uploading: boolean;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  selectTemplate: (id: string) => void;
  setDraft: (draft: string) => void;
  pickTemplate: () => void;
  pickSource: () => void;
  upload: (files: FileList, role: "source") => void;
  focusComposer: () => void;
  send: () => void;
  stop: () => void;
};

export function Composer({
  active,
  loadingTasks,
  stopping,
  templates,
  templateId,
  baseArtifact,
  clearBaseArtifact,
  allowMemory,
  setAllowMemory,
  draft,
  sending,
  uploading,
  composerRef,
  selectTemplate,
  setDraft,
  pickTemplate,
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
    const resize = () => {
      input.style.height = "auto";
      const maximum = Number.parseFloat(getComputedStyle(input).maxHeight);
      input.style.height = `${Math.min(input.scrollHeight, maximum || input.scrollHeight)}px`;
    };
    resize();
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, [composerRef, draft]);

  return (
    <div className="composer-wrap">
      {baseArtifact && (
        <div className="attached-template">
          <span title={baseArtifact.name}>续填底稿：{baseArtifact.name}</span>
          <button
            type="button"
            className="icon-button"
            aria-label="移除续填底稿"
            disabled={sending}
            onClick={clearBaseArtifact}
          >
            <X size="var(--icon-sm)" />
          </button>
        </div>
      )}
      <label className="memory-consent">
        <input
          type="checkbox"
          checked={allowMemory}
          disabled={sending || active}
          onChange={(event) => setAllowMemory(event.target.checked)}
        />
        允许将本次告知的信息保存为常用信息
      </label>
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
          {templateId && (
            <div className="attached-template">
              <DocIcon name={templateName || ""} size="var(--icon-md)" />
              <span title={templateName}>{templateName || "已选待填表格"}</span>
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
                <X size="var(--icon-sm)" />
              </button>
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
                <LoaderCircle size="var(--icon-md)" className="spin" />
              ) : (
                <Paperclip size="var(--icon-md)" />
              )}
            </button>
            <textarea
              ref={composerRef}
              aria-label="输入指令"
              placeholder="描述填表要求或要处理的资料…"
              value={draft}
              readOnly={sending}
              onChange={(e) => setDraft(e.target.value)}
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
            <div className="template-select">
              <FileSpreadsheet size="var(--icon-md)" aria-hidden="true" />
              <GlassSelect
                label="选择待填表格"
                triggerLabel="待填表格"
                value={templateId}
                disabled={!canAttach}
                onChange={(value) =>
                  value === "upload" ? pickTemplate() : selectTemplate(value)
                }
                options={[
                  { value: "", label: "不指定待填表格" },
                  ...templates.map((t) => ({ value: t.id, label: t.name })),
                  { value: "upload", label: "＋ 上传待填表格" },
                ]}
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
              <Square size="var(--icon-sm)" fill="currentColor" />
            ) : sending ? (
              <LoaderCircle size="var(--icon-md)" className="spin" />
            ) : (
              <ArrowUp size="var(--icon-md)" />
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
