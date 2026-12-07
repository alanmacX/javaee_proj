import { ArrowUpRight, Check, X } from "lucide-react";
import { Fragment, useState } from "react";
import type { ArtifactGridCell, Citation, Doc, Patch } from "../api";
import { addressLabel } from "../library/documentLabels";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { InstructionCitation } from "./InstructionCitation";
import { ArtifactValueInput } from "./ArtifactEditControls";
import {
  artifactEditKey,
  artifactSlotLabel,
  sameArtifactSlot,
  type ArtifactEditing,
} from "./useArtifactEditing";

export function ArtifactCellReview({
  scope,
  patches,
  docs,
  reviewed,
  reviewId,
  onClose,
  onMarkReviewed,
  onOpenSource,
  onEdit,
  cell,
  edit,
  initialSlotIndex,
}: {
  scope: WorkspaceScope;
  patches: Patch[];
  docs: Doc[];
  reviewed: boolean;
  reviewId: string;
  onClose: () => void;
  onMarkReviewed: () => void;
  onOpenSource: (source: Citation) => void;
  onEdit?: () => void;
  cell?: ArtifactGridCell;
  edit?: ArtifactEditing;
  initialSlotIndex?: number;
}) {
  const [activeSlot, setActiveSlot] = useState<string | undefined>(() =>
    initialSlotIndex === undefined
      ? undefined
      : artifactEditKey({
          address: cell?.address ?? patches[0].address,
          slot_index: initialSlotIndex,
        }),
  );
  const fields: Patch[] = [...patches];
  for (const slot of cell?.edit_slots ?? []) {
    if (
      slot.pending &&
      !fields.some((patch) => sameArtifactSlot(patch, slot))
    ) {
      fields.push({
        address: cell?.address ?? patches[0].address,
        placeholder: slot.placeholder,
        slot_index: slot.slot_index,
        value: "",
        sources: [],
      });
    }
  }
  fields.sort((a, b) =>
    a.slot_index !== undefined && b.slot_index !== undefined
      ? a.slot_index - b.slot_index
      : 0,
  );
  return (
    <section
      className="grid-review"
      id={reviewId}
      aria-labelledby={`${reviewId}-cell`}
    >
      <div className="grid-review-heading">
        <h3 tabIndex={-1} id={`${reviewId}-cell`}>
          {addressLabel(patches[0].address)}
        </h3>
        <button
          type="button"
          className="icon-button"
          aria-label="关闭单元格审阅"
          onClick={onClose}
        >
          <X size="var(--icon-sm)" />
        </button>
      </div>
      {fields.map((patch, index) => {
        const slot = cell?.edit_slots?.find((item) =>
          sameArtifactSlot(item, patch),
        );
        const slotCell =
          slot && cell
            ? { ...cell, ...slot, edit_slots: undefined }
            : undefined;
        const draft = slotCell
          ? edit?.draft.edits.get(artifactEditKey(slotCell))
          : undefined;
        return (
          <Fragment key={index}>
            <dl className="grid-review-value">
              <dt>{artifactSlotLabel(patch)}</dt>
              <dd>
                {draft === undefined && slot?.pending
                  ? "待补"
                  : String(draft ?? patch.value)}
                {draft !== undefined && " · 未保存"}
              </dd>
            </dl>
            {slotCell &&
              edit &&
              (activeSlot === artifactEditKey(slotCell) ? (
                <ArtifactValueInput
                  edit={edit}
                  key={artifactEditKey(slotCell)}
                  cell={slotCell}
                  initialValue={draft ?? slotCell.edit_value ?? patch.value}
                  onConfirm={(value) => {
                    edit.stage(slotCell, value);
                    setActiveSlot(undefined);
                  }}
                  onCancel={() => setActiveSlot(undefined)}
                />
              ) : (
                <button
                  type="button"
                  className="grid-review-action"
                  disabled={edit.saving}
                  onClick={() => setActiveSlot(artifactEditKey(slotCell))}
                >
                  {slot?.pending ? "补填" : "修改"} {artifactSlotLabel(patch)}
                </button>
              ))}
            {patch.source && (
              <span className="grid-review-provenance">{patch.source}</span>
            )}
            {!!patch.sources.length && (
              <div className="grid-review-sources">
                {patch.sources.map((source, i) => {
                  const taskInput = source.document_id === "task_input";
                  if (taskInput)
                    return (
                      <InstructionCitation
                        key={`${source.source_task_id ?? "legacy"}-${i}`}
                        scope={scope}
                        source={source}
                      />
                    );
                  const name =
                    docs.find((doc) => doc.id === source.document_id)?.name ??
                    "资料";
                  const location = addressLabel(source.address);
                  const sourceLabelId = `${reviewId}-source-${index}-${i}`;
                  return (
                    <figure
                      className="grid-review-citation"
                      key={`${source.document_id}-${source.address}-${i}`}
                    >
                      <figcaption>
                        <div className="grid-review-origin" id={sourceLabelId}>
                          <strong title={name}>{name}</strong>
                          <span title={source.address}>{location}</span>
                        </div>
                        <button
                          type="button"
                          className="grid-review-action"
                          aria-describedby={sourceLabelId}
                          onClick={() => onOpenSource(source)}
                        >
                          查看原文 <ArrowUpRight size="var(--icon-sm)" />
                        </button>
                      </figcaption>
                      <blockquote>{source.quote}</blockquote>
                    </figure>
                  );
                })}
              </div>
            )}
          </Fragment>
        );
      })}
      <div className="grid-review-controls">
        {onEdit && (
          <button type="button" className="grid-review-action" onClick={onEdit}>
            修改
          </button>
        )}
        {reviewed ? (
          <span className="grid-review-checked">
            <Check size="var(--icon-sm)" /> 已核对
          </span>
        ) : (
          <button
            type="button"
            className="grid-review-action grid-review-mark"
            onClick={onMarkReviewed}
          >
            <Check size="var(--icon-sm)" /> 标记已核对
          </button>
        )}
      </div>
    </section>
  );
}
