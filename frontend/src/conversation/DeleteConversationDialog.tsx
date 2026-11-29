import { LoaderCircle, X } from "lucide-react";
import { Sheet } from "../Sheet";

export function DeleteConversationDialog({
  title,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  title: string;
  busy: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <Sheet onDismiss={onCancel} busy={busy}>
      <section
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-conversation-title"
        aria-describedby="delete-conversation-description"
      >
        <div className="dialog-heading">
          <h2 id="delete-conversation-title">删除对话</h2>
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
          <p className="sheet-context" id="delete-conversation-description">
            删除《{title}》？此操作无法撤销。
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
            className="danger-button"
            disabled={busy}
            onClick={onConfirm}
          >
            {busy && <LoaderCircle size="var(--icon-md)" className="spin" />}
            确认删除
          </button>
        </div>
      </section>
    </Sheet>
  );
}
