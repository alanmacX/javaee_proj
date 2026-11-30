import {
  ArrowLeft,
  ArrowUp,
  ChevronLeft,
  ChevronRight,
  Download,
  LoaderCircle,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Doc } from "../api";
import { DocumentContent } from "../DocumentContent";
import { Sheet } from "../Sheet";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { EvidenceReport } from "./EvidenceReport";
import { CiteBar, formatCiteText, type CiteSelection } from "./CiteBar";
import type { Supplement } from "./useSupplement";
import { usePreviewContent, type OpenPreview, type Target } from "./usePreview";

type PreviewProps = {
  scope: WorkspaceScope;
  target: Target;
  docs: Doc[];
  hasBack: boolean;
  goBack: () => void;
  closePreview: () => void;
  openPreview: OpenPreview;
  continueArtifact: (artifact: Supplement) => void;
  onUseTemplate: (id: string) => void;
  onCite?: (text: string) => void;
};

export function PreviewDialog({
  scope,
  target,
  docs,
  hasBack,
  goBack,
  closePreview,
  openPreview,
  continueArtifact,
  onUseTemplate,
  onCite,
}: PreviewProps) {
  const [previewTab, setPreviewTab] = useState<"content" | "evidence">(
    target.kind === "artifact" ? "evidence" : "content",
  );
  const [pageOffset, setOffset] = useState<number | null>(null);
  const [citeSelection, setCiteSelection] = useState<CiteSelection | null>(
    null,
  );
  const offset = pageOffset ?? 0;
  const { preview, previewError } = usePreviewContent(
    scope,
    target,
    pageOffset,
  );
  const base = scope.base;
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!preview || !target.address) return;
    const elements =
      scroll.current?.querySelectorAll<HTMLElement>("[data-address]");
    const match =
      elements &&
      Array.from(elements).find(
        (node) => node.dataset.address === target.address,
      );
    match?.scrollIntoView({ block: "center" });
  }, [preview, target.address, previewTab]);

  return (
    <Sheet kind="preview" onDismiss={closePreview}>
      <section
        className="preview-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="预览"
      >
        <div className="dialog-heading">
          {hasBack && (
            <button className="icon-button" aria-label="返回" onClick={goBack}>
              <ArrowLeft size="var(--icon-md)" />
            </button>
          )}
          <div>
            <h2>{preview?.name || "加载中…"}</h2>
          </div>
          <button
            className="icon-button"
            aria-label="关闭预览"
            onClick={closePreview}
          >
            <X size="var(--icon-md)" />
          </button>
        </div>
        {preview?.report && (
          <div className="preview-tabs" role="group" aria-label="视图切换">
            <button
              aria-pressed={previewTab === "evidence"}
              onClick={() => setPreviewTab("evidence")}
            >
              {preview.report.operations?.length ? "修改记录" : "来源"}
            </button>
            <button
              aria-pressed={previewTab === "content"}
              onClick={() => setPreviewTab("content")}
            >
              正文
            </button>
          </div>
        )}
        <div className="preview-scroll" ref={scroll}>
          {previewError ? (
            <p role="alert" className="inline-error">
              {previewError}
            </p>
          ) : !preview ? (
            <div className="loading">
              <LoaderCircle className="spin" />
              加载中…
            </div>
          ) : (
            <>
              {preview.report && previewTab === "evidence" && (
                <EvidenceReport
                  report={preview.report}
                  name={preview.name}
                  docs={docs}
                  target={target}
                  openPreview={openPreview}
                  continueArtifact={continueArtifact}
                />
              )}
              {(!preview.report || previewTab === "content") &&
                (preview.blocks.length ? (
                  <DocumentContent
                    blocks={preview.blocks}
                    highlighted={target.address}
                    selection={citeSelection}
                    onSelect={onCite ? setCiteSelection : undefined}
                  />
                ) : (
                  <p className="panel-empty">无内容</p>
                ))}
            </>
          )}
        </div>
        {onCite &&
          preview &&
          (!preview.report || previewTab === "content") &&
          preview.blocks.length > 0 && (
            <CiteBar
              selection={citeSelection}
              onClear={() => setCiteSelection(null)}
              onSubmit={(comment) => {
                if (!citeSelection) return;
                const formatted = formatCiteText(
                  preview.name,
                  target.id,
                  target.kind,
                  citeSelection,
                  comment,
                );
                setCiteSelection(null);
                onCite(formatted);
              }}
            />
          )}
        <div className="preview-footer">
          <div>
            {preview && preview.total > 50 && (
              <>
                <button
                  className="icon-button"
                  aria-label="上一页"
                  disabled={(preview.offset ?? offset) === 0}
                  onClick={() =>
                    setOffset(Math.max(0, (preview.offset ?? offset) - 50))
                  }
                >
                  <ChevronLeft size="var(--icon-md)" />
                </button>
                <span>
                  {(preview.offset ?? offset) + 1}–
                  {Math.min((preview.offset ?? offset) + 50, preview.total)} /{" "}
                  {preview.total}
                </span>
                <button
                  className="icon-button"
                  aria-label="下一页"
                  disabled={(preview.offset ?? offset) + 50 >= preview.total}
                  onClick={() => setOffset((preview.offset ?? offset) + 50)}
                >
                  <ChevronRight size="var(--icon-md)" />
                </button>
              </>
            )}
          </div>
          {target.kind === "document" &&
          docs.find((d) => d.id === target.id)?.role === "template" ? (
            <button
              className="primary"
              onClick={() => onUseTemplate(target.id)}
            >
              填写此表 <ArrowUp size="var(--icon-md)" />
            </button>
          ) : target.kind === "artifact" ? (
            <a
              className="primary"
              href={`${base}/artifacts/${target.id}/download`}
            >
              <Download size="var(--icon-md)" />
              下载
            </a>
          ) : (
            <a
              className="secondary"
              href={`${base}/documents/${target.id}/download`}
            >
              <Download size="var(--icon-md)" />
              下载原文件
            </a>
          )}
        </div>
      </section>
    </Sheet>
  );
}
