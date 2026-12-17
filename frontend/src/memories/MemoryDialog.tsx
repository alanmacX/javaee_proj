import { LoaderCircle, Trash2, X } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { ConfirmDialog } from "../ConfirmDialog";
import { Sheet } from "../Sheet";
import type { MemoryEdit } from "./useMemoryEditor";

const memoryPageAction = ".memory-page .heading-actions .primary";

export function MemoryDialog({
  memoryEdit,
  categories = [],
  memorySaving,
  memoryError,
  clearMemoryError,
  setMemoryEdit,
  removeMemory,
  saveMemory,
}: {
  memoryEdit: MemoryEdit;
  categories?: string[];
  memorySaving: boolean;
  memoryError: string;
  clearMemoryError: () => void;
  setMemoryEdit: (edit: MemoryEdit | null) => void;
  removeMemory: () => void;
  saveMemory: (event: FormEvent) => void;
}) {
  const [confirmingRemoval, setConfirmingRemoval] = useState(false);
  const categoryListId = useId();
  const title = memoryEdit.id ? "编辑常用信息" : "添加常用信息";

  return (
    <>
      <Sheet
        onDismiss={() => setMemoryEdit(null)}
        busy={memorySaving}
        fallbackFocus={memoryPageAction}
      >
        <form
          className="dialog"
          role="dialog"
          aria-modal="true"
          aria-label={title}
          onSubmit={saveMemory}
        >
          <div className="dialog-heading">
            <h2>{title}</h2>
            <button
              type="button"
              className="icon-button"
              aria-label="关闭"
              disabled={memorySaving}
              onClick={() => setMemoryEdit(null)}
            >
              <X className="icon-md" />
            </button>
          </div>
          <div className="sheet-body">
            <label>
              名称
              <input
                required
                disabled={memorySaving}
                maxLength={80}
                data-autofocus={!memoryEdit.original || undefined}
                placeholder="如：学号、邮箱、填表偏好"
                value={memoryEdit.label}
                readOnly={!!memoryEdit.original}
                onChange={(e) =>
                  setMemoryEdit({ ...memoryEdit, label: e.target.value })
                }
              />
            </label>
            <label>
              分组（可选）
              <input
                disabled={memorySaving}
                maxLength={40}
                list={categories.length ? categoryListId : undefined}
                placeholder="如：个人身份、联系方式、项目信息、财务收款"
                value={memoryEdit.category ?? ""}
                onChange={(e) =>
                  setMemoryEdit({ ...memoryEdit, category: e.target.value })
                }
              />
              {categories.length > 0 && (
                <datalist id={categoryListId}>
                  {categories.map((cat) => (
                    <option key={cat} value={cat} />
                  ))}
                </datalist>
              )}
            </label>
            <label>
              内容
              <textarea
                required
                disabled={memorySaving}
                rows={4}
                maxLength={4000}
                data-autofocus={!!memoryEdit.original || undefined}
                value={memoryEdit.value}
                onChange={(e) =>
                  setMemoryEdit({ ...memoryEdit, value: e.target.value })
                }
                placeholder="具体内容…"
              />
            </label>
            {memoryError && !confirmingRemoval && (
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
                onClick={() => {
                  clearMemoryError();
                  setConfirmingRemoval(true);
                }}
              >
                <Trash2 className="icon-sm" />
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
                <LoaderCircle className="spin icon-md" />
              )}
              保存
            </button>
          </div>
        </form>
      </Sheet>
      {confirmingRemoval && (
        <ConfirmDialog
          title="删除常用信息"
          description={`删除「${memoryEdit.label}」？此操作无法撤销。`}
          confirmLabel="确认删除"
          destructive
          busy={memorySaving}
          error={memoryError}
          fallbackFocus={memoryPageAction}
          onCancel={() => {
            clearMemoryError();
            setConfirmingRemoval(false);
          }}
          onConfirm={removeMemory}
        />
      )}
    </>
  );
}
