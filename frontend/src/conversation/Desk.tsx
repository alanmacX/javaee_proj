import { Check, ChevronRight, Sparkles, Upload } from "lucide-react";
import { useMemo, useState, type DragEvent } from "react";

import type { Doc } from "../api";
import { DocBadge } from "../library/documentLabels";
import type { OpenPreview } from "../preview/usePreview";
import type { Page } from "../workspace/NavigationRail";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { SessionIntakeCard } from "./IntakeQuestionnaire";

type DeskProps = {
  scope: WorkspaceScope;
  memoriesEmpty: boolean;
  onSavedMemories: () => void;
  templates: Doc[];
  sources: Doc[];
  uploading: boolean;
  seeding: boolean;
  sending: boolean;
  templateId: string;
  selectTemplate: (id: string) => void;
  setPage: (page: Page) => void;
  openPreview: OpenPreview;
  pickSource: () => void;
  onUpload: (files: FileList, role: "source") => void;
  seedCampusSamples: () => void;
};

export function Desk({
  scope,
  memoriesEmpty,
  onSavedMemories,
  templates,
  sources,
  uploading,
  seeding,
  sending,
  templateId,
  selectTemplate,
  setPage,
  openPreview,
  pickSource,
  onUpload,
  seedCampusSamples,
}: DeskProps) {
  const [dragging, setDragging] = useState(false);
  const canUpload = !uploading && !sending;
  const total = templates.length + sources.length;

  // Dynamic suggest list: active template first, then other templates, then newest sources.
  const suggested = useMemo(() => {
    const orderedTemplates = [...templates].sort((a, b) => {
      if (a.id === templateId) return -1;
      if (b.id === templateId) return 1;
      return 0;
    });
    const pickTemplates = orderedTemplates.slice(0, 3);
    const pickSources = sources.slice(0, 6 - pickTemplates.length);
    return [...pickTemplates, ...pickSources];
  }, [templates, sources, templateId]);

  const unread = Math.max(0, total - suggested.length);

  function onDragOver(event: DragEvent<HTMLElement>) {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = canUpload ? "copy" : "none";
    if (canUpload) setDragging(true);
  }

  function onDrop(event: DragEvent<HTMLElement>) {
    const { files } = event.dataTransfer;
    if (!files.length) return;
    event.preventDefault();
    setDragging(false);
    if (canUpload) onUpload(files, "source");
  }

  return (
    <div
      className={`personal-desk personal-desk-compact${dragging ? " desk-dragging" : ""}`}
      onDragOver={onDragOver}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
    >
      <SessionIntakeCard
        scope={scope}
        memoriesEmpty={memoriesEmpty}
        onSavedMemories={onSavedMemories}
      />
      <section
        className="desk-panel desk-library desk-suggest-only"
        aria-labelledby="desk-suggest-title"
      >
        <div className="desk-heading">
          <div className="desk-suggest-heading">
            <Sparkles className="icon-sm" aria-hidden="true" />
            <h2 id="desk-suggest-title">
              推荐文件 <span>{total}</span>
            </h2>
          </div>
          <button type="button" aria-label="打开全部资料库" onClick={() => setPage("documents")}>
            全部资料库 <ChevronRight className="icon-sm" />
          </button>
        </div>
        <p className="desk-suggest-hint">
          点选待填表格或参考资料即可带入本轮对话，也可以直接将本地文件拖拽到这里。
        </p>
        {suggested.length ? (
          <div className="desk-source-list">
            {suggested.map((doc) => {
              const isTemplate = doc.role === "template";
              const selected = isTemplate && templateId === doc.id;
              const preview = () => openPreview({ kind: "document", id: doc.id });
              return (
                <div
                  key={doc.id}
                  className={`desk-file${selected ? " chosen" : ""}`}
                >
                  <button
                    type="button"
                    className="desk-file-main"
                    title={doc.summary || doc.name}
                    aria-pressed={isTemplate ? selected : undefined}
                    aria-label={isTemplate ? `选用 ${doc.name}` : `预览 ${doc.name}`}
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
                      <small className="desk-source-tag" title={doc.doc_type || undefined}>
                        {isTemplate
                          ? "待填表格"
                          : doc.doc_type || doc.name.split(".").at(-1)?.toUpperCase()}
                      </small>
                    )}
                  </button>
                  {isTemplate && (
                    <button
                      type="button"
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
                type="button"
                className="desk-more"
                onClick={() => setPage("documents")}
              >
                去资料库浏览其余 {unread} 份文件 <ChevronRight className="icon-sm" />
              </button>
            )}
          </div>
        ) : (
          <p className="desk-empty-copy">
            资料库还没有文件，拖入本地资料/表格或点击下方按钮上传即可开始。
          </p>
        )}
        <div className="desk-source-actions">
          <button
            type="button"
            className="desk-add"
            disabled={!canUpload}
            onClick={pickSource}
          >
            <Upload className="icon-sm" />
            上传资料
          </button>
          {!total && (
            <button
              type="button"
              className="desk-add"
              disabled={seeding || !canUpload}
              onClick={seedCampusSamples}
            >
              {seeding ? "导入中…" : "导入示例"}
            </button>
          )}
        </div>
      </section>
    </div>
  );
}

