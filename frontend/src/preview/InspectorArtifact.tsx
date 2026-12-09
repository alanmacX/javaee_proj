import { ArrowLeft, Maximize2, X } from "lucide-react";
import { useId, useState } from "react";
import type { Citation, Doc } from "../api";
import { DocumentContent } from "../DocumentContent";
import { Sheet } from "../Sheet";
import { Loading } from "../workspace/WorkspaceFeedback";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { ArtifactVersions } from "./ArtifactEditControls";
import { ArtifactDownloadButton } from "./ArtifactDownloads";
import { ArtifactGrid } from "./ArtifactGrid";
import { PreviewPagination } from "./PreviewPagination";
import type { ArtifactReview } from "./useArtifactReview";
import { useArtifactEditing, type ArtifactDrafts } from "./useArtifactEditing";
import { previewPageSize, type Target } from "./usePreview";

export function InspectorArtifact({
  scope,
  target: initialTarget,
  artifactName,
  docs,
  artifactReview,
  artifactDrafts,
  onOpenSource,
  onBack,
  onExpand,
  onClose,
}: {
  scope: WorkspaceScope;
  target: Target;
  artifactName?: string;
  docs: Doc[];
  artifactReview: ArtifactReview;
  artifactDrafts: ArtifactDrafts;
  onOpenSource: (source: Citation, target: Target) => void;
  onBack: () => void;
  onExpand: (target: Target) => void;
  onClose: () => void;
}) {
  const titleId = useId();
  const [showBlocks, setShowBlocks] = useState(false);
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
  const grids = preview?.grids;
  const hasGrid = !!grids?.length;
  const hasGridView = hasGrid || !!preview?.report?.missing?.length;
  const name = preview?.name ?? version?.name ?? artifactName ?? "生成文件预览";
  return (
    <Sheet kind="inspector" onDismiss={onClose} busy={saving}>
      <aside
        className="inspector inspector-preview"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="inspector-header dialog-heading">
          <button
            className="icon-button"
            aria-label="返回生成文件"
            onClick={onBack}
            disabled={saving}
          >
            <ArrowLeft size="var(--icon-md)" />
          </button>
          <div>
            <h2 id={titleId} title={name}>
              {name}
            </h2>
          </div>
          <ArtifactDownloadButton
            id={target.id}
            name={name}
            iconOnly
            className="icon-button"
            label={
              version && versions.length > 1
                ? `下载 v${version.version}`
                : "下载"
            }
          />
          <button
            className="icon-button"
            aria-label="展开预览"
            onClick={() => onExpand(target)}
            disabled={saving}
          >
            <Maximize2 size="var(--icon-md)" />
          </button>
          <button
            className="icon-button"
            aria-label="关闭面板"
            onClick={onClose}
            disabled={saving}
          >
            <X size="var(--icon-md)" />
          </button>
        </div>
        <ArtifactVersions
          versions={versions}
          activeId={target.id}
          saving={saving}
          onSelect={(id) => {
            setShowBlocks(false);
            setOffset(null);
            setMissingFocus(0);
            selectVersion(id);
          }}
        />
        {preview?.report?.partial && (
          <p className="sheet-context" role="status">
            {preview.report.partial_reason ||
              "任务未完成，已生成文件保留；继续处理前请核对内容"}
          </p>
        )}
        {hasGridView && (
          <div className="preview-tabs" role="group" aria-label="视图切换">
            <button
              aria-pressed={!showBlocks}
              onClick={() => setShowBlocks(false)}
              disabled={saving}
            >
              {hasGrid ? "表格" : "待补项"}
            </button>
            <button
              aria-pressed={showBlocks}
              onClick={() => {
                if (edit && !edit.commitPending()) return;
                setShowBlocks(true);
              }}
              disabled={saving}
            >
              原文块
            </button>
          </div>
        )}
        <div
          className="inspector-content inspector-artifact-content"
          aria-busy={loading}
        >
          {previewError ? (
            <p role="alert" className="inline-error">
              {previewError}
            </p>
          ) : !preview ? (
            <Loading />
          ) : (
            <>
              {hasGridView && (
                <div hidden={showBlocks}>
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
                      if (!saving) onOpenSource(source, { ...target, address });
                    }}
                  />
                </div>
              )}
              {(!hasGridView || showBlocks) &&
                (preview.blocks.length ? (
                  <DocumentContent blocks={preview.blocks} asBlocks={hasGrid} />
                ) : (
                  <p className="panel-empty">无内容</p>
                ))}
            </>
          )}
        </div>
        {preview &&
          preview.total > previewPageSize &&
          (!hasGridView || showBlocks) && (
            <div className="inspector-preview-pagination">
              <PreviewPagination
                offset={preview.offset ?? 0}
                total={preview.total}
                onPage={setOffset}
                loading={loading}
              />
            </div>
          )}
      </aside>
    </Sheet>
  );
}
