import { Check, ChevronLeft, ChevronRight, Download, MessageSquarePlus, RotateCcw, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import {
  json,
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

const COLOR_LABELS: { value: AnnotationColor; label: string }[] = [
  { value: "amber", label: "重点" },
  { value: "blue", label: "核对" },
  { value: "green", label: "确认" },
  { value: "rose", label: "疑问" },
];

export function RenderedPagesView({
  scope,
  targetKind,
  targetId,
  name,
  initialPage,
  onSelectPageAddress,
}: {
  scope: WorkspaceScope;
  targetKind: "document" | "artifact";
  targetId: string;
  name?: string;
  initialPage?: number;
  onSelectPageAddress?: (address: string) => void;
}) {
  const [info, setInfo] = useState<RenderInfo | null>(null);
  const [error, setError] = useState("");
  const [page, setPage] = useState(initialPage || 1);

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

  if (error) {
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
  const active = info.pages[Math.min(page - 1, info.pages.length - 1)];
  return (
    <div className="rendered-pages">
      <div className="rendered-toolbar">
        <div className="rendered-nav">
          <button
            className="secondary"
            disabled={page <= 1}
            onClick={() => {
              const next = Math.max(1, page - 1);
              setPage(next);
              onSelectPageAddress?.(`page:${next}`);
            }}
          >
            <ChevronLeft className="icon-sm" />
            上一页
          </button>
          <span className="rendered-indicator">
            第 {active.page} / {info.page_count} 页
          </span>
          <button
            className="secondary"
            disabled={page >= info.page_count}
            onClick={() => {
              const next = Math.min(info.page_count, page + 1);
              setPage(next);
              onSelectPageAddress?.(`page:${next}`);
            }}
          >
            下一页
            <ChevronRight className="icon-sm" />
          </button>
        </div>
        {onSelectPageAddress && (
          <button
            className="text-button"
            onClick={() => onSelectPageAddress(`page:${active.page}`)}
          >
            定位批注到 page:{active.page}
          </button>
        )}
      </div>
      <div className="rendered-stage">
        <img
          className="rendered-page-image"
          src={active.url}
          alt={`${name ?? "文档"} 第 ${active.page} 页`}
        />
      </div>
    </div>
  );
}

export function AnnotationDrawer({
  scope,
  targetKind,
  targetId,
  defaultAddress,
  onCountChange,
}: {
  scope: WorkspaceScope;
  targetKind: "document" | "artifact";
  targetId: string;
  defaultAddress: string;
  onCountChange?: (count: number) => void;
}) {
  const [items, setItems] = useState<AnnotationItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [address, setAddress] = useState(defaultAddress);
  const [content, setContent] = useState("");
  const [color, setColor] = useState<AnnotationColor>("amber");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [exported, setExported] = useState<AnnotationExportResult | null>(null);

  useEffect(() => {
    setAddress(defaultAddress);
  }, [defaultAddress]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    setExported(null);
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
      })
      .finally(() => {
        if (!controller.signal.aborted && !scope.signal.aborted) {
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, [scope, targetKind, targetId, onCountChange]);

  async function submitAnnotation(event: FormEvent) {
    event.preventDefault();
    if (!address.trim() || !content.trim() || busy || scope.signal.aborted) return;
    setBusy(true);
    setError("");
    try {
      const created = await workspaceRequest<AnnotationItem>(
        scope,
        "/annotations",
        json("POST", {
          target_kind: targetKind,
          target_id: targetId,
          address: address.trim(),
          content: content.trim(),
          color,
        }),
      );
      if (scope.signal.aborted) return;
      const next = [...items, created];
      setItems(next);
      onCountChange?.(next.length);
      setContent("");
      setExported(null);
    } catch (reason) {
      if (!scope.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "添加批注失败");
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
        json("PATCH", {
          status: item.status === "open" ? "resolved" : "open",
        }),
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

  return (
    <aside className="annotation-panel" aria-label="文档批注">
      <div className="annotation-panel-header">
        <strong>自由批注（{items.length}）</strong>
        <button
          type="button"
          className="secondary"
          disabled={!items.length || busy}
          onClick={() => void handleExport()}
        >
          <Download className="icon-sm" />
          导出原生批注文件
        </button>
      </div>
      {exported && (
        <div className="annotation-export-banner" role="status">
          <span>已写入原生批注（{exported.annotation_count} 条）：</span>
          <a href={exported.download_url}>{exported.name}</a>
        </div>
      )}
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      <form className="annotation-form" onSubmit={(e) => void submitAnnotation(e)}>
        <div className="annotation-form-row">
          <input
            aria-label="批注锚点位置"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            placeholder="位置如 page:1、paragraph:0、Sheet1!B2"
            disabled={busy}
          />
          <select
            aria-label="批注类型"
            value={color}
            onChange={(e) => setColor(e.target.value as AnnotationColor)}
            disabled={busy}
          >
            {COLOR_LABELS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <div className="annotation-form-row">
          <input
            aria-label="批注内容"
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder="输入修改意见、核对备忘或审批批注…"
            disabled={busy}
          />
          <button
            type="submit"
            className="primary"
            disabled={busy || !address.trim() || !content.trim()}
          >
            <MessageSquarePlus className="icon-sm" />
            添加
          </button>
        </div>
      </form>
      {loading ? (
        <Loading />
      ) : items.length === 0 ? (
        <p className="panel-empty">暂无批注，可直接填写位置与内容，并导出为 PDF/Word/Excel 原生批注文件。</p>
      ) : (
        <ul className="annotation-list">
          {items.map((item) => (
            <li
              key={item.id}
              className={`annotation-item${item.status === "resolved" ? " resolved" : ""}`}
            >
              <div className="annotation-item-meta">
                <span className={`annotation-dot annotation-dot-${item.color}`} />
                <span className="annotation-address">{item.address}</span>
                <span className="annotation-author">{item.author}</span>
                <div className="annotation-actions">
                  <button
                    type="button"
                    className="icon-button"
                    aria-label={item.status === "open" ? "标记已处理" : "重新打开"}
                    onClick={() => void toggleStatus(item)}
                    disabled={busy}
                  >
                    {item.status === "open" ? (
                      <Check className="icon-sm" />
                    ) : (
                      <RotateCcw className="icon-sm" />
                    )}
                  </button>
                  <button
                    type="button"
                    className="icon-button"
                    aria-label="删除批注"
                    onClick={() => void removeAnnotation(item.id)}
                    disabled={busy}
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
