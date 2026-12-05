import { LoaderCircle, X } from "lucide-react";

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
        <X size="var(--icon-md)" />
      </button>
    </div>
  );
}

export function Loading() {
  return (
    <div className="loading" role="status">
      <LoaderCircle className="spin" size="var(--icon-lg)" aria-hidden="true" />
      加载中…
    </div>
  );
}
