import { ArrowLeft, ArrowUp, Download, MessageSquare, X } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { Doc, Memory } from "../api";
import { DocumentContent } from "../DocumentContent";
import { Sheet } from "../Sheet";
import { Loading } from "../workspace/WorkspaceFeedback";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { ArtifactVersions } from "./ArtifactEditControls";
import { ArtifactDownloadButton } from "./ArtifactDownloads";
import { ArtifactGrid } from "./ArtifactGrid";
import { EvidenceReport } from "./EvidenceReport";
import { MarkdownPreview } from "./MarkdownPreview";
import { MemorySuggestions } from "./MemorySuggestions";
import { CiteBar, formatCiteText, type CiteSelection } from "./CiteBar";
import { PreviewPagination } from "./PreviewPagination";
import { RenderedPagesView, TextAnnotationBar } from "./VisualAnnotationPanel";
import {
  supportsArtifactEditing,
  useArtifactEditing,
  type ArtifactDrafts,
} from "./useArtifactEditing";
import type { ArtifactReview } from "./useArtifactReview";
import type { Supplement } from "./useSupplement";
import type { OpenPreview, Target } from "./usePreview";

type PreviewProps = {
  scope: WorkspaceScope;
  target: Target;
  docs: Doc[];
  memories: Memory[];
  templates: Doc[];
  hasBack: boolean;
  goBack: () => void;
  closePreview: () => void;
  openPreview: OpenPreview;
  artifactReview: ArtifactReview;
  artifactDrafts: ArtifactDrafts;
  continueArtifact: (artifact: Supplement) => void;
  onUseTemplate: (id: string) => void;
  onMemoriesSaved: (count: number) => void;
  onCite?: (text: string) => void;
};

