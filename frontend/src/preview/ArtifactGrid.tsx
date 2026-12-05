import { ArrowUpRight, Check, X } from "lucide-react";
import { Fragment, useEffect, useId, useMemo, useRef, useState } from "react";
import type {
  Artifact,
  ArtifactGridCell,
  ArtifactGridData,
  Citation,
  Doc,
  Patch,
} from "../api";
import { addressLabel } from "../library/documentLabels";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { InstructionCitation } from "./InstructionCitation";
import {
  ArtifactChanges,
  ArtifactMissing,
  ArtifactValueInput,
} from "./ArtifactEditControls";
import {
  artifactEditKey,
  artifactSlotLabel,
  sameArtifactSlot,
  type ArtifactEditing,
} from "./useArtifactEditing";
import "./artifact-grid.css";

type Props = {
  scope: WorkspaceScope;
  grids: ArtifactGridData[];
  report?: Artifact["report"];
  docs: Doc[];
  reviewed: ReadonlySet<string>;
  initialAddress?: string;
  initialSlotIndex?: number;
  missingAddresses?: Record<string, string>;
  missingTargets?: Record<
    string,
    { address: string; placeholder?: string; slot_index?: number }[]
  >;
  missingUnlocated?: Record<string, string>;
  missingFocus: number;
  edit?: ArtifactEditing;
  onMarkReviewed: (address: string) => void;
  onOpenSource: (source: Citation, cellAddress: string) => void;
};

type ReviewSelection = {
  address: string;
  openedBy?: "keyboard" | "pointer";
};

function findCell(viewport: HTMLElement | null, address: string) {
  return viewport?.querySelector<HTMLElement>(
    `[data-address="${CSS.escape(address)}"]`,
  );
}

