import { ArrowLeft, Download, Maximize2, MessageSquare, Minimize2, X } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { AnnotationItem, Citation, Doc } from "../api";
import { DocumentContent } from "../DocumentContent";
import { Loading } from "../workspace/WorkspaceFeedback";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { ArtifactVersions } from "./ArtifactEditControls";
import { ArtifactDownloadButton } from "./ArtifactDownloads";
import { ArtifactGrid } from "./ArtifactGrid";
import { EvidenceReport } from "./EvidenceReport";
import { InspectorFrame } from "./InspectorFrame";
import { MarkdownPreview } from "./MarkdownPreview";
import { PreviewPagination } from "./PreviewPagination";
import { RenderedPagesView, TextAnnotationBar } from "./VisualAnnotationPanel";
import type { ArtifactReview } from "./useArtifactReview";
import {
  supportsArtifactEditing,
  useArtifactEditing,
  type ArtifactDrafts,
} from "./useArtifactEditing";
import { previewPageSize, type Target } from "./usePreview";

export function InspectorArtifact({
  scope,
  docked,
  expanded,
  customWidth,
  onResize,
  target: initialTarget,
  artifactName,
  docs,
  hasBack,
  artifactReview,
  artifactDrafts,
  onOpenSource,
  onOpenTarget,
  onRunAnnotations,
  onBack,
  onToggleExpand,
  onClose,
}: {
  scope: WorkspaceScope;
  docked: boolean;
  expanded?: boolean;
  customWidth?: number | null;
  onResize?: (width: number | null) => void;
  target: Target;
  artifactName?: string;
  docs: Doc[];
  hasBack?: boolean;
  artifactReview: ArtifactReview;
  artifactDrafts: ArtifactDrafts;
  onOpenSource: (source: Citation, target: Target) => void;
  onOpenTarget: (target: Target) => void;
  onRunAnnotations?: (items: AnnotationItem[], target: Target, targetName: string) => void;
  onBack: () => void;
  onToggleExpand: () => void;
  onClose: () => void;
}) {
  const titleId = useId();
  const [previewTab, setPreviewTab] = useState<
    "original" | "rendered" | "markdown" | "content" | "evidence" | "grid" | null
  >(null);
  const [showTextAnnotations, setShowTextAnnotations] = useState(false);
  const [drawMode, setDrawMode] = useState(false);
  const [annotationCount, setAnnotationCount] = useState(0);
  const [offset, setOffset] = useState<number | null>(null);
  const [missingFocus, setMissingFocus] = useState(
    initialTarget.showMissing ? 1 : 0,
  );
  const {
    target,
    preview,
    previewError,
    loading,
    versions,
    version,
    selectVersion,
    edit,
    saving,
  } = useArtifactEditing(scope, initialTarget, offset, artifactDrafts);

  const source =
    target.kind === "document"
      ? docs.find((doc) => doc.id === target.id)
      : undefined;
  const name =
    preview?.name ??
    version?.name ??
    source?.name ??
    artifactName ??
    (target.kind === "document" ? "资料预览" : "生成文件预览");
  const lowerName = name.toLowerCase();
  const isPdf = target.kind === "document" && lowerName.endsWith(".pdf");
  const isImage = /\.(png|jpe?g)$/i.test(lowerName);
  const supportsRender = /\.(pdf|docx|xlsx|png|jpe?g)$/i.test(lowerName);
  const isMarkdown = lowerName.endsWith(".md");
  const original = docs.find(
    ({ id }) =>
      id === (preview?.report?.document_id ?? preview?.report?.template_id),
  );
  const grids = target.kind === "artifact" ? preview?.grids : undefined;
  const hasGrid = !!grids?.length;
  const isEditableArtifact =
    target.kind === "artifact" && supportsArtifactEditing(name);
  const hasGridView =
    hasGrid || (isEditableArtifact && !!preview?.report?.missing?.length);

  const documentTab =
    isImage
      ? "rendered"
      : isPdf && !target.address
        ? "original"
        : isMarkdown && !target.address
          ? "markdown"
          : "content";
  const tab =
    previewTab ??
    (hasGridView
      ? "grid"
      : isImage
        ? "rendered"
        : isMarkdown && !target.address
          ? "markdown"
          : preview?.report
            ? "evidence"
            : documentTab);

  const showOriginal = isPdf && tab === "original";
  const showRendered = supportsRender && tab === "rendered";
  const showMarkdown = isMarkdown && tab === "markdown";
  const showContent = tab === "content";
  const handleCountChange = useCallback((count: number) => setAnnotationCount(count), []);
  const downloadUrl =
    target.kind === "artifact"
      ? `${scope.base}/artifacts/${target.id}/download`
      : `${scope.base}/documents/${target.id}/download`;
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

  useEffect(() => {
    if (!docked || !expanded) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || saving) return;
      const tag = document.activeElement?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      onToggleExpand();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [docked, expanded, saving, onToggleExpand]);

  const showTabs =
    hasGridView ||
    !!preview?.report ||
    isPdf ||
    isMarkdown ||
    supportsRender ||
    showTextAnnotations;

  const annotationActive = supportsRender
    ? showRendered && drawMode
    : showTextAnnotations;

  function triggerAnnotationMode() {
    if (supportsRender) {
      if (edit && !edit.commitPending()) return;
      if (tab !== "rendered") {
        setPreviewTab("rendered");
        setDrawMode(true);
      } else {
        setDrawMode((prev) => !prev);
      }
      return;
    }
    setShowTextAnnotations((old) => !old);
  }

  return (
    <InspectorFrame
      docked={docked}
      onClose={onClose}
      busy={saving}
      labelledBy={titleId}
      preview
      expanded={expanded}
      customWidth={customWidth}
      onResize={onResize}
    >
      <div className="inspector-header dialog-heading">
        <button
          className="icon-button"
          aria-label={hasBack ? "返回上一份文件" : "返回列表"}
          onClick={onBack}
          disabled={saving}
        >
          <ArrowLeft className="icon-md" />
        </button>
        <div>
          <h2 id={titleId} title={name}>
            {name}
          </h2>
        </div>
        <button
          className="icon-button"
          aria-label={supportsRender ? "框选批注" : "文档批注"}
          aria-pressed={annotationActive}
          title={
            annotationCount > 0
              ? `框选批注 (${annotationCount})`
              : supportsRender
                ? "框选批注"
                : "文档批注"
          }
          onClick={triggerAnnotationMode}
          disabled={saving}
        >
          <MessageSquare className="icon-md" />
        </button>
        {target.kind === "artifact" ? (
          <ArtifactDownloadButton
            id={target.id}
            name={name}
            iconOnly
            className="icon-button"
            label={
              version && versions.length > 1 ? `下载 v${version.version}` : "下载"
            }
          />
        ) : (
          <a
            className="icon-button"
            href={downloadUrl}
            aria-label="下载原件"
            title="下载原件"
          >
            <Download className="icon-md" />
          </a>
        )}
        <button
          className="icon-button"
          aria-label={docked && expanded ? "还原分栏视图" : "展开占满窗口"}
          title={docked && expanded ? "还原分栏视图" : "展开占满窗口"}
          onClick={onToggleExpand}
          disabled={saving}
        >
          {docked && expanded ? (
            <Minimize2 className="icon-md" />
          ) : (
            <Maximize2 className="icon-md" />
          )}
        </button>
        <button
          className="icon-button"
          aria-label="关闭面板"
          onClick={onClose}
          disabled={saving}
        >
          <X className="icon-md" />
        </button>
      </div>
      {target.kind === "artifact" && (
        <ArtifactVersions
          versions={versions}
          original={
            original && {
              name: original.name,
              open: () => onOpenTarget({ kind: "document", id: original.id }),
            }
          }
          activeId={target.id}
          saving={saving}
          onSelect={(id) => {
            setPreviewTab(null);
            setOffset(null);
            setMissingFocus(0);
            selectVersion(id);
          }}
        />
      )}
      {preview?.report?.partial && (
        <p className="sheet-context" role="status">
          {preview.report.partial_reason ||
            "任务未完成，已生成文件保留；继续处理前请核对内容"}
        </p>
      )}
      {showTabs && (
        <div className="preview-tabs" role="group" aria-label="视图切换">
          {hasGridView && (
            <button
              aria-pressed={tab === "grid"}
              onClick={() => setPreviewTab("grid")}
              disabled={saving}
            >
              {hasGrid ? "表格" : "待补项"}
            </button>
          )}
          {isPdf && (
            <button
              aria-pressed={tab === "original"}
              onClick={() => {
                if (edit && !edit.commitPending()) return;
                setPreviewTab("original");
              }}
              disabled={saving}
            >
              原件
            </button>
          )}
          {supportsRender && (
            <button
              aria-pressed={tab === "rendered"}
              onClick={() => {
                if (edit && !edit.commitPending()) return;
                setPreviewTab("rendered");
              }}
              disabled={saving}
            >
              {isImage ? "图像与批注" : "页面与批注"}
            </button>
          )}
          {isMarkdown && (
            <button
              aria-pressed={tab === "markdown"}
              onClick={() => {
                if (edit && !edit.commitPending()) return;
                setPreviewTab("markdown");
              }}
              disabled={saving}
            >
              排版预览
            </button>
          )}
          {!isImage && (
            <button
              aria-pressed={tab === "content"}
              onClick={() => {
                if (edit && !edit.commitPending()) return;
                setPreviewTab("content");
              }}
              disabled={saving}
            >
              {isPdf || isMarkdown ? "解析文本" : hasGrid ? "原文块" : "正文"}
            </button>
          )}
          {preview?.report && (
            <button
              aria-pressed={tab === "evidence"}
              onClick={() => {
                if (edit && !edit.commitPending()) return;
                setPreviewTab("evidence");
              }}
              disabled={saving}
            >
              {preview.report.operations?.length ? "修改记录" : "来源"}
            </button>
          )}
        </div>
      )}
      <div
        className="inspector-content inspector-artifact-content"
        ref={scroll}
        aria-busy={loading && !showOriginal && !showMarkdown && !showRendered}
      >
        {!supportsRender && showTextAnnotations && (
          <TextAnnotationBar
            scope={scope}
            targetKind={target.kind}
            targetId={target.id}
            onCountChange={handleCountChange}
            onRunAnnotations={(items) => onRunAnnotations?.(items, target, name)}
          />
        )}
        {showOriginal ? (
          <iframe
            className="pdf-preview-frame"
            title={`${name} · PDF 原件`}
            src={`${downloadUrl}?inline=true${pdfPage ? `#page=${pdfPage}` : ""}`}
            tabIndex={0}
          />
        ) : showRendered ? (
          <RenderedPagesView
            scope={scope}
            targetKind={target.kind}
            targetId={target.id}
            name={name}
            initialPage={pdfPage ? Number(pdfPage) : 1}
            drawMode={drawMode}
            onDrawModeChange={setDrawMode}
            onCountChange={handleCountChange}
            onRunAnnotations={(items) => onRunAnnotations?.(items, target, name)}
          />
        ) : showMarkdown ? (
          <MarkdownPreview url={downloadUrl} name={name} />
        ) : previewError ? (
          <p role="alert" className="inline-error">
            {previewError}
          </p>
        ) : !preview ? (
          <Loading />
        ) : (
          <>
            {hasGridView && (
              <div hidden={tab !== "grid"}>
                <ArtifactGrid
                  scope={scope}
                  key={target.id}
                  grids={grids ?? []}
                  report={preview.report}
                  docs={docs}
                  initialAddress={target.address}
                  initialSlotIndex={target.slot_index}
                  missingAddresses={preview.missing_addresses}
                  missingTargets={preview.missing_targets}
                  missingUnlocated={preview.missing_unlocated}
                  missingFocus={missingFocus}
                  edit={edit}
                  reviewed={artifactReview.reviewedFor(target.id)}
                  onMarkReviewed={(address) =>
                    artifactReview.markReviewed(target.id, address)
                  }
                  onOpenSource={(src, address) => {
                    if (!saving) onOpenSource(src, { ...target, address });
                  }}
                />
              </div>
            )}
            {tab === "evidence" && preview.report && (
              <EvidenceReport
                scope={scope}
                report={preview.report}
                name={preview.name}
                docs={docs}
                target={target}
                openPreview={onOpenTarget}
                onFillMissing={
                  hasGridView
                    ? () => {
                        setPreviewTab("grid");
                        setMissingFocus((v) => v + 1);
                      }
                    : undefined
                }
              />
            )}
            {tab === "content" &&
              (preview.blocks.length ? (
                <DocumentContent
                  key={`${target.id}-${preview.offset}`}
                  blocks={preview.blocks}
                  highlighted={target.address}
                  asBlocks={hasGrid}
                />
              ) : (
                <p className="panel-empty">无内容</p>
              ))}
          </>
        )}
      </div>
      {preview &&
        preview.total > previewPageSize &&
        tab === "content" && (
          <div className="inspector-preview-pagination">
            <PreviewPagination
              offset={preview.offset ?? 0}
              total={preview.total}
              onPage={setOffset}
              loading={loading}
            />
          </div>
        )}
    </InspectorFrame>
  );
}
