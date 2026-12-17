import {
  ClipboardPaste,
  Download,
  FileText,
  FolderGit2,
  ListFilter,
  LoaderCircle,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import { useRef, useState, type DragEvent, type ReactNode } from "react";

import type { Doc, ExtractionRecord, SessionDocumentGroupsResponse } from "../api";
import { InstructionCitation } from "../preview/InstructionCitation";
import type { OpenPreview } from "../preview/usePreview";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import {
  dataTypeNames,
  DocBadge,
  documentCategory,
  documentRoleLabels,
} from "./documentLabels";
import { PasteTextDialog } from "./PasteTextDialog";
import type { LibraryRemoval } from "./useLibraryActions";

const filters = [
  ["all", "全部文件"],
  ["sessions", "按会话分组"],
  ["extractions", "提取记录"],
] as const;
type DocFilter = (typeof filters)[number][0];

type LibraryProps = {
  scope: WorkspaceScope;
  docs: Doc[];
  templates: Doc[];
  sources: Doc[];
  extractions: ExtractionRecord[];
  sessionGroups: SessionDocumentGroupsResponse;
  memoryDocuments: Set<string>;
  uploading: boolean;
  seeding: boolean;
  isClassifying: boolean;
  checkingClassification: boolean;
  active: boolean;
  openPreview: OpenPreview;
  requestRemoval: (target: LibraryRemoval) => void;
  seedCampusSamples: () => void;
  pickSource: () => void;
  onUpload: (files: FileList, role: Doc["role"]) => void;
  onClassify: () => void;
  onFillTemplate: (id: string) => void;
  searchAction: ReactNode;
};

export function LibraryPage({
  scope,
  docs,
  templates,
  sources,
  extractions,
  sessionGroups,
  memoryDocuments,
  uploading,
  seeding,
  isClassifying,
  checkingClassification,
  active,
  openPreview,
  requestRemoval,
  seedCampusSamples,
  pickSource,
  onUpload,
  onClassify,
  onFillTemplate,
  searchAction,
}: LibraryProps) {
  const [docQuery, setDocQuery] = useState("");
  const [docFilter, setDocFilter] = useState<DocFilter>("all");
  const [draggingFiles, setDraggingFiles] = useState(false);
  const [pasteOpen, setPasteOpen] = useState(false);
  const fileDragDepth = useRef(0);
  const query = docQuery.trim().toLowerCase();
  const visibleDocs = docs.filter((d) => !memoryDocuments.has(d.id));
  const filteredDocs = visibleDocs
    .map((doc) => ({ doc, ...documentCategory(doc) }))
    .filter(({ doc, category, summary }) =>
      [doc.name, category, summary].some((value) =>
        value.toLowerCase().includes(query),
      ),
    );
  const hasCategories = filteredDocs.some(({ category, summary }) =>
    Boolean(category || summary),
  );

  const filteredExtractions = extractions.filter(
    (item) =>
      item.field_name.toLowerCase().includes(query) ||
      item.field_value.toLowerCase().includes(query) ||
      item.record_group.toLowerCase().includes(query) ||
      item.document_name.toLowerCase().includes(query),
  );
  const showingExtractions = docFilter === "extractions";
  const showingSessions = docFilter === "sessions";
  const filteredSessionGroups = sessionGroups.sessions
    .map((group) => {
      const titleMatch = group.title.toLowerCase().includes(query);
      const groupDocs = group.documents
        .filter((d) => !memoryDocuments.has(d.id))
        .map((doc) => ({ doc, ...documentCategory(doc) }))
        .filter(
          ({ doc, category, summary }) =>
            !query ||
            titleMatch ||
            [doc.name, category, summary].some((v) =>
              v.toLowerCase().includes(query),
            ),
        );
      return { ...group, items: groupDocs };
    })
    .filter((group) => group.items.length > 0);
  const filteredUnlinkedDocs = sessionGroups.unlinked
    .filter((d) => !memoryDocuments.has(d.id))
    .map((doc) => ({ doc, ...documentCategory(doc) }))
    .filter(
      ({ doc, category, summary }) =>
        !query ||
        [doc.name, category, summary].some((v) =>
          v.toLowerCase().includes(query),
        ),
    );
  const listCount = showingExtractions
    ? extractions.length
    : visibleDocs.length;
  const hasDocuments = sources.length + templates.length > 0;
  const uploadBlocked = uploading || seeding;
  const canDrop = !showingExtractions && !uploadBlocked;
  const dropRole = "source" as const;

  function renderDocumentRow(doc: Doc, category: string, summary: string, rowHasCat: boolean) {
    return (
      <div
        className="file-row-entry library-file-grid"
        key={doc.id}
        onClick={(event) => {
          if (!(event.target as Element).closest("button, a")) {
            openPreview({ kind: "document", id: doc.id });
          }
        }}
      >
        <button
          type="button"
          className="file-row-main"
          title={doc.name}
          onClick={() => openPreview({ kind: "document", id: doc.id })}
        >
          <DocBadge name={doc.name} size="sm" />
          <span className="file-row-meta">
            <strong>{doc.name}</strong>
            {doc.role === "template" && (
              <small
                className="library-document-role"
                data-role={doc.role}
              >
                {documentRoleLabels[doc.role]}
              </small>
            )}
          </span>
        </button>
        {rowHasCat && (
          <span
            className="library-document-category"
            title={[category, summary].filter(Boolean).join("\n")}
          >
            {category && <span>{category}</span>}
            {summary && <span>{summary}</span>}
          </span>
        )}
        <div className="library-file-actions">
          {/\.(docx|xlsx)$/i.test(doc.name) && (
            <button
              type="button"
              className="library-fill-action"
              onClick={() => onFillTemplate(doc.id)}
            >
              去填表
            </button>
          )}
          <a
            className="icon-button library-file-action"
            href={`${scope.base}/documents/${encodeURIComponent(doc.id)}/download`}
            aria-label={`下载原件 ${doc.name}`}
            title="下载原件"
          >
            <Download className="icon-sm" />
          </a>
          <button
            type="button"
            className="icon-button library-file-action library-delete-action"
            aria-label={`删除 ${doc.name}`}
            title="删除"
            disabled={active}
            onClick={() =>
              requestRemoval({
                kind: "document",
                id: doc.id,
                name: doc.name,
              })
            }
          >
            <Trash2 className="icon-sm" />
          </button>
        </div>
      </div>
    );
  }

  function dragEnter(event: DragEvent<HTMLElement>) {
    if (event.dataTransfer.types.includes("Files")) fileDragDepth.current += 1;
  }

  function dragOver(event: DragEvent<HTMLElement>) {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = canDrop ? "copy" : "none";
    if (canDrop) setDraggingFiles(true);
  }

  function dragLeave(event: DragEvent<HTMLElement>) {
    fileDragDepth.current = Math.max(0, fileDragDepth.current - 1);
    if (
      event.relatedTarget instanceof Node
        ? event.currentTarget.contains(event.relatedTarget)
        : fileDragDepth.current > 0
    ) {
      return;
    }
    fileDragDepth.current = 0;
    setDraggingFiles(false);
  }

  function drop(event: DragEvent<HTMLElement>) {
    const { files, types } = event.dataTransfer;
    if (!files.length && !types.includes("Files")) return;
    event.preventDefault();
    fileDragDepth.current = 0;
    setDraggingFiles(false);
    if (canDrop && files.length) onUpload(files, dropRole);
  }

  return (
    <section
      className="library page-scroll"
      onDragEnter={dragEnter}
      onDragOver={dragOver}
      onDragLeave={dragLeave}
      onDrop={drop}
    >
      <div className="page-heading library-heading">
        <h1>资料库</h1>
        {searchAction}
        <div className="heading-actions">
          {showingExtractions ? (
            extractions.length > 0 && (
              <a className="primary" href={`${scope.base}/extractions/export`}>
                <Download className="icon-md" />
                导出 Excel
              </a>
            )
          ) : (
            <>
              <button
                type="button"
                className="primary"
                disabled={uploadBlocked}
                onClick={pickSource}
              >
                {uploading ? (
                  <LoaderCircle className="spin icon-md" />
                ) : (
                  <Upload className="icon-md" />
                )}
                上传文件
              </button>
              <button
                type="button"
                className="secondary"
                disabled={uploadBlocked}
                onClick={() => setPasteOpen(true)}
              >
                <ClipboardPaste className="icon-md" />
                粘贴文本
              </button>
              {!hasDocuments && (
                <button
                  type="button"
                  className="secondary"
                  disabled={uploadBlocked}
                  onClick={seedCampusSamples}
                >
                  {seeding && (
                    <LoaderCircle className="spin icon-md" />
                  )}
                  {seeding ? "导入中…" : "导入示例"}
                </button>
              )}
            </>
          )}
        </div>
      </div>
      <div className="library-toolbar">
        <div className="tabs" role="group" aria-label="资料库筛选">
          {filters.map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={docFilter === id ? "active" : ""}
              aria-pressed={docFilter === id}
              onClick={() => {
                setDraggingFiles(false);
                setDocFilter(id);
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="library-tools">
          {(docQuery || listCount >= 6) && (
            <label className="search">
              <ListFilter className="icon-md" aria-hidden="true" />
              <input
                type="search"
                placeholder="过滤当前列表…"
                aria-label="过滤当前列表"
                value={docQuery}
                onChange={(event) => setDocQuery(event.target.value)}
              />
            </label>
          )}
          {!showingExtractions && (
            <button
              type="button"
              className="library-classify"
              disabled={
                !hasDocuments ||
                checkingClassification ||
                isClassifying ||
                uploadBlocked
              }
              onClick={onClassify}
            >
              {isClassifying ? (
                <LoaderCircle className="spin icon-sm" />
              ) : (
                <Sparkles className="icon-sm" />
              )}
              {isClassifying ? "分类中…" : "智能分类"}
            </button>
          )}
        </div>
      </div>

      {showingExtractions ? (
        <div className="file-table">
          {filteredExtractions.length > 0 ? (
            <>
              <div className="extraction-row extraction-head">
                <span>字段</span>
                <span>内容</span>
                <span>类型</span>
                <span>来源</span>
                <span />
              </div>
              {filteredExtractions.map((rec) => (
                <div className="extraction-row" key={rec.id}>
                  <div className="extraction-field">
                    <strong>{rec.field_name}</strong>
                    {rec.record_group && <small>{rec.record_group}</small>}
                  </div>
                  <div className="extraction-value">{rec.field_value}</div>
                  <div className="extraction-type">
                    <span className="type-pill">
                      {dataTypeNames[rec.data_type] || rec.data_type}
                    </span>
                  </div>
                  {rec.document_id === "task_input" ? (
                    <InstructionCitation scope={scope} source={rec} />
                  ) : (
                    <button
                      className="extraction-source"
                      title={`${rec.document_name}\n${rec.quote}`}
                      onClick={() =>
                        openPreview({
                          kind: "document",
                          id: rec.document_id,
                          address: rec.address,
                        })
                      }
                    >
                      <FileText className="icon-sm" />
                      <span>{rec.document_name}</span>
                    </button>
                  )}
                  <button
                    className="icon-button row-delete"
                    aria-label={`删除提取记录 ${rec.field_name}`}
                    title="删除"
                    onClick={() =>
                      requestRemoval({
                        kind: "extraction",
                        id: rec.id,
                        name: rec.field_name,
                      })
                    }
                  >
                    <Trash2 className="icon-sm" />
                  </button>
                </div>
              ))}
            </>
          ) : (
            <div className="table-empty">
              {extractions.length ? "无匹配记录" : "暂无提取记录"}
            </div>
          )}
        </div>
      ) : showingSessions ? (
        <div className="library-drop-zone">
          {filteredSessionGroups.length > 0 || filteredUnlinkedDocs.length > 0 ? (
            <div className="library-session-groups">
              {filteredSessionGroups.map((group) => {
                const groupHasCat = group.items.some(({ category, summary }) =>
                  Boolean(category || summary),
                );
                return (
                  <section
                    className="library-session-group"
                    key={group.id}
                    aria-label={group.title}
                  >
                    <div className="library-session-head">
                      <div className="library-session-title">
                        <FolderGit2 className="icon-sm" aria-hidden="true" />
                        <h2>{group.title}</h2>
                      </div>
                      <span className="library-session-meta">
                        {group.task_count} 轮任务 · {group.items.length} 份关联文件
                      </span>
                    </div>
                    <div className={`file-table${groupHasCat ? " has-categories" : ""}`}>
                      {group.items.map(({ doc, category, summary }) =>
                        renderDocumentRow(doc, category, summary, groupHasCat),
                      )}
                    </div>
                  </section>
                );
              })}
              {filteredUnlinkedDocs.length > 0 && (
                <section className="library-session-group" aria-label="未归属会话文件">
                  <div className="library-session-head">
                    <div className="library-session-title">
                      <FileText className="icon-sm" aria-hidden="true" />
                      <h2>未归属会话文件</h2>
                    </div>
                    <span className="library-session-meta">
                      {filteredUnlinkedDocs.length} 份备用资料
                    </span>
                  </div>
                  {(() => {
                    const unlinkedHasCat = filteredUnlinkedDocs.some(
                      ({ category, summary }) => Boolean(category || summary),
                    );
                    return (
                      <div className={`file-table${unlinkedHasCat ? " has-categories" : ""}`}>
                        {filteredUnlinkedDocs.map(({ doc, category, summary }) =>
                          renderDocumentRow(doc, category, summary, unlinkedHasCat),
                        )}
                      </div>
                    );
                  })()}
                </section>
              )}
            </div>
          ) : (
            <div className="table-empty">
              {visibleDocs.length ? "暂无匹配的会话关联文件" : "暂无文件"}
            </div>
          )}
          {draggingFiles && canDrop && (
            <div className="library-drop-glass" role="status">
              <div>
                <Upload className="icon-lg" aria-hidden="true" />
                松手上传文件
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="library-drop-zone">
          <div
            className={`file-table${hasCategories ? " has-categories" : ""}`}
          >
            {filteredDocs.length > 0 && (
              <div className="library-file-head library-file-grid">
                <span>文件名</span>
                {hasCategories && <span>类别</span>}
              </div>
            )}
            {filteredDocs.map(({ doc, category, summary }) =>
              renderDocumentRow(doc, category, summary, hasCategories),
            )}
            {!filteredDocs.length && (
              <div className="table-empty">
                {visibleDocs.length ? "无匹配文件" : "暂无文件"}
              </div>
            )}
          </div>
          {draggingFiles && canDrop && (
            <div className="library-drop-glass" role="status">
              <div>
                <Upload className="icon-lg" aria-hidden="true" />
                松手上传文件
              </div>
            </div>
          )}
        </div>
      )}
      {pasteOpen && (
        <PasteTextDialog
          busy={uploadBlocked}
          onClose={() => setPasteOpen(false)}
          onSave={(files) => onUpload(files, "source")}
        />
      )}
    </section>
  );
}
