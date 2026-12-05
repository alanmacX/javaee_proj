import {
  Download,
  FileText,
  MessageSquare,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { useState, type ReactNode } from "react";

import type { Doc, ExtractionRecord } from "../api";
import type { OpenPreview } from "../preview/usePreview";
import { dataTypeNames, DocBadge } from "./documentLabels";

type LibraryProps = {
  base: string;
  docs: Doc[];
  templates: Doc[];
  sources: Doc[];
  extractions: ExtractionRecord[];
  memoryDocuments: Set<string>;
  uploading: boolean;
  deleting: string;
  seeding: boolean;
  active: boolean;
  openPreview: OpenPreview;
  deleteDocument: (doc: Doc) => void;
  removeExtraction: (id: string) => void;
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
  deleting,
  seeding,
  active,
  openPreview,
  deleteDocument,
  removeExtraction,
  seedCampusSamples,
  pickTemplate,
  pickSource,
  searchAction,
}: LibraryProps) {
  const [docQuery, setDocQuery] = useState("");
  const [docFilter, setDocFilter] = useState("all");
  const filteredDocs = docs.filter(
    (d) =>
      !memoryDocuments.has(d.id) &&
      d.name.toLowerCase().includes(docQuery.toLowerCase()) &&
      (docFilter === "all" || d.role === docFilter),
  );

  const filteredExtractions = extractions.filter((item) => {
    const q = docQuery.toLowerCase();
    if (!q) return true;
    return (
      item.field_name.toLowerCase().includes(q) ||
      item.field_value.toLowerCase().includes(q) ||
      item.record_group.toLowerCase().includes(q) ||
      item.document_name.toLowerCase().includes(q)
    );
  });
  return (
    <section className="library page-scroll">
      <div className="page-heading">
        <h1>资料库</h1>
        <div className="heading-actions">
          {searchAction}
          {docFilter === "extractions" ? (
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
                  {seeding ? "导入中…" : "导入示例"}
                </button>
              )}
              <button
                className="primary"
                disabled={uploading}
                onClick={() =>
                  docFilter === "template" ? pickTemplate() : pickSource()
                }
              >
                <Upload size="var(--icon-md)" />
                {uploading
                  ? "上传中…"
                  : docFilter === "template"
                    ? "上传表格"
                    : "上传资料"}
              </button>
            </>
          )}
        </div>
      </div>
      <div className="library-toolbar">
        <div className="tabs">
          {[
            ["all", "全部"],
            ["source", "资料"],
            ["template", "表格"],
            ["extractions", "提取记录"],
          ].map(([id, label]) => (
            <button
              key={id}
              className={docFilter === id ? "active" : ""}
              onClick={() => setDocFilter(id)}
            >
              {label}
            </button>
          ))}
        </div>
        {(Boolean(docQuery) ||
          (docFilter === "extractions"
            ? extractions.length > 0
            : docs.some(
                (d) =>
                  !memoryDocuments.has(d.id) &&
                  (docFilter === "all" || d.role === docFilter),
              ))) && (
          <label className="search">
            <Search size="var(--icon-md)" />
            <input
              placeholder="搜索"
              value={docQuery}
              onChange={(e) => setDocQuery(e.target.value)}
            />
          </label>
        )}
      </div>

      {docFilter === "extractions" ? (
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
                  <div>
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
                      title={rec.quote}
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
                    aria-label={`删除 ${rec.field_name}`}
                    title="删除"
                    onClick={() => removeExtraction(rec.id)}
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
                onClick={() => openPreview({ kind: "document", id: doc.id })}
              >
                <DocBadge name={doc.name} size="sm" />
                <span className="file-row-meta">
                  <strong>{doc.name}</strong>
                </span>
              </button>
              <span className="doc-category">
                {doc.doc_type ||
                  (doc.role === "template" ? "表格模板" : "资料")}
              </span>
              <span className="doc-format">
                {doc.name.split(".").at(-1)?.toUpperCase()}
              </span>
              <button
                className="icon-button row-delete"
                aria-label={`删除 ${doc.name}`}
                title="删除"
                disabled={!!active || !!deleting}
                onClick={() => deleteDocument(doc)}
              >
                <Trash2 size="var(--icon-sm)" />
              </button>
            </div>
          ))}
          {!filteredDocs.length && (
            <div className="table-empty">
              {docs.length ? "无匹配文件" : "暂无文件"}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
