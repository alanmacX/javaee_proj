import { X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { Sheet } from "../Sheet";

function defaultPasteTitle() {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `粘贴资料-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}`;
}

export function PasteTextDialog({
  busy,
  onClose,
  onSave,
}: {
  busy: boolean;
  onClose: () => void;
  onSave: (files: FileList) => void;
}) {
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = content.trim();
    if (!trimmed || busy) return;
    const rawName = (title.trim() || defaultPasteTitle()).replace(/[\\/:*?"<>|]/g, "_");
    const filename = /\.(txt|md)$/i.test(rawName) ? rawName : `${rawName}.txt`;
    const dt = new DataTransfer();
    dt.items.add(new File([trimmed], filename, { type: "text/plain;charset=utf-8" }));
    onSave(dt.files);
    onClose();
  }

  return (
    <Sheet onDismiss={onClose} busy={busy} fallbackFocus=".library-heading .secondary">
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label="粘贴文本为资料"
        onSubmit={submit}
      >
        <div className="dialog-heading">
          <h2>粘贴文本为资料</h2>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭"
            disabled={busy}
            onClick={onClose}
          >
            <X className="icon-md" />
          </button>
        </div>
        <div className="sheet-body">
          <label>
            资料名称（可选）
            <input
              disabled={busy}
              maxLength={80}
              placeholder="默认自动生成名称，如：个人基本信息与备忘"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <label>
            粘贴文本内容
            <textarea
              required
              disabled={busy}
              rows={8}
              data-autofocus
              placeholder="直接粘贴个人备忘、通知原文、报销须知等文本…"
              value={content}
              onChange={(event) => setContent(event.target.value)}
            />
          </label>
        </div>
        <div className="dialog-actions">
          <button type="button" className="secondary" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="submit" className="primary" disabled={busy || !content.trim()}>
            保存为资料
          </button>
        </div>
      </form>
    </Sheet>
  );
}
