import { useEffect, useState, type KeyboardEvent } from "react";
import type { Block } from "./api";
import { addressLabel } from "./library/documentLabels";
import type { CiteSelection, SheetRange } from "./preview/CiteBar";

function SourceValue({ block }: { block?: Block }) {
  if (!block) return <span className="empty-cell">—</span>;
  const values = (block.cells ?? [block]).filter(
    (item) =>
      item.format_notice ||
      item.formula_notice ||
      item.cached_value_status ||
      (item.raw_value !== undefined &&
        item.display_text !== undefined &&
        String(item.raw_value ?? "") !== item.display_text),
  );
  const notices = [
    ...new Set(
      values.flatMap((item) =>
        [item.format_notice, item.formula_notice].filter(
          (notice): notice is string => !!notice,
        ),
      ),
    ),
  ];
  return (
    <div className="source-value">
      {block.text || <span className="empty-cell">—</span>}
      {notices.map((notice) => (
        <small className="source-format-notice" key={notice}>
          {notice}
        </small>
      ))}
      {values
        .filter((item) => item.cached_value_status === "available_unverified")
        .map((item) => (
          <small className="source-format-notice" key={`cache-${item.address}`}>
            文件缓存（未重算核验）：
            {item.cached_display_text ?? String(item.cached_raw_value ?? "")}
          </small>
        ))}
      {!!values.length && (
        <details
          onClick={(event) => event.stopPropagation()}
          onMouseDown={(event) => event.stopPropagation()}
          onKeyDown={(event) => event.stopPropagation()}
        >
          <summary>原始值与格式</summary>
          {values.map((value) => (
            <span key={value.address}>
              {block.cells && `${addressLabel(value.address)}：`}
              原始值 {String(value.raw_value ?? "")} · 格式{" "}
              {value.number_format || "常规"}
            </span>
          ))}
        </details>
      )}
    </div>
  );
}

function columnIndex(label: string) {
  return (
    [...label.toUpperCase()].reduce(
      (value, char) => value * 26 + char.charCodeAt(0) - 64,
      0,
    ) - 1
  );
}
function columnLabel(index: number): string {
  let result = "";
  for (let value = index + 1; value > 0; value = Math.floor((value - 1) / 26))
    result = String.fromCharCode(65 + ((value - 1) % 26)) + result;
  return result;
}

const STRUCTURAL_ADDR_RE =
  /^(?:paragraph:\d+|line:\d+\/offset:\d+|heading:\d+\/level:\d+|code:\d+\/offset:\d+|header:\d+\/paragraph:\d+|footer:\d+\/paragraph:\d+|table:\d+\/.*|.+!\$?[A-Za-z]+\$?\d+)$/;

type CellCoord = { sheet: string; row: number; col: number };
type SheetCell = { block: Block; row: number; column: number };

function inRange(range: SheetRange, row: number, column: number) {
  return (
    row >= range.firstRow &&
    row <= range.lastRow &&
    column >= range.firstCol &&
    column <= range.lastCol
  );
}

function selectWithKeyboard(
  event: KeyboardEvent<HTMLElement>,
  select: (extend: boolean) => void,
) {
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  select(event.shiftKey);
}

