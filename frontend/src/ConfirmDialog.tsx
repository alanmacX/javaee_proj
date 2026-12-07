import { LoaderCircle, X } from "lucide-react";
import { useId } from "react";

import { Sheet } from "./Sheet";

type Props = {
  title: string;
  description: string;
  confirmLabel: string;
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
            <X size="var(--icon-md)" />
          </button>
        </div>
        <div className="sheet-body">
          <p className="sheet-context" id={context}>
            {description}
          </p>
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
            取消
          </button>
          <button
            type="button"
            className={destructive ? "danger-button" : "primary"}
            disabled={busy}
            onClick={onConfirm}
          >
            {busy && <LoaderCircle size="var(--icon-md)" className="spin" />}
            {confirmLabel}
          </button>
        </div>
      </section>
    </Sheet>
  );
}
