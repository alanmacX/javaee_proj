import {
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  RotateCcw,
  Sparkles,
  SquareDashedMousePointer,
  Trash2,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import {
  json,
  type AnnotationBBox,
  type AnnotationColor,
  type AnnotationExportResult,
  type AnnotationItem,
  type RenderInfo,
} from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";
import { Loading } from "../workspace/WorkspaceFeedback";

const COLOR_OPTIONS: { value: AnnotationColor; label: string }[] = [
  { value: "amber", label: "重点" },
  { value: "blue", label: "核对" },
  { value: "green", label: "确认" },
  { value: "rose", label: "修改" },
];

function popoverPosition(bbox: AnnotationBBox) {
  const rightSpace = 1 - (bbox.x + bbox.w);
  const leftSpace = bbox.x;
  const bottomSpace = 1 - (bbox.y + bbox.h);
  const clampedTop = Math.min(Math.max(bbox.y, 0.02), 0.56) * 100;

  if (rightSpace >= 0.42) {
    return {
      top: `${clampedTop}%`,
      left: `${(bbox.x + bbox.w) * 100 + 1.2}%`,
    };
  }
  if (leftSpace >= 0.42) {
    return {
      top: `${clampedTop}%`,
      right: `${(1 - bbox.x) * 100 + 1.2}%`,
    };
  }
  const leftAlign = `${Math.min(Math.max(bbox.x * 100, 3), 48)}%`;
  if (bottomSpace >= 0.3) {
    return {
      top: `${Math.min(68, (bbox.y + bbox.h) * 100 + 1.5)}%`,
      left: leftAlign,
    };
  }
  return {
    bottom: `${Math.min(68, (1 - bbox.y) * 100 + 1.5)}%`,
    left: leftAlign,
  };
}

export function RenderedPagesView({
  scope,
  targetKind,
  targetId,
  name,
  initialPage,
  drawMode: controlledDrawMode,
  onDrawModeChange,
  onCountChange,
  onRunAnnotations,
}: {
  scope: WorkspaceScope;
  targetKind: "document" | "artifact";
  targetId: string;
  name?: string;
  initialPage?: number;
  drawMode?: boolean;
  onDrawModeChange?: (active: boolean) => void;
  onCountChange?: (count: number) => void;
  onRunAnnotations?: (items: AnnotationItem[]) => void;
}) {
  const [info, setInfo] = useState<RenderInfo | null>(null);
  const [error, setError] = useState("");
  const [page, setPage] = useState(initialPage || 1);

  const [localDrawMode, setLocalDrawMode] = useState(false);
  const drawMode = controlledDrawMode ?? localDrawMode;
  const setDrawMode = useCallback(
    (next: boolean | ((prev: boolean) => boolean)) => {
      const value = typeof next === "function" ? next(drawMode) : next;
      if (onDrawModeChange) onDrawModeChange(value);
      else setLocalDrawMode(value);
    },
    [drawMode, onDrawModeChange],
  );

  const [items, setItems] = useState<AnnotationItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draftBox, setDraftBox] = useState<{ page: number; bbox: AnnotationBBox } | null>(null);
  const [dragState, setDragState] = useState<{
    sx: number;
    sy: number;
    cx: number;
    cy: number;
  } | null>(null);
  const [draftText, setDraftText] = useState("");
  const [draftColor, setDraftColor] = useState<AnnotationColor>("rose");
  const [busy, setBusy] = useState(false);
  const [exported, setExported] = useState<AnnotationExportResult | null>(null);
  const overlayRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    setInfo(null);
    setError("");
    const prefix = targetKind === "artifact" ? "artifacts" : "documents";
    workspaceRequest<RenderInfo>(scope, `/${prefix}/${targetId}/render`, {
      signal: controller.signal,
    })
      .then((data) => {
        if (!controller.signal.aborted && !scope.signal.aborted) {
          setInfo(data);
          setPage((prev) =>
            data.page_count > 0 ? Math.min(Math.max(1, prev), data.page_count) : 1,
          );
        }
      })
      .catch((reason) => {
        if (!controller.signal.aborted && !scope.signal.aborted) {
          setError(reason instanceof Error ? reason.message : "页面渲染失败");
        }
      });
    return () => controller.abort();
  }, [scope, targetKind, targetId]);

  useEffect(() => {
    const controller = new AbortController();
    setExported(null);
    setDraftBox(null);
    setSelectedId(null);
    workspaceRequest<AnnotationItem[]>(
      scope,
      `/annotations?target_kind=${targetKind}&target_id=${encodeURIComponent(targetId)}`,
      { signal: controller.signal },
    )
      .then((rows) => {
        if (!controller.signal.aborted && !scope.signal.aborted) {
          setItems(rows);
          onCountChange?.(rows.length);
        }
      })
      .catch(() => {
        // Non-fatal: page render still works if annotations fail to load.
      });
    return () => controller.abort();
  }, [scope, targetKind, targetId, onCountChange]);

  function normalizePoint(clientX: number, clientY: number) {
    const rect = overlayRef.current?.getBoundingClientRect();
    if (!rect || !rect.width || !rect.height) return { x: 0, y: 0 };
    return {
      x: Math.max(0, Math.min(1, (clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (clientY - rect.top) / rect.height)),
    };
  }

  function handlePointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (!drawMode || event.button !== 0 || busy) return;
    if (event.target !== overlayRef.current) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const { x, y } = normalizePoint(event.clientX, event.clientY);
    setSelectedId(null);
    setDraftBox(null);
    setDragState({ sx: x, sy: y, cx: x, cy: y });
  }

  function handlePointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (!dragState) return;
    const { x, y } = normalizePoint(event.clientX, event.clientY);
    setDragState((prev) => (prev ? { ...prev, cx: x, cy: y } : null));
  }

  function finishDrag(currentPage: number) {
    if (!dragState) return;
    const x = Math.min(dragState.sx, dragState.cx);
    const y = Math.min(dragState.sy, dragState.cy);
    const w = Math.abs(dragState.cx - dragState.sx);
    const h = Math.abs(dragState.cy - dragState.sy);
    setDragState(null);
    if (w < 0.018 || h < 0.018) return;
    setDraftText("");
    setDraftBox({ page: currentPage, bbox: { x, y, w, h } });
  }

  async function saveDraftAnnotation(runWithAgent: boolean) {
    if (!draftBox || !draftText.trim() || busy || scope.signal.aborted) return;
    setBusy(true);
    setError("");
    try {
      const created = await workspaceRequest<AnnotationItem>(
        scope,
        "/annotations",
        json("POST", {
          target_kind: targetKind,
          target_id: targetId,
          address: `page:${draftBox.page}`,
          page: draftBox.page,
          bbox: draftBox.bbox,
          content: draftText.trim(),
          color: draftColor,
        }),
      );
      if (scope.signal.aborted) return;
      const next = [...items, created];
      setItems(next);
      onCountChange?.(next.length);
      setDraftBox(null);
      setDraftText("");
      setSelectedId(created.id);
      setExported(null);
      if (runWithAgent && onRunAnnotations) {
        onRunAnnotations([created]);
      }
    } catch (reason) {
      if (!scope.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "保存批注失败");
      }
    } finally {
      if (!scope.signal.aborted) setBusy(false);
    }
  }

  async function toggleStatus(item: AnnotationItem) {
    if (busy || scope.signal.aborted) return;
    setBusy(true);
    setError("");
    try {
      const updated = await workspaceRequest<AnnotationItem>(
        scope,
        `/annotations/${item.id}`,
        json("PATCH", { status: item.status === "open" ? "resolved" : "open" }),
      );
      if (scope.signal.aborted) return;
      setItems((old) => old.map((entry) => (entry.id === item.id ? updated : entry)));
    } catch (reason) {
      if (!scope.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "更新批注状态失败");
      }
    } finally {
      if (!scope.signal.aborted) setBusy(false);
    }
  }

  async function removeAnnotation(id: string) {
    if (busy || scope.signal.aborted) return;
    setBusy(true);
    setError("");
    try {
      await workspaceRequest(scope, `/annotations/${id}`, { method: "DELETE" });
      if (scope.signal.aborted) return;
      const next = items.filter((entry) => entry.id !== id);
      setItems(next);
      onCountChange?.(next.length);
      if (selectedId === id) setSelectedId(null);
      setExported(null);
    } catch (reason) {
      if (!scope.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "删除批注失败");
      }
    } finally {
      if (!scope.signal.aborted) setBusy(false);
    }
  }

  async function handleExport() {
    if (!items.length || busy || scope.signal.aborted) return;
    setBusy(true);
    setError("");
    try {
      const result = await workspaceRequest<AnnotationExportResult>(
        scope,
        "/annotations/export",
        json("POST", { target_kind: targetKind, target_id: targetId }),
      );
      if (!scope.signal.aborted) setExported(result);
    } catch (reason) {
      if (!scope.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "导出原生批注文件失败");
      }
    } finally {
      if (!scope.signal.aborted) setBusy(false);
    }
  }

  if (error && !info) {
    return (
      <p role="alert" className="inline-error">
        {error}
      </p>
    );
  }
  if (!info) return <Loading />;
  if (!info.supported || info.page_count === 0) {
    return (
      <p className="panel-empty">
        当前文件暂不支持视觉渲染（需要 LibreOffice 与 pdftoppm）。
      </p>
    );
  }

  const active = info.pages[Math.min(page - 1, info.page_count - 1)];
  const openItems = items.filter((item) => item.status === "open");
  const pageItems = items
    .map((item, idx) => ({ item, idx: idx + 1 }))
    .filter(({ item }) => (item.page ?? 1) === active.page);
  const selectedEntry = pageItems.find(({ item }) => item.id === selectedId);

  const liveRect = dragState
    ? {
        x: Math.min(dragState.sx, dragState.cx),
        y: Math.min(dragState.sy, dragState.cy),
        w: Math.abs(dragState.cx - dragState.sx),
        h: Math.abs(dragState.cy - dragState.sy),
      }
    : null;

  return (
    <div className="rendered-pages">
      <div className="rendered-toolbar">
        <div className="rendered-nav">
          <button
            type="button"
            className="secondary"
            disabled={page <= 1}
            onClick={() => {
              setPage(Math.max(1, page - 1));
              setDraftBox(null);
              setSelectedId(null);
            }}
          >
            <ChevronLeft className="icon-sm" />
            上一页
          </button>
          <span className="rendered-indicator">
            第 {active.page} / {info.page_count} 页
          </span>
          <button
            type="button"
            className="secondary"
            disabled={page >= info.page_count}
            onClick={() => {
              setPage(Math.min(info.page_count, page + 1));
              setDraftBox(null);
              setSelectedId(null);
            }}
          >
            下一页
            <ChevronRight className="icon-sm" />
          </button>
        </div>
        <div className="rendered-actions">
          <button
            type="button"
            className={drawMode ? "primary" : "secondary"}
            aria-pressed={drawMode}
            onClick={() => {
              setDraftBox(null);
              setSelectedId(null);
              setDrawMode((prev) => !prev);
            }}
          >
            <SquareDashedMousePointer className="icon-sm" />
            {drawMode ? "退出框选" : "框选批注"}
          </button>
          {openItems.length > 0 && onRunAnnotations && (
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() => onRunAnnotations(openItems)}
            >
              <Sparkles className="icon-sm" />
              让 Folio 修改（{openItems.length}）
            </button>
          )}
          {items.length > 0 && (
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => void handleExport()}
              title="导出带原生批注的文件副本"
            >
              <Download className="icon-sm" />
              导出批注
            </button>
          )}
        </div>
      </div>

      {drawMode && !draftBox && (
        <p className="annotation-hint" role="status">
          按住鼠标左键在下方页面任意区域拖拽框选，松手后在旁侧填写修改意见。
        </p>
      )}
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      {exported && (
        <div className="annotation-export-banner" role="status">
          <span>已写入原生批注（{exported.annotation_count} 条）：</span>
          <a href={exported.download_url}>{exported.name}</a>
        </div>
      )}

      <div className="rendered-stage">
        <div className="annotation-stage-wrap">
          <img
            className="rendered-page-image"
            src={active.url}
            alt={`${name ?? "文档"} 第 ${active.page} 页`}
            draggable={false}
          />
          <div
            ref={overlayRef}
            className={`annotation-stage-overlay${drawMode ? " drawing" : ""}`}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={() => finishDrag(active.page)}
            onPointerCancel={() => setDragState(null)}
          >
            {pageItems.map(({ item, idx }) => {
              const bbox = item.bbox ?? { x: 0.04, y: 0.04 + ((idx - 1) % 5) * 0.08, w: 0.24, h: 0.06 };
              const selected = selectedId === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`annotation-box${selected ? " selected" : ""}`}
                  data-color={item.color}
                  data-status={item.status}
                  style={{
                    left: `${bbox.x * 100}%`,
                    top: `${bbox.y * 100}%`,
                    width: `${bbox.w * 100}%`,
                    height: `${bbox.h * 100}%`,
                  }}
                  aria-label={`批注 #${idx}：${item.content}`}
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={() => {
                    setDraftBox(null);
                    setSelectedId(selected ? null : item.id);
                  }}
                >
                  <span className="annotation-badge">#{idx}</span>
                </button>
              );
            })}

            {liveRect && (
              <div
                className="annotation-box annotation-box-draft"
                data-color={draftColor}
                style={{
                  left: `${liveRect.x * 100}%`,
                  top: `${liveRect.y * 100}%`,
                  width: `${liveRect.w * 100}%`,
                  height: `${liveRect.h * 100}%`,
                }}
              />
            )}

            {draftBox && draftBox.page === active.page && (
              <>
                <div
                  className="annotation-box annotation-box-draft"
                  data-color={draftColor}
                  style={{
                    left: `${draftBox.bbox.x * 100}%`,
                    top: `${draftBox.bbox.y * 100}%`,
                    width: `${draftBox.bbox.w * 100}%`,
                    height: `${draftBox.bbox.h * 100}%`,
                  }}
                />
                <form
                  className="annotation-popover"
                  style={popoverPosition(draftBox.bbox)}
                  onPointerDown={(e) => e.stopPropagation()}
                  onSubmit={(e) => {
                    e.preventDefault();
                    void saveDraftAnnotation(!!onRunAnnotations);
                  }}
                >
                  <div className="annotation-popover-head">
                    <strong>第 {draftBox.page} 页 · 新增批注</strong>
                    <button
                      type="button"
                      className="icon-button"
                      aria-label="取消批注"
                      onClick={() => setDraftBox(null)}
                    >
                      <X className="icon-sm" />
                    </button>
                  </div>
                  <div className="annotation-color-dots" role="group" aria-label="批注类型">
                    {COLOR_OPTIONS.map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        className={`annotation-color-dot${draftColor === opt.value ? " active" : ""}`}
                        data-color={opt.value}
                        aria-pressed={draftColor === opt.value}
                        onClick={() => setDraftColor(opt.value)}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  <textarea
                    autoFocus
                    rows={3}
                    maxLength={4000}
                    disabled={busy}
                    placeholder="描述这一区域需要核对或修改的内容…"
                    value={draftText}
                    onChange={(e) => setDraftText(e.target.value)}
                    onKeyDown={(e) => {
                      if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && draftText.trim()) {
                        e.preventDefault();
                        void saveDraftAnnotation(!!onRunAnnotations);
                      }
                    }}
                  />
                  <div className="annotation-popover-actions">
                    <button
                      type="button"
                      className="secondary"
                      disabled={busy}
                      onClick={() => setDraftBox(null)}
                    >
                      取消
                    </button>
                    <button
                      type="button"
                      className="secondary"
                      disabled={busy || !draftText.trim()}
                      onClick={() => void saveDraftAnnotation(false)}
                    >
                      仅保存
                    </button>
                    {onRunAnnotations && (
                      <button
                        type="submit"
                        className="primary"
                        disabled={busy || !draftText.trim()}
                      >
                        <Sparkles className="icon-sm" />
                        保存并让 Folio 改
                      </button>
                    )}
                  </div>
                </form>
              </>
            )}

            {selectedEntry && selectedEntry.item.bbox && (
              <div
                className="annotation-popover"
                style={popoverPosition(selectedEntry.item.bbox)}
                role="dialog"
                aria-label={`批注 #${selectedEntry.idx}`}
                onPointerDown={(e) => e.stopPropagation()}
              >
                <div className="annotation-popover-head">
                  <strong>
                    #{selectedEntry.idx} · 第 {active.page} 页 ·{" "}
                    {selectedEntry.item.status === "resolved" ? "已处理" : "待处理"}
                  </strong>
                  <button
                    type="button"
                    className="icon-button"
                    aria-label="关闭批注气泡"
                    onClick={() => setSelectedId(null)}
                  >
                    <X className="icon-sm" />
                  </button>
                </div>
                <p className="annotation-popover-body">{selectedEntry.item.content}</p>
                <div className="annotation-popover-actions">
                  <button
                    type="button"
                    className="icon-button"
                    disabled={busy}
                    aria-label={selectedEntry.item.status === "open" ? "标记为已处理" : "重新打开"}
                    title={selectedEntry.item.status === "open" ? "标记已处理" : "重新打开"}
                    onClick={() => void toggleStatus(selectedEntry.item)}
                  >
                    {selectedEntry.item.status === "open" ? (
                      <Check className="icon-sm" />
                    ) : (
                      <RotateCcw className="icon-sm" />
                    )}
                  </button>
                  <button
                    type="button"
                    className="icon-button"
                    disabled={busy}
                    aria-label="删除批注"
                    title="删除批注"
                    onClick={() => void removeAnnotation(selectedEntry.item.id)}
                  >
                    <Trash2 className="icon-sm" />
                  </button>
                  {onRunAnnotations && (
                    <button
                      type="button"
                      className="primary"
                      disabled={busy}
                      onClick={() => onRunAnnotations([selectedEntry.item])}
                    >
                      <Sparkles className="icon-sm" />
                      让 Folio 修改此处
                    </button>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {items.length > 0 && (
        <div className="annotation-strip" aria-label="全部批注列表">
          {items.map((item, index) => (
            <button
              key={item.id}
              type="button"
              className={`annotation-pill${selectedId === item.id ? " active" : ""}`}
              data-color={item.color}
              data-status={item.status}
              onClick={() => {
                setPage(item.page ?? 1);
                setDraftBox(null);
                setSelectedId(item.id);
              }}
            >
              <span>#{index + 1}</span>
              <small>P{item.page ?? 1}</small>
              <span>{item.content}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Lightweight inline annotation composer ONLY for plain-text/Markdown files without rendered pages. */
export function TextAnnotationBar({
  scope,
  targetKind,
  targetId,
  onCountChange,
  onRunAnnotations,
}: {
  scope: WorkspaceScope;
  targetKind: "document" | "artifact";
  targetId: string;
  onCountChange?: (count: number) => void;
  onRunAnnotations?: (items: AnnotationItem[]) => void;
}) {
  const [items, setItems] = useState<AnnotationItem[]>([]);
  const [content, setContent] = useState("");
  const [color, setColor] = useState<AnnotationColor>("rose");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    workspaceRequest<AnnotationItem[]>(
      scope,
      `/annotations?target_kind=${targetKind}&target_id=${encodeURIComponent(targetId)}`,
      { signal: controller.signal },
    )
      .then((rows) => {
        if (!controller.signal.aborted && !scope.signal.aborted) {
          setItems(rows);
          onCountChange?.(rows.length);
        }
      })
      .catch((reason) => {
        if (!controller.signal.aborted && !scope.signal.aborted) {
          setError(reason instanceof Error ? reason.message : "未能加载批注");
        }
      });
    return () => controller.abort();
  }, [scope, targetKind, targetId, onCountChange]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!content.trim() || busy || scope.signal.aborted) return;
    setBusy(true);
    setError("");
    try {
      const created = await workspaceRequest<AnnotationItem>(
        scope,
        "/annotations",
        json("POST", {
          target_kind: targetKind,
          target_id: targetId,
          address: "document",
          content: content.trim(),
          color,
        }),
      );
      if (scope.signal.aborted) return;
      const next = [...items, created];
      setItems(next);
      onCountChange?.(next.length);
      setContent("");
    } catch (reason) {
      if (!scope.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "保存批注失败");
      }
    } finally {
      if (!scope.signal.aborted) setBusy(false);
    }
  }

  return (
    <aside className="annotation-panel" aria-label="文档批注">
      <div className="annotation-panel-header">
        <strong>文档批注（{items.length}）</strong>
        {items.some((i) => i.status === "open") && onRunAnnotations && (
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => onRunAnnotations(items.filter((i) => i.status === "open"))}
          >
            <Sparkles className="icon-sm" />
            让 Folio 修改
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      <form className="annotation-form" onSubmit={(e) => void submit(e)}>
        <div className="annotation-color-dots" role="group" aria-label="批注类型">
          {COLOR_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              className={`annotation-color-dot${color === opt.value ? " active" : ""}`}
              data-color={opt.value}
              aria-pressed={color === opt.value}
              onClick={() => setColor(opt.value)}
            >
              {opt.label}
            </button>
          ))}
        </div>
        <textarea
          rows={2}
          maxLength={4000}
          value={content}
          onChange={(e) => setContent(e.target.value)}
          placeholder="写下针对这份文档的修改意见…"
          disabled={busy}
        />
        <div className="annotation-popover-actions">
          <button className="secondary" type="submit" disabled={busy || !content.trim()}>
            添加批注
          </button>
        </div>
      </form>
      {items.length > 0 && (
        <ul className="annotation-list">
          {items.map((item) => (
            <li key={item.id} className="annotation-card" data-color={item.color} data-status={item.status}>
              <div className="annotation-card-head">
                <span className="annotation-address">
                  {item.status === "resolved" ? "已处理" : "待处理"}
                </span>
                <div className="annotation-card-actions">
                  <button
                    type="button"
                    className="icon-button"
                    onClick={async () => {
                      await workspaceRequest(scope, `/annotations/${item.id}`, { method: "DELETE" });
                      const next = items.filter((entry) => entry.id !== item.id);
                      setItems(next);
                      onCountChange?.(next.length);
                    }}
                    aria-label="删除"
                  >
                    <Trash2 className="icon-sm" />
                  </button>
                </div>
              </div>
              <p className="annotation-body">{item.content}</p>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}