export function DocumentContent({
  blocks,
  highlighted,
  selection,
  onSelect,
  asBlocks = false,
}: {
  blocks: Block[];
  highlighted?: string;
  selection?: CiteSelection | null;
  onSelect?: (selection: CiteSelection | null) => void;
  asBlocks?: boolean;
}) {
  const [sheetAnchor, setSheetAnchor] = useState<CellCoord | null>(null);
  const [dragging, setDragging] = useState(false);
  const [blockAnchor, setBlockAnchor] = useState<number | null>(null);

  useEffect(() => {
    if (!dragging) return;
    const stop = () => setDragging(false);
    window.addEventListener("mouseup", stop);
    return () => window.removeEventListener("mouseup", stop);
  }, [dragging]);

  const selectedSet = new Set(selection?.addresses || []);
  const isHighlighted = (address?: string) =>
    Boolean(highlighted && address && address === highlighted);
  const isSelected = (address?: string) =>
    Boolean(address && selectedSet.has(address));

  const sheets = new Map<string, SheetCell[]>();
  for (const block of blocks) {
    const match = block.address.match(/^(.*)!\$?([A-Za-z]+)\$?(\d+)$/);
    if (match) {
      const group = sheets.get(match[1]) || [];
      group.push({
        block,
        row: Number(match[3]),
        column: columnIndex(match[2]),
      });
      sheets.set(match[1], group);
    }
  }

  function emitSheetRange(
    sheet: string,
    cells: SheetCell[],
    a: CellCoord,
    b: CellCoord,
  ) {
    if (!onSelect) return;
    const r0 = Math.min(a.row, b.row);
    const r1 = Math.max(a.row, b.row);
    const c0 = Math.min(a.col, b.col);
    const c1 = Math.max(a.col, b.col);
    const range = {
      sheet,
      firstRow: r0,
      lastRow: r1,
      firstCol: c0,
      lastCol: c1,
    };
    const texts = cells
      .filter(({ row, column }) => inRange(range, row, column))
      .sort((x, y) => x.row - y.row || x.column - y.column)
      .map(({ block }) => block.text.trim())
      .filter(Boolean);
    const startRef = `${columnLabel(c0)}${r0}`;
    const endRef = `${columnLabel(c1)}${r1}`;
    const label =
      startRef === endRef
        ? `${sheet}!${startRef}`
        : `${sheet}!${startRef}:${endRef}`;
    onSelect({ label, range, preview: texts.slice(0, 6).join(" | ") });
  }

  function selectBlockAt(index: number, shift: boolean) {
    if (!onSelect) return;
    const block = blocks[index];
    if (!block) return;
    if (shift && blockAnchor !== null && blockAnchor !== index) {
      const lo = Math.min(blockAnchor, index);
      const hi = Math.max(blockAnchor, index);
      const slice = blocks.slice(lo, hi + 1);
      onSelect({
        label: `${slice[0].address} ~ ${slice[slice.length - 1].address}`,
        addresses: slice.map((b) => b.address),
        preview: slice
          .map((b) => b.text.trim())
          .filter(Boolean)
          .slice(0, 4)
          .join(" / "),
      });
      return;
    }
    if (
      selection?.addresses?.length === 1 &&
      selection.addresses[0] === block.address
    ) {
      setBlockAnchor(null);
      onSelect(null);
      return;
    }
    setBlockAnchor(index);
    onSelect({
      label: block.address,
      addresses: [block.address],
      preview: block.text.trim(),
    });
  }

  if (
    !asBlocks &&
    sheets.size &&
    [...sheets.values()].flat().length === blocks.length
  ) {
    return (
      <div className="workbook-preview">
        {[...sheets].map(([name, cells]) => {
          const columns = [...new Set(cells.map((cell) => cell.column))].sort(
            (a, b) => a - b,
          );
          const rows = [...new Set(cells.map((cell) => cell.row))].sort(
            (a, b) => a - b,
          );
          const lookup = new Map(
            cells.map((cell) => [`${cell.row}:${cell.column}`, cell.block]),
          );
          function selectCell(row: number, col: number, extend: boolean) {
            const coord = { sheet: name, row, col };
            if (extend && sheetAnchor?.sheet === name) {
              emitSheetRange(name, cells, sheetAnchor, coord);
            } else {
              setSheetAnchor(coord);
              emitSheetRange(name, cells, coord, coord);
            }
          }
          return (
            <section
              key={name}
              className="worksheet"
              data-columns={columns.length}
            >
              <h3>{name}</h3>
              <div
                className="worksheet-scroll"
                tabIndex={0}
                role="region"
                aria-label={name}
              >
                <table aria-label={`${name} · 表格内容`}>
                  <thead>
                    <tr>
                      <th scope="col" aria-label="行号" />
                      {columns.map((column) => (
                        <th scope="col" key={column}>
                          {columnLabel(column)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row}>
                        <th scope="row">{row}</th>
                        {columns.map((column) => {
                          const block = lookup.get(`${row}:${column}`);
                          const addr =
                            block?.address ||
                            `${name}!${columnLabel(column)}${row}`;
                          const cls = [
                            isHighlighted(addr) ? "highlighted" : "",
                            selection?.range?.sheet === name &&
                            inRange(selection.range, row, column)
                              ? "selected-cite"
                              : "",
                            onSelect ? "citeable" : "",
                          ]
                            .filter(Boolean)
                            .join(" ");
                          return (
                            <td
                              key={column}
                              className={cls}
                              data-address={addr}
                              title={addr}
                              tabIndex={onSelect && block ? 0 : undefined}
                              onKeyDown={
                                onSelect && block
                                  ? (event) =>
                                      selectWithKeyboard(event, (extend) => {
                                        selectCell(row, column, extend);
                                      })
                                  : undefined
                              }
                              onMouseDown={(e) => {
                                if (!onSelect || e.button !== 0) return;
                                if (!e.shiftKey || sheetAnchor?.sheet !== name)
                                  setDragging(true);
                                selectCell(row, column, e.shiftKey);
                              }}
                              onMouseEnter={() => {
                                if (
                                  dragging &&
                                  sheetAnchor &&
                                  sheetAnchor.sheet === name
                                ) {
                                  emitSheetRange(name, cells, sheetAnchor, {
                                    sheet: name,
                                    row,
                                    col: column,
                                  });
                                }
                              }}
                            >
                              <SourceValue block={block} />
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          );
        })}
      </div>
    );
  }

  if (
    asBlocks ||
    (blocks.length > 0 &&
      blocks.every((b) => !STRUCTURAL_ADDR_RE.test(b.address)))
  ) {
    return (
      <div className="block-table">
        {blocks.map((block, index) => (
          <div
            key={`${block.address}-${index}`}
            data-address={block.address}
            role={onSelect ? "button" : undefined}
            aria-pressed={onSelect ? isSelected(block.address) : undefined}
            tabIndex={onSelect ? 0 : undefined}
            onKeyDown={
              onSelect
                ? (event) =>
                    selectWithKeyboard(event, (extend) => {
                      selectBlockAt(index, extend);
                    })
                : undefined
            }
            onClick={(e) => selectBlockAt(index, e.shiftKey)}
            className={`block-row ${isHighlighted(block.address) ? "highlighted" : ""} ${isSelected(block.address) ? "selected-cite" : ""} ${onSelect ? "citeable" : ""}`}
          >
            <code title={block.address}>{addressLabel(block.address)}</code>
            <SourceValue block={block} />
          </div>
        ))}
      </div>
    );
  }

  const wordTables = new Map<
    string,
    { block: Block; index: number; row: number; column: number }[]
  >();
  for (let index = 0; index < blocks.length; index++) {
    const block = blocks[index];
    const match = block.address.match(/^table:(\d+)\/row:(\d+)\/cell:(\d+)$/);
    if (match) {
      const cells = wordTables.get(match[1]) || [];
      cells.push({
        block,
        index,
        row: Number(match[2]),
        column: Number(match[3]),
      });
      wordTables.set(match[1], cells);
    }
  }
  const rendered = new Set<string>();
  return (
    <div className="document-reading">
      {blocks.map((block, index) => {
        const topTable = block.address.match(
          /^table:(\d+)\/row:\d+\/cell:\d+$/,
        )?.[1];
        if (topTable !== undefined) {
          if (rendered.has(topTable)) return null;
          rendered.add(topTable);
          const cells = wordTables.get(topTable)!;
          const rows = [...new Set(cells.map((cell) => cell.row))].sort(
            (a, b) => a - b,
          );
          const columns = [...new Set(cells.map((cell) => cell.column))].sort(
            (a, b) => a - b,
          );
          const lookup = new Map(
            cells.map((cell) => [`${cell.row}:${cell.column}`, cell]),
          );
          return (
            <div
              className="word-table-scroll"
              key={`table-${topTable}`}
              tabIndex={0}
              role="region"
              aria-label={`文档表格 ${Number(topTable) + 1}`}
            >
              <table aria-label={`文档表格 ${Number(topTable) + 1}`}>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row}>
                      {columns.map((column) => {
                        const entry = lookup.get(`${row}:${column}`);
                        const addr = entry?.block.address;
                        return (
                          <td
                            key={column}
                            data-address={addr}
                            tabIndex={onSelect && entry ? 0 : undefined}
                            onKeyDown={
                              onSelect && entry
                                ? (event) =>
                                    selectWithKeyboard(event, (extend) => {
                                      selectBlockAt(entry.index, extend);
                                    })
                                : undefined
                            }
                            onClick={(e) => {
                              if (entry) selectBlockAt(entry.index, e.shiftKey);
                            }}
                            className={[
                              isHighlighted(addr) ? "highlighted" : "",
                              isSelected(addr) ? "selected-cite" : "",
                              onSelect && entry ? "citeable" : "",
                            ]
                              .filter(Boolean)
                              .join(" ")}
                          >
                            <SourceValue block={entry?.block} />
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        return (
          <div
            key={`${block.address}-${index}`}
            data-address={block.address}
            role={onSelect ? "button" : undefined}
            aria-pressed={onSelect ? isSelected(block.address) : undefined}
            tabIndex={onSelect ? 0 : undefined}
            onKeyDown={
              onSelect
                ? (event) =>
                    selectWithKeyboard(event, (extend) => {
                      selectBlockAt(index, extend);
                    })
                : undefined
            }
            onClick={(e) => selectBlockAt(index, e.shiftKey)}
            className={`reading-block ${isHighlighted(block.address) ? "highlighted" : ""} ${isSelected(block.address) ? "selected-cite" : ""} ${onSelect ? "citeable" : ""}`}
          >
            <SourceValue block={block} />
          </div>
        );
      })}
    </div>
  );
}