export function PreviewDialog({
  scope,
  target: initialTarget,
  docs,
  memories,
  templates,
  hasBack,
  goBack,
  closePreview,
  openPreview,
  artifactReview,
  artifactDrafts,
  continueArtifact,
  onUseTemplate,
  onMemoriesSaved,
  onCite,
}: PreviewProps) {
  const titleId = useId();
  const [previewTab, setPreviewTab] = useState<
    "original" | "rendered" | "markdown" | "content" | "evidence" | "grid" | null
  >(null);
  const [showAnnotations, setShowAnnotations] = useState(false);
  const [drawMode, setDrawMode] = useState(false);
  const [annotationCount, setAnnotationCount] = useState(0);
  const [pageOffset, setOffset] = useState<number | null>(null);
  const [missingFocus, setMissingFocus] = useState(
    initialTarget.showMissing ? 1 : 0,
  );
  const [citation, setCitation] = useState<{
    targetId: string;
    selection: CiteSelection;
  } | null>(null);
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
  } = useArtifactEditing(scope, initialTarget, pageOffset, artifactDrafts);
  const citeSelection =
    citation?.targetId === target.id ? citation.selection : null;
  function setCiteSelection(selection: CiteSelection | null) {
    setCitation(selection && { targetId: target.id, selection });
  }
  const base = scope.base;
  const source =
    target.kind === "document"
      ? docs.find((doc) => doc.id === target.id)
      : undefined;
  const name = preview?.name ?? version?.name ?? source?.name;
  const isPdf =
    target.kind === "document" && !!name?.toLowerCase().endsWith(".pdf");
  const isImage = !!name && /\.(png|jpe?g)$/i.test(name);
  const supportsRender = !!name && /\.(pdf|docx|xlsx|png|jpe?g)$/i.test(name);
  const isMarkdown = !!name?.toLowerCase().endsWith(".md");
  const documentTab =
    isImage
      ? "rendered"
      : isPdf && !target.address
        ? "original"
        : isMarkdown && !target.address
          ? "markdown"
          : "content";
  const original = docs.find(({ id }) =>
    id === (preview?.report?.document_id ?? preview?.report?.template_id),
  );
  const grids = target.kind === "artifact" ? preview?.grids : undefined;
  const hasGrid = !!grids?.length;
  const isEditableArtifact =
    target.kind === "artifact" && !!name && supportsArtifactEditing(name);
  const hasGridView =
    hasGrid || (isEditableArtifact && !!preview?.report?.missing?.length);
  const tab =
    previewTab ??
    (hasGridView
      ? "grid"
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
  const markdownUrl =
    target.kind === "artifact"
      ? `${base}/artifacts/${target.id}/download`
      : `${base}/documents/${target.id}/download`;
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
    <Sheet kind="preview" onDismiss={closePreview} busy={saving}>
      <section
        className={`preview-dialog${isPdf ? " pdf-preview" : ""}${isEditableArtifact ? " artifact-preview" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="dialog-heading">
          {hasBack && (
            <button
              className="icon-button"
              aria-label="返回"
              onClick={goBack}
              disabled={saving}
            >
              <ArrowLeft className="icon-md" />
            </button>
          )}
          <div>
            <h2 id={titleId} title={name}>
              {name ??
                (target.kind === "artifact" ? "生成文件预览" : "文件预览")}
            </h2>
          </div>
          <button
            className="icon-button"
            aria-label="关闭预览"
            onClick={closePreview}
            disabled={saving}
          >
            <X className="icon-md" />
          </button>
        </div>
        <ArtifactVersions
          versions={versions}
          original={original && { name: original.name, open: () => openPreview({ kind: "document", id: original.id }, target) }}
          activeId={target.id}
          saving={saving}
          onSelect={(id) => {
            if (edit && !edit.commitPending()) return;
            setCiteSelection(null);
            setOffset(null);
            setPreviewTab(null);
            setMissingFocus(0);
            selectVersion(id);
          }}
          onContinue={
            target.kind === "artifact" && preview?.report && name
              ? () =>
                  continueArtifact({
                    id: target.id,
                    name,
                    report: preview.report!,
                    conversation_id: target.conversation_id,
                  })
              : undefined
          }
        />
        {preview?.report?.partial && (
          <p className="sheet-context" role="status">
            {preview.report.partial_reason ||
              "任务未完成，已生成文件保留；继续处理前请核对内容"}
          </p>
        )}
        {(supportsRender || isMarkdown || preview?.report || hasGridView) && (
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
                页面渲染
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
            <button
              aria-pressed={supportsRender ? tab === "rendered" && drawMode : showAnnotations}
              onClick={() => {
                if (supportsRender) {
                  if (tab !== "rendered") {
                    if (edit && !edit.commitPending()) return;
                    setPreviewTab("rendered");
                    setDrawMode(true);
                  } else {
                    setDrawMode((old) => !old);
                  }
                } else {
                  setShowAnnotations((old) => !old);
                }
              }}
              disabled={saving}
            >
              <MessageSquare className="icon-sm" />
              批注{annotationCount > 0 ? ` (${annotationCount})` : ""}
            </button>
          </div>
        )}
        <div
          className="preview-scroll"
          ref={scroll}
          aria-busy={loading && !showOriginal && !showMarkdown && !showRendered}
        >
          {!supportsRender && showAnnotations && (
            <TextAnnotationBar
              scope={scope}
              targetKind={target.kind}
              targetId={target.id}
              onCountChange={handleCountChange}
            />
          )}
          {showOriginal ? (
            <iframe
              className="pdf-preview-frame"
              title={`${name} · PDF 原件`}
              src={`${base}/documents/${target.id}/download?inline=true${pdfPage ? `#page=${pdfPage}` : ""}`}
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
            />
          ) : showMarkdown ? (
            <MarkdownPreview url={markdownUrl} name={name} />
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
                    onOpenSource={(source, address) => {
                      if (saving) return;
                      openPreview(
                        {
                          kind: "document",
                          id: source.document_id,
                          address: source.address,
                        },
                        { ...target, address },
                      );
                    }}
                  />
                </div>
              )}
              {preview.report && tab === "evidence" && (
                <EvidenceReport
                  scope={scope}
                  report={preview.report}
                  name={preview.name}
                  docs={docs}
                  target={target}
                  openPreview={openPreview}
                  continueArtifact={
                    isEditableArtifact ? undefined : continueArtifact
                  }
                  onFillMissing={
                    edit
                      ? () => {
                          setPreviewTab("grid");
                          setMissingFocus((count) => count + 1);
                        }
                      : undefined
                  }
                />
              )}
              {showContent &&
                (preview.blocks.length ? (
                  <DocumentContent
                    key={`${target.id}-${preview.offset}`}
                    blocks={preview.blocks}
                    highlighted={target.address}
                    asBlocks={hasGrid}
                    selection={citeSelection}
                    onSelect={onCite && !loading ? setCiteSelection : undefined}
                  />
                ) : (
                  <p className="panel-empty">
                    {isPdf ? "无可提取文本" : "无内容"}
                  </p>
                ))}
              {target.kind === "artifact" &&
                (tab === "grid" || tab === "evidence") &&
                !!preview.memory_candidates?.length && (
                  <MemorySuggestions
                    scope={scope}
                    candidates={preview.memory_candidates}
                    memories={memories}
                    templates={templates}
                    currentTemplateId={preview.report?.template_id}
                    onSaved={onMemoriesSaved}
                    onUseTemplate={onUseTemplate}
                  />
                )}
            </>
          )}
        </div>
        {onCite &&
          preview &&
          !loading &&
          showContent &&
          preview.blocks.length > 0 && (
            <CiteBar
              key={target.id}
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
                onPage={(offset) => {
                  setCiteSelection(null);
                  setOffset(offset);
                }}
                loading={loading}
              />
            )}
          </div>
          {target.kind === "artifact" ? (
            <ArtifactDownloadButton
              id={target.id}
              name={name ?? "生成文件"}
              label={
                version && versions.length > 1
                  ? `下载 v${version.version}`
                  : "下载"
              }
            />
          ) : (
            <div className="heading-actions">
              <a
                className="secondary"
                href={`${base}/documents/${target.id}/download`}
              >
                <Download className="icon-md" />
                下载原文件
              </a>
              {!!name && /\.(docx|xlsx)$/i.test(name) && (
                <button
                  className="primary"
                  onClick={() => onUseTemplate(target.id)}
                >
                  填写此表 <ArrowUp className="icon-md" />
                </button>
              )}
            </div>
          )}
        </div>
      </section>
    </Sheet>
  );
}
