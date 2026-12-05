import { LoaderCircle } from "lucide-react";
import { useState } from "react";
import type { Citation, Doc } from "../api";
import { DocumentContent } from "../DocumentContent";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { ArtifactGrid } from "./ArtifactGrid";
import { PreviewPagination } from "./PreviewPagination";
import type { ArtifactReview } from "./useArtifactReview";
import { previewPageSize, usePreviewContent, type Target } from "./usePreview";

export function InspectorArtifact({
  scope,
  target,
  docs,
  artifactReview,
  onOpenSource,
}: {
  scope: WorkspaceScope;
  target: Target;
  docs: Doc[];
  artifactReview: ArtifactReview;
  onOpenSource: (source: Citation, cellAddress: string) => void;
}) {
  const [showBlocks, setShowBlocks] = useState(false);
  const [offset, setOffset] = useState<number | null>(null);
  const { preview, previewError, loading } = usePreviewContent(
    scope,
    target,
    offset,
  );
  const grids = preview?.grids;
  const hasGrid = !!grids?.length;
  return (
    <>
      {hasGrid && (
        <div className="preview-tabs" role="group" aria-label="视图切换">
          <button
            aria-pressed={!showBlocks}
            onClick={() => setShowBlocks(false)}
          >
            表格
          </button>
          <button aria-pressed={showBlocks} onClick={() => setShowBlocks(true)}>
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
          <div className="loading">
            <LoaderCircle className="spin" />
            加载中…
          </div>
        ) : (
          <>
            {hasGrid && grids && (
              <div hidden={showBlocks}>
                <ArtifactGrid
                  grids={grids}
                  report={preview.report}
                  docs={docs}
                  initialAddress={target.address}
                  reviewed={artifactReview.reviewedFor(target.id)}
                  onMarkReviewed={(address) =>
                    artifactReview.markReviewed(target.id, address)
                  }
                  onOpenSource={onOpenSource}
                />
              </div>
            )}
            {(!hasGrid || showBlocks) &&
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
        (!hasGrid || showBlocks) && (
          <div className="inspector-preview-pagination">
            <PreviewPagination
              offset={preview.offset ?? 0}
              total={preview.total}
              onPage={setOffset}
              loading={loading}
            />
          </div>
        )}
    </>
  );
}
