import { useEffect, useState } from "react";
import type { Conversation } from "../api";
import type { usePreview } from "../preview/usePreview";
import type { Page } from "./NavigationRail";
import type { useWorkspaceResources } from "./useWorkspaceResources";
import type { SpotlightResult } from "./workspaceSearch";

type Options = {
  page: Page;
  navigate: (page: Page) => void;
  preview: Pick<ReturnType<typeof usePreview>, "openPreview" | "closePreview">;
  openConversation: (session: Conversation) => void;
  sending: boolean;
  submitting: boolean;
  prepareNavigation: () => void;
  resources: ReturnType<typeof useWorkspaceResources>;
  fail: (error: unknown) => void;
};

export function useWorkspaceSearchResults({
  page,
  navigate,
  preview,
  openConversation,
  sending,
  submitting,
  prepareNavigation,
  resources,
  fail,
}: Options) {
  const [memoryFocus, setMemoryFocus] = useState<{ id: string } | null>(null);
  const [pending, setPending] = useState<SpotlightResult | null>(null);

  useEffect(() => {
    if (page !== "memories") setMemoryFocus(null);
  }, [page]);

  useEffect(() => {
    if (pending && !blocked(pending)) openSearchResult(pending);
  });

  function blocked(result: SpotlightResult) {
    return submitting || (sending && result.kind === "conversation");
  }

  function openSearchResult(result: SpotlightResult) {
    if (blocked(result)) {
      setPending(result);
      return;
    }
    setPending(null);
    prepareNavigation();
    const { kind, item } = result;
    switch (kind) {
      case "document":
        preview.openPreview({
          kind,
          id: item.document_id,
          address: item.address ?? undefined,
          offset: item.offset ?? undefined,
        });
        break;
      case "artifact":
        preview.openPreview({
          kind,
          id: item.id,
          conversation_id: item.conversation_id,
        });
        break;
      case "memory":
        preview.closePreview();
        navigate("memories");
        setMemoryFocus({ id: item.id });
        if (!resources.memories.some(({ id }) => id === item.id)) {
          void resources.refresh().catch(fail);
        }
        break;
      case "conversation": {
        const session = resources.conversations.find(
          ({ id }) => id === item.id,
        );
        if (!session) {
          resources.setConversations((current) =>
            current.some(({ id }) => id === item.id)
              ? current
              : [item, ...current],
          );
        }
        preview.closePreview();
        openConversation(session ?? item);
        break;
      }
    }
  }

  return { memoryFocus, openSearchResult };
}
