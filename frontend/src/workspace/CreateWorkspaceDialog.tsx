import { LoaderCircle, X } from "lucide-react";
import type { FormEvent } from "react";

import { Sheet } from "../Sheet";

export function CreateWorkspaceDialog({
  workspaceCreating,
  workspaceSaving,
  workspaceError,
  setWorkspaceCreating,
  createWorkspaceSubmit,
}: {
  workspaceCreating: string;
  workspaceSaving: boolean;
  workspaceError: string;
  setWorkspaceCreating: (value: string | null) => void;
  createWorkspaceSubmit: (event: FormEvent) => void;
}) {
  return (
    <Sheet onDismiss={() => setWorkspaceCreating(null)} busy={workspaceSaving}>
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label="新建空间"
        onSubmit={createWorkspaceSubmit}
      >
        <div className="dialog-heading">
          <h2>新建空间</h2>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭"
            disabled={workspaceSaving}
            onClick={() => setWorkspaceCreating(null)}
          >
            <X size="var(--icon-md)" />
          </button>
        </div>
        <div className="sheet-body">
          <label>
            名称
            <input
              required
              data-autofocus
              maxLength={100}
              disabled={workspaceSaving}
              placeholder="空间名称"
              value={workspaceCreating}
              onChange={(e) => setWorkspaceCreating(e.target.value)}
            />
          </label>
          {workspaceError && (
            <p className="inline-error" role="alert">
              {workspaceError}
            </p>
          )}
        </div>
        <div className="dialog-actions">
          <button
            type="button"
            className="secondary"
            disabled={workspaceSaving}
            onClick={() => setWorkspaceCreating(null)}
          >
            取消
          </button>
          <button
            type="submit"
            className="primary"
            disabled={workspaceSaving || !workspaceCreating.trim()}
          >
            {workspaceSaving && (
              <LoaderCircle size="var(--icon-md)" className="spin" />
            )}
            创建
          </button>
        </div>
      </form>
    </Sheet>
  );
}
