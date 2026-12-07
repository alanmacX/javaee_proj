import { useCallback, useEffect, useRef, useState } from "react";
import type { Conversation, Doc, ExtractionRecord, Memory } from "../api";
import { workspaceRequest, type WorkspaceScope } from "./useWorkspaceDirectory";

export function useWorkspaceResources(
  scope: WorkspaceScope,
  fail: (error: unknown) => void,
) {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [memories, setMemories] = useState<Memory[]>([]);
  const [extractions, setExtractions] = useState<ExtractionRecord[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(true);
  const revision = useRef(0);
  const applied = useRef(0);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    const requested = ++revision.current;
    const [documents, facts, extracted] = await Promise.all([
      workspaceRequest<Doc[]>(scope, "/documents", { signal }),
      workspaceRequest<Memory[]>(scope, "/memories", { signal }),
      workspaceRequest<ExtractionRecord[]>(scope, "/extractions", { signal }),
    ]);
    if (scope.signal.aborted || signal?.aborted || requested < applied.current)
      return;
    applied.current = requested;
    setDocs(documents);
    setMemories(facts);
    setExtractions(extracted);
  }, [scope]);

  useEffect(() => {
    Promise.all([
      refresh(),
      workspaceRequest<Conversation[]>(scope, "/conversations"),
    ])
      .then(([, sessions]) => {
        if (!scope.signal.aborted) setConversations(sessions);
      })
      .catch(fail)
      .finally(() => {
        if (!scope.signal.aborted) setLoading(false);
      });
  }, [scope, refresh, fail]);

  const memoryDocuments = new Set(memories.map((memory) => memory.document_id));
  const templates = docs.filter((doc) => doc.role === "template");
  const sources = docs.filter(
    (doc) => doc.role === "source" && !memoryDocuments.has(doc.id),
  );
  return {
    docs,
    memories,
    extractions,
    conversations,
    setConversations,
    loading,
    templates,
    sources,
    memoryDocuments,
    refresh,
  };
}
