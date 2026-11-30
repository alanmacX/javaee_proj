import { Check, ChevronRight, Plus } from "lucide-react";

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
  templateId: string;
  draft: string;
  setTemplateId: (id: string) => void;
  setDraft: (draft: string) => void;
  setPage: (page: Page) => void;
  setMemoryEdit: (memory: MemoryEdit) => void;
  openPreview: OpenPreview;
  pickTemplate: () => void;
  pickSource: () => void;
  seedCampusSamples: () => void;
  focusComposer: () => void;
};

export function Desk({
  templates,
  sources,
  memories,
  uploading,
  seeding,
  templateId,
  draft,
  setTemplateId,
  setDraft,
  setPage,
  setMemoryEdit,
  openPreview,
  pickTemplate,
  pickSource,
  seedCampusSamples,
  focusComposer,
}: DeskProps) {
  return (
    <div className="personal-desk">
      <section className="desk-forms" aria-labelledby="forms-title">
        <div className="desk-heading">
          <h2 id="forms-title">待填表格</h2>
          {templates.length > 0 && (
            <button
              className="text-button"
              disabled={uploading}
              onClick={() => pickTemplate()}
            >
              <Plus size="var(--icon-sm)" /> 上传表格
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
                    onClick={() => {
                      const autoPrompt = `用我的资料填写《${form.name}》`;
                      if (templateId === form.id) {
                        setTemplateId("");
                        if (draft.trim() === autoPrompt) {
                          setDraft("");
                        }
                        return;
                      }
                      const prevForm = templates.find(
                        (t) => t.id === templateId,
                      );
                      setTemplateId(form.id);
                      if (
                        !draft.trim() ||
                        (prevForm &&
                          draft.trim() === `用我的资料填写《${prevForm.name}》`)
                      ) {
                        setDraft(autoPrompt);
                      }
                      focusComposer();
                    }}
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
                        {form.doc_type || "表格模板"}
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
            <p>可选模板，也可直接在对话里描述要填写的文件</p>
            <button className="secondary" onClick={() => pickTemplate()}>
              上传表格
            </button>
          </div>
        )}
      </section>
      <section className="desk-context" aria-label="个人资料与常用信息">
        <div className="desk-source-section desk-panel">
          <div className="desk-heading">
            <h2>
              个人资料 <span>{sources.length}</span>
            </h2>
            <button onClick={() => setPage("documents")}>管理</button>
          </div>
          {sources.length ? (
            <div className="desk-source-list">
              {sources.slice(0, 4).map((doc) => (
                <button
                  key={doc.id}
                  onClick={() => openPreview({ kind: "document", id: doc.id })}
                >
                  <DocBadge name={doc.name} size="sm" />
                  <span className="desk-source-name">
                    {doc.name.replace(/\.[^.]+$/, "")}
                  </span>
                  <small className="desk-source-tag">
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
                <button className="desk-add" onClick={() => pickSource()}>
                  上传资料
                </button>
                <button
                  className="desk-add"
                  disabled={seeding}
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
            <button onClick={() => setPage("memories")}>管理</button>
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
                onClick={() => setMemoryEdit({ label: "填表偏好", value: "" })}
              >
                添加信息
              </button>
            </>
          )}
        </div>
      </section>
    </div>
  );
}
