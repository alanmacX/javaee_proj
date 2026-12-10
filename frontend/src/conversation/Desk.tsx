import {
  Check,
  ChevronRight,
  FileSpreadsheet,
  PenLine,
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
  pickSource: () => void;
  seedCampusSamples: () => void;
};

const starters = [
  {
    label: "汇总成绩与奖项",
    Icon: FileSpreadsheet,
    tone: "sheet",
    prompt:
      "汇总团队成员的学号、班级、核心课成绩、竞赛奖项和电话，生成一张 Excel 表",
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
    prompt:
      "为指定的 Word 报告排版，标题黑体三号居中，正文宋体小四、1.5 倍行距、首行缩进 2 字符",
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
  pickSource,
  seedCampusSamples,
}: DeskProps) {
  const canUpload = !uploading && !sending;
  const shownTemplates = templates.slice(0, 2);
  const recent = [
    ...shownTemplates,
    ...sources.slice(0, 5 - shownTemplates.length),
  ];
  const total = templates.length + sources.length;
  const unread = total - recent.length;
  return (
    <div className="personal-desk">
      <section
        className="desk-panel desk-library"
        aria-labelledby="desk-library-title"
      >
        <div className="desk-heading">
          <h2 id="desk-library-title">
            资料库 <span>{total}</span>
          </h2>
          <button aria-label="管理资料库" onClick={() => setPage("documents")}>
            管理
          </button>
        </div>
        {recent.length ? (
          <div className="desk-source-list">
            {recent.map((doc) => {
              const isTemplate = doc.role === "template";
              const selected = isTemplate && templateId === doc.id;
              const preview = () =>
                openPreview({ kind: "document", id: doc.id });
              return (
                <div
                  key={doc.id}
                  className={`desk-file${selected ? " chosen" : ""}`}
                >
                  <button
                    className="desk-file-main"
                    title={doc.name}
                    aria-pressed={isTemplate ? selected : undefined}
                    aria-label={isTemplate ? `选用 ${doc.name}` : undefined}
                    disabled={isTemplate && sending}
                    onClick={
                      isTemplate
                        ? () => selectTemplate(selected ? "" : doc.id)
                        : preview
                    }
                  >
                    <DocBadge name={doc.name} />
                    <span className="desk-source-name">
                      {doc.name.replace(/\.[^.]+$/, "")}
                    </span>
                    {selected ? (
                      <Check className="icon-sm" aria-hidden="true" />
                    ) : (
                      <small
                        className="desk-source-tag"
                        title={doc.doc_type || undefined}
                      >
                        {isTemplate
                          ? "模板"
                          : doc.doc_type ||
                            doc.name.split(".").at(-1)?.toUpperCase()}
                      </small>
                    )}
                  </button>
                  {isTemplate && (
                    <button
                      className="desk-file-preview"
                      aria-label={`预览 ${doc.name}`}
                      onClick={preview}
                    >
                      预览
                    </button>
                  )}
                </div>
              );
            })}
            {unread > 0 && (
              <button
                className="desk-more"
                onClick={() => setPage("documents")}
              >
                查看其余 {unread} 份文件 <ChevronRight className="icon-sm" />
              </button>
            )}
          </div>
        ) : (
          <p className="desk-empty-copy">暂无文件</p>
        )}
        <div className="desk-source-actions">
          <button
            className="desk-add"
            disabled={!canUpload}
            onClick={pickSource}
          >
            上传资料
          </button>
          {!total && (
            <button
              className="desk-add"
              disabled={seeding || !canUpload}
              onClick={seedCampusSamples}
            >
              {seeding ? "导入中…" : "导入示例"}
            </button>
          )}
        </div>
      </section>
      <div className="desk-aside">
        <section className="desk-panel" aria-labelledby="desk-memory-title">
          <div className="desk-heading">
            <h2 id="desk-memory-title">
              常用信息 <span>{memories.length}</span>
            </h2>
            <button
              aria-label="管理常用信息"
              onClick={() => setPage("memories")}
            >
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
        </section>
        <section className="desk-panel" aria-labelledby="desk-shortcuts-title">
          <div className="desk-heading">
            <h2 id="desk-shortcuts-title">快捷指令</h2>
          </div>
          <div className="desk-quick-links">
            {starters.map(({ label, Icon, tone, prompt }) => (
              <button
                key={label}
                className="desk-other"
                disabled={sending}
                onClick={() => chooseStarter(prompt)}
              >
                <span className={`chip-icon tone-${tone}`}>
                  <Icon className="icon-sm" />
                </span>
                <span>{label}</span>
                <ChevronRight className="icon-sm" aria-hidden="true" />
              </button>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
