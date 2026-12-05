import {
  Check,
  ChevronRight,
  FileSpreadsheet,
  PenLine,
  Plus,
  Sparkles,
} from "lucide-react";

import type { Doc, Memory } from "../api";
import { DocBadge } from "../library/documentLabels";
import type { MemoryEdit } from "../memories/useMemoryEditor";
import type { OpenPreview } from "../preview/usePreview";
import type { Page } from "../workspace/NavigationRail";

type DeskProps = {
  templates: Doc[];
  sources: Doc[];
  memories: Memory[];
  uploading: boolean;
  seeding: boolean;
  sending: boolean;
  templateId: string;
  selectTemplate: (id: string) => void;
  chooseStarter: (prompt: string) => void;
  setPage: (page: Page) => void;
  setMemoryEdit: (memory: MemoryEdit) => void;
  openPreview: OpenPreview;
  pickTemplate: () => void;
  pickSource: () => void;
  seedCampusSamples: () => void;
};

const starters = [
  {
    label: "汇总成绩与奖项",
    Icon: FileSpreadsheet,
    tone: "sheet",
    prompt: "汇总团队成员的学号、班级、核心课成绩、竞赛奖项和电话，生成一张 Excel 表",
  },
  {
    label: "提取项目信息",
    Icon: Sparkles,
    tone: "note",
    prompt: "提取大创项目的名称、编号、级别、指导教师、经费和获奖证书编号",
  },
  {
    label: "排版报告格式",
    Icon: PenLine,
    tone: "word",
    prompt: "为指定的 Word 报告排版，标题黑体三号居中，正文宋体小四、1.5 倍行距、首行缩进 2 字符",
  },
];

export function Desk({
  templates,
  sources,
  memories,
  uploading,
  seeding,
  sending,
  templateId,
  selectTemplate,
  chooseStarter,
  setPage,
  setMemoryEdit,
  openPreview,
  pickTemplate,
  pickSource,
  seedCampusSamples,
}: DeskProps) {
  const canUpload = !uploading && !sending;
  return (
    <div className="personal-desk">
      <section className="desk-forms" aria-labelledby="forms-title">
        <div className="desk-heading">
          <h2 id="forms-title">待填表格</h2>
          {templates.length > 0 && (
            <button
              className="text-button"
              disabled={!canUpload}
              onClick={pickTemplate}
            >
              <Plus size="var(--icon-sm)" /> 上传待填表格
            </button>
          )}
        </div>
        {templates.length ? (
          <div
            className={`desk-form-list ${templates.length > 1 ? "desk-form-grid" : ""}`}
          >
            {templates.map((form) => {
              const ext = form.name.split(".").at(-1)?.toUpperCase();
              const stem = form.name.replace(/\.[^.]+$/, "");
              return (
                <div
                  className={`desk-form ${templateId === form.id ? "chosen" : ""}`}
                  key={form.id}
                >
                  <button
                    className="desk-form-select"
                    aria-pressed={templateId === form.id}
                    title={form.name}
                    disabled={sending}
                    onClick={() =>
                      selectTemplate(templateId === form.id ? "" : form.id)
                    }
                  >
                    <span className="desk-form-top">
                      <DocBadge name={form.name} size="md" />
                      {templateId === form.id && (
                        <span className="chosen-check">
                          <Check size="var(--icon-sm)" />
                        </span>
                      )}
                    </span>
                    <span className="desk-form-copy">
                      <strong>{stem}</strong>
                      <small>
                        {form.doc_type || "待填表格"}
                        {ext ? ` · ${ext}` : ""}
                      </small>
                    </span>
                  </button>
                  <button
                    className="desk-original"
                    onClick={() =>
                      openPreview({
                        kind: "document",
                        id: form.id,
                      })
                    }
                    aria-label={`预览 ${form.name}`}
                  >
                    预览
                  </button>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="desk-empty">
            <p>可上传待填表格，也可直接在对话里描述填表要求</p>
            <button
              className="secondary"
              disabled={!canUpload}
              onClick={pickTemplate}
            >
              上传待填表格
            </button>
          </div>
        )}
      </section>
      <section className="desk-context" aria-label="资料库与常用信息">
        <div className="desk-source-section desk-panel">
          <div className="desk-heading">
            <h2>
              资料库 <span>{sources.length}</span>
            </h2>
            <button aria-label="管理资料库" onClick={() => setPage("documents")}>
              管理
            </button>
          </div>
          {sources.length ? (
            <div className="desk-source-list">
              {sources.slice(0, 4).map((doc) => (
                <button
                  key={doc.id}
                  title={doc.name}
                  onClick={() => openPreview({ kind: "document", id: doc.id })}
                >
                  <DocBadge name={doc.name} size="sm" />
                  <span className="desk-source-name">
                    {doc.name.replace(/\.[^.]+$/, "")}
                  </span>
                  <small className="desk-source-tag" title={doc.doc_type || undefined}>
                    {doc.doc_type || doc.name.split(".").at(-1)?.toUpperCase()}
                  </small>
                </button>
              ))}
              {sources.length > 4 && (
                <button onClick={() => setPage("documents")}>
                  <span>其余 {sources.length - 4} 份</span>
                  <ChevronRight size="var(--icon-sm)" />
                </button>
              )}
            </div>
          ) : (
            <>
              <p className="desk-empty-copy">暂无资料</p>
              <div className="desk-source-actions">
                <button className="desk-add" disabled={!canUpload} onClick={pickSource}>
                  上传资料
                </button>
                <button
                  className="desk-add"
                  disabled={seeding || !canUpload}
                  onClick={seedCampusSamples}
                >
                  {seeding ? "导入中…" : "导入示例"}
                </button>
              </div>
            </>
          )}
        </div>
        <div className="desk-memory-section desk-panel">
          <div className="desk-heading">
            <h2>
              常用信息 <span>{memories.length}</span>
            </h2>
            <button aria-label="管理常用信息" onClick={() => setPage("memories")}>
              管理
            </button>
          </div>
          {memories.length ? (
            <div className="desk-memory-items">
              {memories.slice(0, 2).map((memory) => (
                <button
                  key={memory.id}
                  className="desk-memory-item"
                  onClick={() =>
                    setMemoryEdit({
                      id: memory.id,
                      label: memory.label,
                      value: memory.value,
                      original: memory.label,
                    })
                  }
                >
                  <strong>{memory.label}</strong>
                  <span>{memory.value}</span>
                </button>
              ))}
            </div>
          ) : (
            <>
              <p className="desk-empty-copy">暂无常用信息</p>
              <button
                className="desk-add"
                onClick={() => setMemoryEdit({ label: "", value: "" })}
              >
                添加常用信息
              </button>
            </>
          )}
        </div>
      </section>
      <section className="desk-quick-links" aria-label="试试这些场景">
        {starters.map(({ label, Icon, tone, prompt }) => (
          <button
            key={label}
            className="desk-other"
            disabled={sending}
            onClick={() => chooseStarter(prompt)}
          >
            <span className={`chip-icon tone-${tone}`}>
              <Icon size="var(--icon-sm)" />
            </span>
            {label}
          </button>
        ))}
      </section>
    </div>
  );
}
