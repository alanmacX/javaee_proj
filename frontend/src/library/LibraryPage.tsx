import {
  Download,
  FileText,
  LoaderCircle,
  MessageSquare,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { useState, type ReactNode } from "react";

import type { Doc, ExtractionRecord } from "../api";
import type { OpenPreview } from "../preview/usePreview";
import { dataTypeNames, DocBadge } from "./documentLabels";
import type { LibraryRemoval } from "./useLibraryActions";

const filters = [
  ["all", "全部"],
  ["source", "资料"],
  ["template", "待填表格"],
  ["extractions", "提取记录"],
] as const;
type DocFilter = (typeof filters)[number][0];

type LibraryProps = {
  base: string;
  docs: Doc[];
  templates: Doc[];
  sources: Doc[];
  extractions: ExtractionRecord[];
  memoryDocuments: Set<string>;
  uploading: boolean;
  seeding: boolean;
  active: boolean;
  openPreview: OpenPreview;
  requestRemoval: (target: LibraryRemoval) => void;
  seedCampusSamples: () => void;
  pickTemplate: () => void;
  pickSource: () => void;
  searchAction: ReactNode;
};

export function LibraryPage({
  base,
  docs,
  templates,
  sources,
  extractions,
  memoryDocuments,
  uploading,
  seeding,
  active,
  openPreview,
  requestRemoval,
  seedCampusSamples,
  pickTemplate,
  pickSource,
  searchAction,
}: LibraryProps) {
  const [docQuery, setDocQuery] = useState("");
  const [docFilter, setDocFilter] = useState<DocFilter>("all");
  const query = docQuery.trim().toLowerCase();
  const visibleDocs = docs.filter(
    (d) =>
      !memoryDocuments.has(d.id) &&
      (docFilter === "all" || d.role === docFilter),
  );
  const filteredDocs = visibleDocs.filter((doc) =>
    doc.name.toLowerCase().includes(query),
  );

  const filteredExtractions = extractions.filter(
    (item) =>
      item.field_name.toLowerCase().includes(query) ||
      item.field_value.toLowerCase().includes(query) ||
      item.record_group.toLowerCase().includes(query) ||
      item.document_name.toLowerCase().includes(query),
  );
  const showingExtractions = docFilter === "extractions";
  const searchLabel = showingExtractions ? "筛选提取记录" : "筛选文件";
  return (
    <section className="library page-scroll">
      <div className="page-heading">
        <h1>资料库</h1>
        <div className="heading-actions">
          {searchAction}
          {showingExtractions ? (
            extractions.length > 0 && (
              <a className="primary" href={`${base}/extractions/export`}>
                <Download size="var(--icon-md)" />
                导出 Excel
              </a>
            )
          ) : (
            <>
              {!sources.length && !templates.length && (
                <button
                  className="secondary"
                  disabled={seeding || uploading}
                  onClick={seedCampusSamples}
                >
                  {seeding && (
                    <LoaderCircle size="var(--icon-md)" className="spin" />
                  )}
                  {seeding ? "导入中…" : "导入示例"}
                </button>
              )}
              <button
                className="primary"
                disabled={uploading || seeding}
                onClick={() =>
                  docFilter === "template" ? pickTemplate() : pickSource()
                }
              >
                {uploading ? (
                  <LoaderCircle size="var(--icon-md)" className="spin" />
                ) : (
                  <Upload size="var(--icon-md)" />
                )}
                {uploading
                  ? "上传中…"
                  : docFilter === "template"
                    ? "上传待填表格"
                    : "上传资料"}
              </button>
            </>
          )}
        </div>
      </div>
      <div className="library-toolbar">
        <div className="tabs" role="group" aria-label="资料库筛选">
          {filters.map(([id, label]) => (
            <button
              key={id}
              className={docFilter === id ? "active" : ""}
              aria-pressed={docFilter === id}
              onClick={() => setDocFilter(id)}
            >
              {label}
            </button>
          ))}
        </div>
        {(Boolean(docQuery) ||
          (showingExtractions
            ? extractions.length > 0
            : visibleDocs.length > 0)) && (
          <label className="search">
            <Search size="var(--icon-md)" />
            <input
              type="search"
              placeholder={searchLabel}
              aria-label={searchLabel}
              value={docQuery}
              onChange={(e) => setDocQuery(e.target.value)}
            />
          </label>
        )}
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
                    <span className="extraction-source" title={rec.quote}>
                      <MessageSquare size="var(--icon-sm)" />
                      本次指令
                    </span>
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
                      <FileText size="var(--icon-sm)" />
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
                    <Trash2 size="var(--icon-sm)" />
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
      ) : (
        <div className="file-table">
          {filteredDocs.length > 0 && (
            <div className="file-table-head with-actions">
              <span>文件名</span>
              <span>类别</span>
              <span>格式</span>
              <span />
            </div>
          )}
          {filteredDocs.map((doc) => (
            <div
              className="file-row-entry"
              key={doc.id}
              onClick={(event) => {
                if (!(event.target as Element).closest("button")) {
                  openPreview({ kind: "document", id: doc.id });
                }
              }}
            >
              <button
                className="file-row-main"
                title={doc.name}
                onClick={() => openPreview({ kind: "document", id: doc.id })}
              >
                <DocBadge name={doc.name} size="sm" />
                <span className="file-row-meta">
                  <strong>{doc.name}</strong>
                </span>
              </button>
              <span className="doc-category" title={doc.doc_type}>
                {doc.doc_type ||
                  (doc.role === "template" ? "待填表格" : "资料")}
              </span>
              <span className="doc-format">
                {doc.name.split(".").at(-1)?.toUpperCase()}
              </span>
              <button
                className="icon-button row-delete"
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
                <Trash2 size="var(--icon-sm)" />
              </button>
            </div>
          ))}
          {!filteredDocs.length && (
            <div className="table-empty">
              {visibleDocs.length
                ? "无匹配文件"
                : docFilter === "template"
                  ? "暂无待填表格"
                  : docFilter === "source"
                    ? "暂无资料"
                    : "暂无文件"}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
