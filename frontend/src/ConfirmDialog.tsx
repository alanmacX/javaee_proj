import { LoaderCircle, X } from "lucide-react";
import { useId, type ReactNode } from "react";

import { Sheet } from "./Sheet";

type Props = {
  title: string;
  description: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  destructive?: boolean;
  busy: boolean;
  error: string;
  fallbackFocus?: string;
  onCancel: () => void;
  onConfirm: () => void;
};

export function ConfirmDialog({
  title,
  description,
  confirmLabel,
  cancelLabel = "取消",
  destructive = false,
  busy,
  error,
  fallbackFocus,
  onCancel,
  onConfirm,
}: Props) {
  const label = useId();
  const context = useId();

  return (
    <Sheet onDismiss={onCancel} busy={busy} fallbackFocus={fallbackFocus}>
      <section
        className="dialog confirm-dialog"
        role="dialog"
        aria-modal="true"
        aria-busy={busy}
        aria-labelledby={label}
        aria-describedby={context}
        tabIndex={-1}
      >
        <div className="dialog-heading">
          <h2 id={label}>{title}</h2>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭"
            disabled={busy}
            onClick={onCancel}
          >
            <X className="icon-md" />
          </button>
        </div>
        <div className="sheet-body">
          <div className="sheet-context" id={context}>
            {description}
          </div>
          {error && (
            <p className="inline-error" role="alert">
              {error}
            </p>
          )}
        </div>
        <div className="dialog-actions">
          <button
            type="button"
            className="secondary"
            data-autofocus
            disabled={busy}
            onClick={onCancel}
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            className={destructive ? "danger-button" : "primary"}
            disabled={busy}
            onClick={onConfirm}
          >
            {busy && <LoaderCircle className="spin icon-md" />}
            {confirmLabel}
          </button>
        </div>
      </section>
    </Sheet>
  );
}
