import { useEffect, useState } from "react";
import type { Artifact, Conversation, Doc, Memory, Task } from "../api";
import { workspaceRequest, type WorkspaceScope } from "./useWorkspaceDirectory";

type DocumentMatch = Pick<Doc, "name" | "role"> & {
  document_id: Doc["id"];
  offset?: number | null;
  address?: string | null;
  snippet: string;
};

type ArtifactMatch = Pick<Artifact, "id" | "name"> & {
  summary: string;
  task_id: Task["id"];
  conversation_id: Conversation["id"] | null;
  partial?: boolean;
  partial_reason?: string;
};

type SearchResponse = {
  documents: DocumentMatch[];
  memories: Memory[];
  artifacts: ArtifactMatch[];
  conversations: Conversation[];
};

export type SpotlightResult =
  | { kind: "document"; item: DocumentMatch }
  | { kind: "memory"; item: Memory }
  | { kind: "artifact"; item: ArtifactMatch }
  | { kind: "conversation"; item: Conversation };

export function resultGroups(response: SearchResponse | undefined) {
  if (!response) return [];
  const groups: { label: string; items: SpotlightResult[] }[] = [
    {
      label: "资料库",
      items: response.documents.map((item) => ({ kind: "document", item })),
    },
    {
      label: "常用信息",
      items: response.memories.map((item) => ({ kind: "memory", item })),
    },
    {
      label: "生成文件",
      items: response.artifacts.map((item) => ({
        kind: "artifact",
        item: {
          ...item,
          summary: item.partial ? `部分生成 · ${item.summary}` : item.summary,
        },
      })),
    },
    {
      label: "对话",
      items: response.conversations.map((item) => ({
        kind: "conversation",
        item,
      })),
    },
  ];
  return groups.filter(({ items }) => items.length > 0);
}

type SearchState = { results: SearchResponse } | { error: string };

export function useWorkspaceSearch(scope: WorkspaceScope, query: string) {
  const [settled, setSettled] = useState<{
    workspace: string;
    query: string;
    state: SearchState;
  }>();

  useEffect(() => {
    setSettled(undefined);
    if (!query || scope.signal.aborted) return;

    const controller = new AbortController();
    const save = (state: SearchState) => {
      if (!controller.signal.aborted && !scope.signal.aborted)
        setSettled({ workspace: scope.id, query, state });
    };
    const timer = window.setTimeout(async () => {
      const params = new URLSearchParams({ q: query });
      try {
        const results = await workspaceRequest<SearchResponse>(
          scope,
          `/search?${params}`,
          { signal: controller.signal },
        );
        save({ results });
      } catch (reason) {
        save({ error: reason instanceof Error ? reason.message : "搜索失败" });
      }
    }, 180);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [scope, query]);

  return settled?.workspace === scope.id && settled.query === query
    ? settled.state
    : undefined;
}
