import type { ComponentProps } from "react";
import { DeleteConversationDialog } from "../conversation/DeleteConversationDialog";
import type { useConversation } from "../conversation/useConversation";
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
  | "artifactReview"
  | "artifactDrafts"
  | "continueArtifact"
  | "onUseTemplate"
  | "onCite"
> & {
  removal: ReturnType<typeof useConversation>["removal"];
  memory: ReturnType<typeof useMemoryEditor>;
  supplement: ReturnType<typeof useSupplement>;
  preview: ReturnType<typeof usePreview>;
};

export function WorkspaceDialogs({
  removal,
  memory,
  supplement,
  preview,
  ...previewProps
}: Props) {
  const { target, hasBack, goBack, closePreview, openPreview } = preview;
  return (
    <>
      {removal.target && (
        <DeleteConversationDialog
          title={removal.target.title}
          busy={removal.busy}
          error={removal.error}
          onCancel={removal.cancelRemoval}
          onConfirm={removal.confirmRemoval}
        />
      )}
      {supplement.supplement && (
        <SupplementDialog {...supplement} supplement={supplement.supplement} />
      )}
      {memory.memoryEdit && (
        <MemoryDialog {...memory} memoryEdit={memory.memoryEdit} />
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
