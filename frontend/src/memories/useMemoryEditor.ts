import { useEffect, useState, type FormEvent } from "react";
import { json } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

export type MemoryEdit = {
  id?: string;
  label: string;
  value: string;
  category?: string;
  original?: string;
};

export function useMemoryEditor(
  scope: WorkspaceScope,
  refresh: () => Promise<void>,
  notify: (notice: string) => void,
  fail: (reason: unknown) => void,
) {
  const [memoryEdit, setMemoryEdit] = useState<MemoryEdit | null>(null);
  const [memorySaving, setMemorySaving] = useState(false);
  const [memoryError, setMemoryError] = useState("");
  const open = memoryEdit !== null;
  useEffect(() => setMemoryError(""), [open]);

  async function persist(path: string, options: RequestInit, failure: string) {
    if (memorySaving || scope.signal.aborted) return;
    setMemorySaving(true);
    setMemoryError("");
    try {
      await workspaceRequest(scope, path, options);
      if (scope.signal.aborted) return;
      await refresh().catch(fail);
      if (scope.signal.aborted) return;
      setMemoryEdit(null);
      notify(options.method === "PUT" ? "已保存" : "已删除常用信息");
    } catch (error) {
      if (!scope.signal.aborted)
        setMemoryError(error instanceof Error ? error.message : failure);
    } finally {
      if (!scope.signal.aborted) setMemorySaving(false);
    }
  }

  function saveMemory(event: FormEvent) {
    event.preventDefault();
    if (memoryEdit) {
      void persist(
        "/memories",
        json("PUT", {
          label: memoryEdit.label,
          value: memoryEdit.value,
          category: memoryEdit.category?.trim() ?? "",
        }),
        "保存失败",
      );
    }
  }

  function removeMemory() {
    if (memoryEdit?.id) {
      void persist(
        `/memories/${memoryEdit.id}`,
        { method: "DELETE" },
        "删除失败",
      );
    }
  }

  return {
    memoryEdit,
    setMemoryEdit,
    memoryError,
    memorySaving,
    clearMemoryError: () => setMemoryError(""),
    saveMemory,
    removeMemory,
  };
}
