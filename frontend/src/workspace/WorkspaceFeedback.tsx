import { AlertCircle, CheckCircle2, LoaderCircle, RotateCcw, X } from "lucide-react";
import { DocBadge } from "../library/documentLabels";
import type { UploadItem } from "../library/useLibraryActions";

const uploadLabels: Record<UploadItem["status"], string> = {
  queued: "排队中",
  uploading: "上传中",
  processing: "解析中",
  done: "已完成",
  failed: "失败",
};

function itemProgress(item: UploadItem): number {
  if (item.status === "done" || item.status === "failed") return 100;
  if (item.status === "processing") return 88;
  if (item.status === "uploading") return Math.max(8, Math.round((item.percent ?? 12) * 0.82));
  return 0;
}

export function UploadFeedback({
  items,
  uploading,
  retry,
  dismiss,
}: {
  items: UploadItem[];
  uploading: boolean;
  retry: () => void;
  dismiss: () => void;
}) {
  const doneCount = items.filter((item) => item.status === "done").length;
  const failedCount = items.filter((item) => item.status === "failed").length;
  const totalProgress = items.length
    ? Math.round(items.reduce((sum, item) => sum + itemProgress(item), 0) / items.length)
    : 0;

  return (
    <section className="upload-tray" aria-label="文件导入队列">
      <div className="upload-tray-head">
        <div className="upload-tray-status">
          {uploading ? (
            <LoaderCircle className="spin icon-sm" aria-hidden="true" />
          ) : failedCount > 0 ? (
            <AlertCircle className="icon-sm upload-icon-warn" aria-hidden="true" />
          ) : (
            <CheckCircle2 className="icon-sm upload-icon-ok" aria-hidden="true" />
          )}
          <strong className="upload-feedback-summary">
            {uploading
              ? `正在导入文件（${doneCount} / ${items.length}）`
              : `导入结束：${doneCount} 个成功${failedCount ? `，${failedCount} 个失败` : ""}`}
          </strong>
          <span className="upload-tray-percent">{totalProgress}%</span>
        </div>
        {!uploading && (
          <div className="upload-tray-actions">
            {failedCount > 0 && (
              <button type="button" className="text-button" onClick={retry}>
                <RotateCcw className="icon-sm" />
                重试失败
              </button>
            )}
            <button
              type="button"
              className="icon-button"
              aria-label="关闭导入队列"
              onClick={dismiss}
            >
              <X className="icon-sm" />
            </button>
          </div>
        )}
      </div>

      <div
        className="upload-progress-track"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={totalProgress}
      >
        <div
          className={`upload-progress-fill${failedCount > 0 && !uploading ? " has-error" : ""}`}
          style={{ width: `${totalProgress}%` }}
        />
      </div>

      <ul className="upload-item-list" aria-live="polite">
        {items.map((item) => {
          const pct = itemProgress(item);
          return (
            <li
              key={item.operationId}
              className="upload-item-row"
              data-status={item.status}
            >
              <DocBadge name={item.file.name} size="sm" />
              <div className="upload-item-main">
                <div className="upload-item-top">
                  <span className="upload-item-name" title={item.file.name}>
                    {item.file.name}
                  </span>
                  <span className="upload-item-state">
                    {item.status === "uploading" && item.percent !== undefined
                      ? `${uploadLabels[item.status]} ${item.percent}%`
                      : uploadLabels[item.status]}
                  </span>
                </div>
                <div className="upload-item-bar">
                  <div
                    className={`upload-item-bar-fill${item.status === "processing" ? " indeterminate" : ""}`}
                    style={{ width: `${pct}%` }}
                  />
                </div>
                {item.error && <small className="upload-item-error">{item.error}</small>}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export function ErrorBanner({
  error,
  dismiss,
}: {
  error: string;
  dismiss: () => void;
}) {
  if (!error) return null;
  return (
    <div className="error-banner" role="alert">
      <span>{error}</span>
      <button className="icon-button" aria-label="关闭提示" onClick={dismiss}>
        <X className="icon-md" />
      </button>
    </div>
  );
}

export function Loading() {
  return (
    <div className="loading" role="status">
      <LoaderCircle className="spin icon-lg" aria-hidden="true" />
      加载中…
    </div>
  );
}
