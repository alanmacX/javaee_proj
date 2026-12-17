import { LoaderCircle, X } from "lucide-react";
import type { UploadItem } from "../library/useLibraryActions";

const uploadLabels = {
  queued: "等待上传",
  uploading: "上传中",
  processing: "已传完，处理中",
  done: "已添加",
  failed: "失败",
};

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
  return (
    <section className="upload-feedback" aria-label="文件上传结果">
      <p className="upload-feedback-summary">
        {uploading
          ? `正在导入（已完成 ${doneCount} / ${items.length}）`
          : `上传结束：成功 ${doneCount} 个，失败 ${failedCount} 个`}
      </p>
      <ul aria-live="polite">
        {items.map(({ file, status, error, percent }, index) => (
          <li key={index}>
            {file.name} · {uploadLabels[status]}
            {status === "uploading" && percent !== undefined && ` ${percent}%`}
            {error && `：${error}`}
          </li>
        ))}
      </ul>
      {!uploading && (
        <div className="heading-actions">
          {failedCount > 0 && (
            <button className="secondary" onClick={retry}>
              重试失败文件
            </button>
          )}
          <button className="text-button" onClick={dismiss}>
            关闭
          </button>
        </div>
      )}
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
