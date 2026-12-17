import { useCallback, useEffect, useRef, useState } from "react";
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
  const [scope, setScope] = useState<WorkspaceScope | null>(null);
  const [provider, setProvider] = useState<Provider | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const current = useRef<{ id: string; controller: AbortController } | null>(
    null,
  );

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
    async function load() {
      const [spaces, config] = await Promise.all([
        api<Workspace[]>("/api/workspaces", { signal }),
        api<Provider>("/api/settings", { signal }),
      ]);
      const available = spaces.length
        ? spaces
        : [
            await api<Workspace>("/api/workspaces", {
              ...json("POST", { name: "默认工作台" }),
              signal,
            }),
          ];
      if (signal.aborted) return;
      setProvider(config);
      const remembered = localStorage.getItem("folio.workspace");
      selectWorkspace(
        available.find((space) => space.id === remembered)?.id ??
          available[0].id,
      );
    }
    load()
      .catch((err: unknown) => {
        if (!signal.aborted)
          setError(err instanceof Error ? err.message : "加载失败");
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

  return {
    scope,
    provider,
    setProvider,
    loading,
    error,
    setError,
  };
}
