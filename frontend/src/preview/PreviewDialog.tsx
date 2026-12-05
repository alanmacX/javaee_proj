import { ArrowLeft, ArrowUp, Download, LoaderCircle, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Doc } from "../api";
import { DocumentContent } from "../DocumentContent";
import { Sheet } from "../Sheet";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { ArtifactGrid } from "./ArtifactGrid";
import { EvidenceReport } from "./EvidenceReport";
import { CiteBar, formatCiteText, type CiteSelection } from "./CiteBar";
import { PreviewPagination } from "./PreviewPagination";
import type { ArtifactReview } from "./useArtifactReview";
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
  artifactReview: ArtifactReview;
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
  artifactReview,
  continueArtifact,
  onUseTemplate,
  onCite,
}: PreviewProps) {
  const [previewTab, setPreviewTab] = useState<
    "original" | "content" | "evidence" | "grid" | null
  >(null);
  const [pageOffset, setOffset] = useState<number | null>(null);
  const [citeSelection, setCiteSelection] = useState<CiteSelection | null>(
    null,
  );
  const { preview, previewError, loading } = usePreviewContent(
    scope,
    target,
    pageOffset,
  );
  const base = scope.base;
  const source =
    target.kind === "document"
      ? docs.find((doc) => doc.id === target.id)
      : undefined;
  const name = preview?.name ?? source?.name;
  const isPdf =
    target.kind === "document" && !!name?.toLowerCase().endsWith(".pdf");
  const documentTab = isPdf && !target.address ? "original" : "content";
  const grids = target.kind === "artifact" ? preview?.grids : undefined;
  const hasGrid = !!grids?.length;
  const tab =
    previewTab ??
    (hasGrid ? "grid" : preview?.report ? "evidence" : documentTab);
  const showOriginal = isPdf && tab === "original";
  const showContent = tab === "content";
  const pdfPage = target.address?.match(/^page:(\d+)\/block:\d+$/)?.[1];
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!preview || !target.address || !showContent) return;
    const elements =
      scroll.current?.querySelectorAll<HTMLElement>("[data-address]");
    const match =
      elements &&
      Array.from(elements).find(
        (node) => node.dataset.address === target.address,
      );
    match?.scrollIntoView({ block: "center" });
  }, [preview, target.address, showContent]);

  return (
    <Sheet kind="preview" onDismiss={closePreview}>
      <section
        className={`preview-dialog${isPdf ? " pdf-preview" : ""}`}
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
            <h2>{name || "加载中…"}</h2>
          </div>
          <button
            className="icon-button"
            aria-label="关闭预览"
            onClick={closePreview}
          >
            <X size="var(--icon-md)" />
          </button>
        </div>
        {(isPdf || preview?.report || hasGrid) && (
          <div className="preview-tabs" role="group" aria-label="视图切换">
            {hasGrid && (
              <button
                aria-pressed={tab === "grid"}
                onClick={() => setPreviewTab("grid")}
              >
                表格
              </button>
            )}
            {isPdf && (
              <button
                aria-pressed={tab === "original"}
                onClick={() => setPreviewTab("original")}
              >
                原件
              </button>
            )}
            <button
              aria-pressed={tab === "content"}
              onClick={() => setPreviewTab("content")}
            >
              {isPdf ? "解析文本" : hasGrid ? "原文块" : "正文"}
            </button>
            {preview?.report && (
              <button
                aria-pressed={tab === "evidence"}
                onClick={() => setPreviewTab("evidence")}
              >
                {preview.report.operations?.length ? "修改记录" : "来源"}
              </button>
            )}
          </div>
        )}
        <div
          className="preview-scroll"
          ref={scroll}
          aria-busy={loading && !showOriginal}
        >
          {showOriginal ? (
            <iframe
              className="pdf-preview-frame"
              title={`${name} · PDF 原件`}
              src={`${base}/documents/${target.id}/download?inline=true${pdfPage ? `#page=${pdfPage}` : ""}`}
              tabIndex={0}
            />
          ) : previewError ? (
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
              {hasGrid && grids && (
                <div hidden={tab !== "grid"}>
                  <ArtifactGrid
                    grids={grids}
                    report={preview.report}
                    docs={docs}
                    initialAddress={target.address}
                    reviewed={artifactReview.reviewedFor(target.id)}
                    onMarkReviewed={(address) =>
                      artifactReview.markReviewed(target.id, address)
                    }
                    onOpenSource={(source, address) =>
                      openPreview(
                        {
                          kind: "document",
                          id: source.document_id,
                          address: source.address,
                        },
                        { ...target, address },
                      )
                    }
                  />
                </div>
              )}
              {preview.report && tab === "evidence" && (
                <EvidenceReport
                  report={preview.report}
                  name={preview.name}
                  docs={docs}
                  target={target}
                  openPreview={openPreview}
                  continueArtifact={continueArtifact}
                />
              )}
              {showContent &&
                (preview.blocks.length ? (
                  <DocumentContent
                    blocks={preview.blocks}
                    highlighted={target.address}
                    asBlocks={hasGrid}
                    selection={citeSelection}
                    onSelect={onCite ? setCiteSelection : undefined}
                  />
                ) : (
                  <p className="panel-empty">
                    {isPdf ? "无可提取文本" : "无内容"}
                  </p>
                ))}
            </>
          )}
        </div>
        {onCite && preview && showContent && preview.blocks.length > 0 && (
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
            {preview && showContent && (
              <PreviewPagination
                offset={preview.offset ?? 0}
                total={preview.total}
                onPage={setOffset}
                loading={loading}
              />
            )}
          </div>
          {source?.role === "template" ? (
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
