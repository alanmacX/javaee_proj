import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { api, json, type Provider, type Workspace } from "../api";

export type WorkspaceScope = { id: string; base: string; signal: AbortSignal };

export function workspaceRequest<T>(
  scope: WorkspaceScope,
  path: string,
  options?: RequestInit,
) {
  const signal = options?.signal
    ? AbortSignal.any([scope.signal, options.signal])
    : scope.signal;
  return api<T>(`${scope.base}${path}`, { ...options, signal });
}

export function useWorkspaceDirectory() {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [scope, setScope] = useState<WorkspaceScope | null>(null);
  const [provider, setProvider] = useState<Provider | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [workspaceCreating, setWorkspaceCreating] = useState<string | null>(
    null,
  );
  const [workspaceSaving, setWorkspaceSaving] = useState(false);
  const [workspaceError, setWorkspaceError] = useState("");
  const current = useRef<{ id: string; controller: AbortController } | null>(
    null,
  );
  const lifetime = useRef<AbortController | null>(null);

  const selectWorkspace = useCallback((id: string) => {
    if (current.current?.id === id) return;
    current.current?.controller.abort();
    const controller = new AbortController();
    current.current = { id, controller };
    localStorage.setItem("folio.workspace", id);
    setScope({ id, base: `/api/workspaces/${id}`, signal: controller.signal });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    lifetime.current = controller;
    async function load() {
      const [spaces, config] = await Promise.all([
        api<Workspace[]>("/api/workspaces", { signal }),
        api<Provider>("/api/settings", { signal }),
      ]);
      const available = spaces.length
        ? spaces
        : [
            await api<Workspace>("/api/workspaces", {
              ...json("POST", { name: "默认空间" }),
              signal,
            }),
          ];
      if (signal.aborted) return;
      setWorkspaces(available);
      setProvider(config);
      const remembered = localStorage.getItem("folio.workspace");
      selectWorkspace(
        available.find((space) => space.id === remembered)?.id ??
          available[0].id,
      );
    }
    load()
      .catch((error: unknown) => {
        if (!signal.aborted)
          setError(error instanceof Error ? error.message : "加载失败");
      })
      .finally(() => {
        if (!signal.aborted) setLoading(false);
      });
    return () => {
      controller.abort();
      current.current?.controller.abort();
      current.current = null;
    };
  }, [selectWorkspace]);

  function changeWorkspace(id: string) {
    if (id === "__create__") {
      setWorkspaceError("");
      setWorkspaceCreating("");
    } else {
      selectWorkspace(id);
    }
  }

  async function createWorkspace(event: FormEvent) {
    event.preventDefault();
    const signal = lifetime.current?.signal;
    if (!signal || !workspaceCreating?.trim() || workspaceSaving) return false;
    setWorkspaceSaving(true);
    setWorkspaceError("");
    try {
      const created = await api<Workspace>("/api/workspaces", {
        ...json("POST", { name: workspaceCreating.trim() }),
        signal,
      });
      if (signal.aborted) return false;
      setWorkspaces((old) => [...old, created]);
      selectWorkspace(created.id);
      setWorkspaceCreating(null);
      return true;
    } catch (error) {
      if (!signal.aborted)
        setWorkspaceError(error instanceof Error ? error.message : "创建失败");
      return false;
    } finally {
      if (!signal.aborted) setWorkspaceSaving(false);
    }
  }

  return {
    scope,
    workspaces,
    provider,
    setProvider,
    loading,
    error,
    setError,
    changeWorkspace,
    createWorkspace,
    workspaceCreating,
    setWorkspaceCreating,
    workspaceSaving,
    workspaceError,
  };
}
