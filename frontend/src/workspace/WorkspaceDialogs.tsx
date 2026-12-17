import type { ComponentProps } from "react";
import { ConfirmDialog } from "../ConfirmDialog";
import type { useConversation } from "../conversation/useConversation";
import type { useLibraryActions } from "../library/useLibraryActions";
import { MemoryDialog } from "../memories/MemoryDialog";
import type { useMemoryEditor } from "../memories/useMemoryEditor";
import { PreviewDialog } from "../preview/PreviewDialog";
import { SupplementDialog } from "../preview/SupplementDialog";
import type { usePreview } from "../preview/usePreview";
import type { useSupplement } from "../preview/useSupplement";

type Props = Pick<
  ComponentProps<typeof PreviewDialog>,
  | "scope"
  | "docs"
  | "memories"
  | "templates"
  | "artifactReview"
  | "artifactDrafts"
  | "continueArtifact"
  | "onUseTemplate"
  | "onMemoriesSaved"
  | "onCite"
> & {
  removal: ReturnType<typeof useConversation>["removal"];
  libraryRemoval: ReturnType<typeof useLibraryActions>["removal"];
  memory: ReturnType<typeof useMemoryEditor>;
  supplement: ReturnType<typeof useSupplement>;
  preview: ReturnType<typeof usePreview>;
};

export function WorkspaceDialogs({
  removal,
  libraryRemoval,
  memory,
  supplement,
  preview,
  ...previewProps
}: Props) {
  const { target, hasBack, goBack, closePreview, openPreview } = preview;
  const libraryTarget = libraryRemoval.target;
  const removingDocument = libraryTarget?.kind === "document";
  return (
    <>
      {removal.target && (
        <ConfirmDialog
          title="删除对话"
          description={`删除「${removal.target.title}」？该对话的消息、任务记录和全部版本的生成文件将一并删除。`}
          confirmLabel="确认删除"
          destructive
          busy={removal.busy}
          error={removal.error}
          fallbackFocus=".sidebar-heading-actions button"
          onCancel={removal.cancelRemoval}
          onConfirm={removal.confirmRemoval}
        />
      )}
      {libraryTarget && (
        <ConfirmDialog
          title={removingDocument ? "从资料库删除文件" : "删除提取记录"}
          description={
            removingDocument
              ? `从资料库删除「${libraryTarget.name}」？`
              : `删除「${libraryTarget.name}」的提取记录？此操作无法撤销。`
          }
          confirmLabel="确认删除"
          destructive
          busy={libraryRemoval.busy}
          error={libraryRemoval.error}
          fallbackFocus=".library-toolbar [aria-pressed='true']"
          onCancel={libraryRemoval.cancelRemoval}
          onConfirm={libraryRemoval.confirmRemoval}
        />
      )}
      {supplement.supplement && (
        <SupplementDialog {...supplement} supplement={supplement.supplement} />
      )}
      {memory.memoryEdit && (
        <MemoryDialog
          {...memory}
          memoryEdit={memory.memoryEdit}
          categories={[
            ...new Set(
              previewProps.memories
                .map((item) => item.category?.trim() || "")
                .filter(Boolean),
            ),
          ]}
        />
      )}
      {target && !supplement.supplement && (
        <PreviewDialog
          {...previewProps}
          key={preview.revision}
          target={target}
          hasBack={hasBack}
          goBack={goBack}
          closePreview={closePreview}
          openPreview={openPreview}
        />
      )}
    </>
  );
}