function CellReview({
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

export function ArtifactGrid({
  scope,
  grids,
  report,
  docs,
  reviewed,
  initialAddress,
  initialSlotIndex,
  missingAddresses,
  missingTargets,
  missingUnlocated,
  missingFocus,
  edit,
  onMarkReviewed,
  onOpenSource,
}: Props) {
  const reviewId = useId();
  const scroll = useRef<HTMLDivElement>(null);
  const reportPatches = report?.patches ?? report?.fields;
  const { gridIdsByAddress, cells } = useMemo(() => {
    const gridIdsByAddress = new Map<string, string>();
    const cells = new Map<string, ArtifactGridCell>();
    const requested = new Set(Object.values(missingAddresses ?? {}));
    for (const patch of reportPatches ?? []) requested.add(patch.address);
    if (initialAddress) requested.add(initialAddress);
    for (const grid of grids) {
      for (const row of grid.rows) {
        for (const cell of row.cells) {
          if (
            cell.address &&
            (requested.delete(cell.address) || cell.edit_slots?.length)
          ) {
            gridIdsByAddress.set(cell.address, grid.id);
            cells.set(cell.address, cell);
          }
        }
      }
    }
    return { gridIdsByAddress, cells };
  }, [grids, initialAddress, missingAddresses, reportPatches]);
  const patches = useMemo(() => {
    const byAddress = new Map<string, Patch[]>();
    for (const patch of reportPatches ?? []) {
      if (!gridIdsByAddress.has(patch.address)) continue;
      const group = byAddress.get(patch.address);
      if (group) group.push(patch);
      else byAddress.set(patch.address, [patch]);
    }
    for (const [address, cell] of cells) {
      if (cell.edit_slots?.length && !byAddress.has(address)) {
        byAddress.set(
          address,
          cell.edit_slots.map((slot) => ({
            address,
            placeholder: slot.placeholder,
            slot_index: slot.slot_index,
            value: slot.edit_value,
            sources: [],
          })),
        );
      }
    }
    return byAddress;
  }, [cells, gridIdsByAddress, reportPatches]);
  const [gridId, setGridId] = useState(
    () =>
      (initialAddress && gridIdsByAddress.get(initialAddress)) || grids[0]?.id,
  );
  const [selection, setSelection] = useState<ReviewSelection | undefined>(() =>
    initialAddress ? { address: initialAddress } : undefined,
  );
  const [editingAddress, setEditingAddress] = useState<string>();
  const activeAddress = selection?.address;
  const grid = grids.find(({ id }) => id === gridId) ?? grids[0];
  const activePatches =
    activeAddress && gridIdsByAddress.get(activeAddress) === grid?.id
      ? patches.get(activeAddress)
      : undefined;
  const completed = [...patches.keys()].filter((address) =>
    reviewed.has(address),
  ).length;

  useEffect(() => {
    if (initialAddress)
      findCell(scroll.current, initialAddress)?.scrollIntoView({
        block: "nearest",
        inline: "nearest",
      });
  }, [initialAddress]);

  useEffect(() => {
    if (selection?.openedBy === "keyboard") {
      document.getElementById(`${reviewId}-cell`)?.focus();
    } else if (selection?.openedBy === "pointer") {
      document.getElementById(reviewId)?.scrollIntoView({ block: "nearest" });
    }
  }, [reviewId, selection]);

  function closeReview(address: string) {
    setSelection(undefined);
    findCell(scroll.current, address)?.querySelector("button")?.focus();
  }

  function endEdit(address: string, returnFocus: boolean) {
    setEditingAddress(undefined);
    if (returnFocus) {
      requestAnimationFrame(() =>
        findCell(scroll.current, address)?.querySelector("button")?.focus({
          preventScroll: true,
        }),
      );
    }
  }

  return (
    <div className="artifact-grid">
      {edit && (
        <ArtifactChanges edit={edit} missingAddresses={missingAddresses} />
      )}
      {grid && (grids.length > 1 || patches.size > 0) && (
        <div className="artifact-grid-toolbar">
          {grids.length > 1 && (
            <div
              className="artifact-grid-segments"
              role="group"
              aria-label="表格切换"
            >
              {grids.map(({ id, label }) => (
                <button
                  type="button"
                  key={id}
                  aria-pressed={grid.id === id}
                  title={label}
                  onClick={() => {
                    if (id === grid.id) return;
                    setGridId(id);
                    setSelection(undefined);
                    setEditingAddress(undefined);
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
          )}
          {patches.size > 0 && (
            <span className="artifact-grid-progress" role="status">
              已核对 {completed} / {patches.size}
            </span>
          )}
        </div>
      )}
      {grid &&
        (grid.rows.length ? (
          <div
            className="artifact-grid-scroll"
            key={grid.id}
            ref={scroll}
            tabIndex={0}
            role="region"
            aria-label={grid.label}
          >
            <table className="artifact-grid-table" aria-label={grid.label}>
              <thead>
                <tr>
                  <th scope="col" aria-label="行号" />
                  {grid.columns.map((column) => (
                    <th key={column} scope="col">
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {grid.rows.map((row) => (
                  <tr key={row.label}>
                    <th className="artifact-grid-row-label" scope="row">
                      {row.label}
                    </th>
                    {row.cells.map((cell, index) => {
                      const address = cell.address ?? undefined;
                      const hasPatch = !!address && patches.has(address);
                      const editable =
                        !!edit &&
                        !!cell.editable &&
                        !!address &&
                        !cell.edit_slots?.length;
                      const editing =
                        editable && !edit.saving && address === editingAddress;
                      const draft = address
                        ? edit?.draft.edits.get(artifactEditKey(cell))
                        : undefined;
                      const display =
                        draft === undefined
                          ? cell.value
                          : `${cell.edit_prefix ?? ""}${draft}${cell.edit_suffix ?? ""}`;
                      const checked = !!address && reviewed.has(address);
                      const active = hasPatch && address === activeAddress;
                      const Cell = row.isHeader ? "th" : "td";
                      return (
                        <Cell
                          className="artifact-grid-cell"
                          scope={
                            row.isHeader
                              ? cell.colSpan > 1
                                ? "colgroup"
                                : "col"
                              : undefined
                          }
                          key={address ?? index}
                          colSpan={cell.colSpan}
                          rowSpan={cell.rowSpan}
                          data-address={address}
                          data-interactive={
                            hasPatch || editable ? "" : undefined
                          }
                          data-reviewable={hasPatch ? "" : undefined}
                          data-editable={editable ? "" : undefined}
                          data-pending={hasPatch && !checked ? "" : undefined}
                          data-unsaved={draft !== undefined ? "" : undefined}
                          title={address}
                          onDoubleClick={
                            editable && !edit.saving
                              ? () => setEditingAddress(address)
                              : undefined
                          }
                        >
                          {editing && edit && address ? (
                            <ArtifactValueInput
                              cell={cell}
                              initialValue={
                                draft ?? cell.edit_value ?? cell.value
                              }
                              onConfirm={(value) => {
                                edit.stage(cell, value);
                                endEdit(address, true);
                              }}
                              onCancel={(focus) => endEdit(address, focus)}
                            />
                          ) : address && (hasPatch || editable) ? (
                            <button
                              type="button"
                              className="artifact-grid-cell-button"
                              aria-label={[
                                addressLabel(address),
                                display,
                                hasPatch
                                  ? checked
                                    ? "已核对"
                                    : "待核对"
                                  : "可编辑",
                                draft !== undefined ? "未保存" : undefined,
                              ]
                                .filter(Boolean)
                                .join(" · ")}
                              aria-expanded={hasPatch ? active : undefined}
                              aria-controls={active ? reviewId : undefined}
                              aria-keyshortcuts={editable ? "F2" : undefined}
                              disabled={edit?.saving}
                              onKeyDown={(event) => {
                                if (editable && event.key === "F2") {
                                  event.preventDefault();
                                  setEditingAddress(address);
                                }
                              }}
                              onClick={(event) => {
                                if (!hasPatch) {
                                  setSelection(undefined);
                                  setEditingAddress(address);
                                  return;
                                }
                                if (active) {
                                  document
                                    .getElementById(`${reviewId}-cell`)
                                    ?.focus({
                                      preventScroll: event.detail !== 0,
                                    });
                                  return;
                                }
                                setSelection({
                                  address,
                                  openedBy:
                                    event.detail === 0 ? "keyboard" : "pointer",
                                });
                              }}
                            >
                              <span>{display}</span>
                              {draft !== undefined && <small>未保存</small>}
                            </button>
                          ) : (
                            <span>{display}</span>
                          )}
                        </Cell>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="panel-empty">无单元格内容</p>
        ))}
      {activePatches && activeAddress && editingAddress !== activeAddress && (
        <CellReview
          scope={scope}
          key={activeAddress}
          patches={activePatches}
          cell={cells.get(activeAddress)}
          edit={edit}
          initialSlotIndex={
            activeAddress === initialAddress ? initialSlotIndex : undefined
          }
          docs={docs}
          reviewed={reviewed.has(activeAddress)}
          reviewId={reviewId}
          onClose={() => closeReview(activeAddress)}
          onMarkReviewed={() => {
            onMarkReviewed(activeAddress);
            closeReview(activeAddress);
          }}
          onOpenSource={(source) => onOpenSource(source, activeAddress)}
          onEdit={
            edit &&
            !edit.saving &&
            cells.get(activeAddress)?.editable &&
            !cells.get(activeAddress)?.edit_slots?.length
              ? () => {
                  setEditingAddress(activeAddress);
                  findCell(scroll.current, activeAddress)?.scrollIntoView({
                    block: "nearest",
                    inline: "nearest",
                  });
                }
              : undefined
          }
        />
      )}
      <ArtifactMissing
        items={report?.missing ?? []}
        missingAddresses={missingAddresses}
        missingTargets={missingTargets}
        missingUnlocated={missingUnlocated}
        cells={cells}
        focus={missingFocus}
        edit={edit}
      />
    </div>
  );
}
