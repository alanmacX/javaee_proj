import {
  ArrowUp,
  FileSpreadsheet,
  LoaderCircle,
  Paperclip,
  PenLine,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { useLayoutEffect, type RefObject } from "react";

import type { Doc } from "../api";
import { GlassSelect } from "../GlassSelect";
import { DocIcon } from "../library/documentLabels";

type ComposerProps = {
  hasTasks: boolean;
  active: boolean;
  stopping: boolean;
  templates: Doc[];
  editableDoc?: Doc;
  templateId: string;
  draft: string;
  sending: boolean;
  uploading: boolean;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  setTemplateId: (id: string) => void;
  setDraft: (draft: string) => void;
  pickTemplate: () => void;
  pickSource: () => void;
  upload: (files: FileList, role: "source") => void;
  focusComposer: () => void;
  send: () => void;
  stop: () => void;
};

export function Composer({
  hasTasks,
  active,
  stopping,
  templates,
  editableDoc,
  templateId,
  draft,
  sending,
  uploading,
  composerRef,
  setTemplateId,
  setDraft,
  pickTemplate,
  pickSource,
  upload,
  focusComposer,
  send,
  stop,
}: ComposerProps) {
  useLayoutEffect(() => {
    const input = composerRef.current;
    if (!input) return;
    input.style.height = "auto";
    const maximum = Number.parseFloat(getComputedStyle(input).maxHeight);
    input.style.height = `${Math.min(input.scrollHeight, maximum || input.scrollHeight)}px`;
  }, [composerRef, draft]);
  return (
    <div className="composer-wrap">
      <div
        className="composer"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          upload(e.dataTransfer.files, "source");
        }}
      >
        {!hasTasks && (
          <div className="desk-quick-links">
            <button
              className="desk-other"
              onClick={() => {
                setTemplateId("");
                setDraft(
                  "汇总团队成员的学号、班级、核心课成绩、竞赛奖项和电话，生成一张 Excel 表",
                );
                focusComposer();
              }}
            >
              <span className="chip-icon tone-sheet">
                <FileSpreadsheet size="var(--icon-sm)" />
              </span>
              汇总成绩与奖项
            </button>
            <button
              className="desk-other"
              onClick={() => {
                setTemplateId("");
                setDraft(
                  "提取大创项目的名称、编号、级别、指导教师、经费和获奖证书编号",
                );
                focusComposer();
              }}
            >
              <span className="chip-icon tone-note">
                <Sparkles size="var(--icon-sm)" />
              </span>
              提取项目信息
            </button>
            <button
              className="desk-other"
              onClick={() => {
                setTemplateId("");
                const docLabel =
                  editableDoc?.name || "大创项目立项与阶段进展报告.docx";
                setDraft(
                  `把《${docLabel}》里的“文档助手原型”改成“Folio”，标题黑体三号居中，正文宋体小四、1.5倍行距、首行缩进2字符`,
                );
                focusComposer();
              }}
            >
              <span className="chip-icon tone-word">
                <PenLine size="var(--icon-sm)" />
              </span>
              排版报告格式
            </button>
          </div>
        )}
        {hasTasks && templateId && (
          <div className="attached-template">
            <DocIcon
              name={templates.find((t) => t.id === templateId)?.name || ""}
              size="var(--icon-md)"
            />
            <span>
              {templates.find((t) => t.id === templateId)?.name || "当前表格"}
            </span>
            <button
              className="icon-button"
              aria-label="移除表格"
              onClick={() => setTemplateId("")}
            >
              <X size="var(--icon-sm)" />
            </button>
          </div>
        )}
        <div className="compose-row">
          <canvas className="ornament-glass" aria-hidden="true" />
          <div className="input-surface">
            <button
              className="icon-button"
              aria-label="上传资料"
              title="上传资料"
              disabled={uploading}
              onClick={() => pickSource()}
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
              placeholder={
                templateId
                  ? "描述填表要求，也可以在这里点名其他表单…"
                  : "描述要填写的文件和要求，可同时填写多份表单…"
              }
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing &&
                  window.innerWidth > 700
                ) {
                  e.preventDefault();
                  send();
                }
              }}
              rows={1}
            />
            {hasTasks && !templateId && (
              <div className="template-select">
                <FileSpreadsheet size="var(--icon-md)" />
                <GlassSelect
                  label="选择表格"
                  value={templateId}
                  onChange={(value) =>
                    value === "upload" ? pickTemplate() : setTemplateId(value)
                  }
                  options={[
                    { value: "", label: "选择表格" },
                    ...templates.map((t) => ({
                      value: t.id,
                      label: t.name,
                    })),
                    { value: "upload", label: "＋ 上传表格" },
                  ]}
                />
              </div>
            )}
          </div>
          <button
            className="send-button"
            aria-label={active ? "停止任务" : "发送"}
            title={active ? (stopping ? "正在停止…" : "停止任务") : "发送"}
            disabled={active ? stopping : !draft.trim() || sending || uploading}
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
