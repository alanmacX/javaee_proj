import { LoaderCircle, Trash2, X } from "lucide-react";
import type { FormEvent } from "react";

import { Sheet } from "../Sheet";
import type { MemoryEdit } from "./useMemoryEditor";

export function MemoryDialog({
  memoryEdit,
  memorySaving,
  memoryError,
  setMemoryEdit,
  removeMemory,
  saveMemory,
}: {
  memoryEdit: MemoryEdit;
  memorySaving: boolean;
  memoryError: string;
  setMemoryEdit: (edit: MemoryEdit | null) => void;
  removeMemory: () => void;
  saveMemory: (event: FormEvent) => void;
}) {
  return (
    <Sheet onDismiss={() => setMemoryEdit(null)} busy={memorySaving}>
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label="常用信息"
        onSubmit={saveMemory}
      >
        <div className="dialog-heading">
          <h2>常用信息</h2>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭"
            disabled={memorySaving}
            onClick={() => setMemoryEdit(null)}
          >
            <X size="var(--icon-md)" />
          </button>
        </div>
        <div className="sheet-body">
          <label>
            名称
            <input
              required
              disabled={memorySaving}
              maxLength={80}
              data-autofocus
              placeholder="如：学号、邮箱、填表偏好"
              value={memoryEdit.label}
              readOnly={!!memoryEdit.original}
              onChange={(e) =>
                setMemoryEdit({ ...memoryEdit, label: e.target.value })
              }
            />
          </label>
          <label>
            内容
            <textarea
              required
              disabled={memorySaving}
              rows={4}
              maxLength={4000}
              value={memoryEdit.value}
              onChange={(e) =>
                setMemoryEdit({ ...memoryEdit, value: e.target.value })
              }
              placeholder="具体内容…"
            />
          </label>
          {memoryError && (
            <p className="inline-error" role="alert">
              {memoryError}
            </p>
          )}
        </div>
        <div className="dialog-actions">
          {memoryEdit.id && (
            <button
              type="button"
              className="danger-button"
              disabled={memorySaving}
              onClick={removeMemory}
            >
              <Trash2 size="var(--icon-sm)" />
              删除
            </button>
          )}
          <button
            type="button"
            className="secondary"
            disabled={memorySaving}
            onClick={() => setMemoryEdit(null)}
          >
            取消
          </button>
          <button className="primary" type="submit" disabled={memorySaving}>
            {memorySaving && (
              <LoaderCircle size="var(--icon-md)" className="spin" />
            )}
            保存
          </button>
        </div>
      </form>
    </Sheet>
  );
}
