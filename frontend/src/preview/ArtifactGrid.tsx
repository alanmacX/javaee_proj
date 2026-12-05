import { ArrowUpRight, Check, X } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { Artifact, ArtifactGridData, Citation, Doc, Patch } from "../api";
import { addressLabel } from "../library/documentLabels";
import "../artifact-grid.css";

type Props = {
  grids: ArtifactGridData[];
  report?: Artifact["report"];
  docs: Doc[];
  reviewed: ReadonlySet<string>;
  initialAddress?: string;
  onMarkReviewed: (address: string) => void;
  onOpenSource: (source: Citation, cellAddress: string) => void;
};

function findCell(viewport: HTMLElement | null, address: string) {
  return viewport?.querySelector<HTMLElement>(
    `[data-address="${CSS.escape(address)}"]`,
  );
}

function CellReview({
  patch,
  docs,
  reviewed,
  reviewId,
  focusOnOpen,
  onClose,
  onMarkReviewed,
  onOpenSource,
}: {
  patch: Patch;
  docs: Doc[];
  reviewed: boolean;
  reviewId: string;
  focusOnOpen: boolean;
  onClose: () => void;
  onMarkReviewed: () => void;
  onOpenSource: (source: Citation) => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (focusOnOpen) heading.current?.focus();
  }, [focusOnOpen, patch.address]);

  return (
    <section
      className="grid-review"
      id={reviewId}
      aria-labelledby={`${reviewId}-cell`}
    >
      <div className="grid-review-heading">
        <h3 ref={heading} tabIndex={-1} id={`${reviewId}-cell`}>
          {addressLabel(patch.address)}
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
      <dl className="grid-review-value">
        <dt>填入值</dt>
        <dd>{String(patch.value)}</dd>
      </dl>
      <div className="grid-review-sources">
        {patch.sources.map((source, i) => {
          const taskInput = source.document_id === "task_input";
          const name = taskInput
            ? "本次指令"
            : (docs.find((doc) => doc.id === source.document_id)?.name ??
              "资料");
          const location = taskInput
            ? "用户消息"
            : addressLabel(source.address);
          const sourceLabelId = `${reviewId}-source-${i}`;
          return (
            <figure
              className="grid-review-citation"
              key={`${source.document_id}-${source.address}-${i}`}
            >
              <figcaption>
                <div className="grid-review-origin" id={sourceLabelId}>
                  <strong>{name}</strong>
                  <span title={source.address}>{location}</span>
                </div>
                {!taskInput && (
                  <button
                    type="button"
                    className="grid-review-action"
                    aria-describedby={sourceLabelId}
                    onClick={() => onOpenSource(source)}
                  >
                    查看原文 <ArrowUpRight size="var(--icon-sm)" />
                  </button>
                )}
              </figcaption>
              <blockquote>{source.quote}</blockquote>
            </figure>
          );
        })}
      </div>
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
    </section>
  );
}

export function ArtifactGrid({
  grids,
  report,
  docs,
  reviewed,
  initialAddress,
  onMarkReviewed,
  onOpenSource,
}: Props) {
  const reviewId = useId();
  const scroll = useRef<HTMLDivElement>(null);
  const gridIdsByAddress = useMemo(() => {
    const requested = new Set(report?.patches?.map(({ address }) => address));
    if (initialAddress) requested.add(initialAddress);
    const cells = new Map<string, string>();
    if (!requested.size) return cells;
    for (const grid of grids) {
      for (const row of grid.rows) {
        for (const cell of row.cells) {
          if (cell.address && requested.delete(cell.address)) {
            cells.set(cell.address, grid.id);
            if (!requested.size) return cells;
          }
        }
      }
    }
    return cells;
  }, [grids, initialAddress, report?.patches]);
  const patches = useMemo(
    () =>
      new Map(
        (report?.patches ?? [])
          .filter(({ address }) => gridIdsByAddress.has(address))
          .map((patch) => [patch.address, patch] as const),
      ),
    [gridIdsByAddress, report?.patches],
  );
  const [gridId, setGridId] = useState(
    () =>
      (initialAddress && gridIdsByAddress.get(initialAddress)) || grids[0]?.id,
  );
  const [selection, setSelection] = useState(() =>
    initialAddress ? { address: initialAddress, focus: false } : undefined,
  );
  const activeAddress = selection?.address;
  const grid = grids.find(({ id }) => id === gridId) ?? grids[0];
  const activePatch =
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

  function closeReview(address: string) {
    setSelection(undefined);
    findCell(scroll.current, address)?.querySelector("button")?.focus();
  }

  if (!grid) return null;

  return (
    <div className="artifact-grid">
      {(grids.length > 1 || patches.size > 0) && (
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
                  onClick={() => {
                    if (id === grid.id) return;
                    setGridId(id);
                    setSelection(undefined);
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
      {activePatch && (
        <CellReview
          patch={activePatch}
          docs={docs}
          reviewed={reviewed.has(activePatch.address)}
          reviewId={reviewId}
          focusOnOpen={!!selection?.focus}
          onClose={() => closeReview(activePatch.address)}
          onMarkReviewed={() => {
            onMarkReviewed(activePatch.address);
            closeReview(activePatch.address);
          }}
          onOpenSource={(source) => onOpenSource(source, activePatch.address)}
        />
      )}
      {grid.rows.length ? (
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
                    const patch = address ? patches.get(address) : undefined;
                    const checked = !!address && reviewed.has(address);
                    const active = !!patch && address === activeAddress;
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
                        data-reviewable={patch ? "" : undefined}
                        data-pending={patch && !checked ? "" : undefined}
                        title={address}
                      >
                        {patch ? (
                          <button
                            type="button"
                            className="artifact-grid-cell-button"
                            aria-label={`${addressLabel(patch.address)} · ${cell.value || String(patch.value)} · ${checked ? "已核对" : "待核对"}`}
                            aria-expanded={active}
                            aria-controls={active ? reviewId : undefined}
                            onClick={() => {
                              if (active) {
                                document
                                  .getElementById(`${reviewId}-cell`)
                                  ?.focus();
                                return;
                              }
                              setSelection({
                                address: patch.address,
                                focus: true,
                              });
                            }}
                          >
                            <span>{cell.value}</span>
                          </button>
                        ) : (
                          <span>{cell.value}</span>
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
      )}
    </div>
  );
}
