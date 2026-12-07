import { useEffect, useState } from "react";
import type { Preview } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

export type Target = {
  kind: "document" | "artifact";
  id: string;
  address?: string;
  slot_index?: number;
  offset?: number;
  showMissing?: boolean;
  conversation_id?: string | null;
};
export type OpenPreview = (target: Target, back?: Target | "inspector") => void;
type PreviewPage = Preview & { offset?: number };
export const previewPageSize = 50;

export function usePreview() {
  const [frame, setFrame] = useState<{
    target: Target;
    back?: Target | "inspector";
    revision: number;
  } | null>(null);
  const openPreview: OpenPreview = (target, back) => {
    setFrame((current) => ({
      target,
      back,
      revision: (current?.revision ?? 0) + 1,
    }));
  };
  function closePreview() {
    setFrame(null);
  }
  function goBack() {
    if (frame?.back === "inspector") closePreview();
    else if (frame?.back) openPreview(frame.back);
  }
  function forgetDocument(id: string) {
    setFrame((old) =>
      old?.target.kind === "document" && old.target.id === id ? null : old,
    );
  }
  return {
    target: frame?.target,
    revision: frame?.revision,
    hasBack: !!frame?.back,
    openPreview,
    goBack,
    closePreview,
    forgetDocument,
  };
}

export function usePreviewContent(
  scope: WorkspaceScope,
  target: Target,
  pageOffset: number | null,
) {
  const { kind, id, address } = target;
  const offset = pageOffset ?? target.offset ?? 0;
  const focusAddress =
    kind === "document" && pageOffset === null ? address : undefined;
  const key = JSON.stringify([scope.id, kind, id, focusAddress]);
  const [response, setResponse] = useState<{
    key: string;
    offset: number;
    preview?: PreviewPage;
    error?: string;
  }>();
  useEffect(() => {
    const controller = new AbortController();
    const endpoint = kind === "document" ? "documents" : "artifacts";
    const parameters = new URLSearchParams({
      offset: String(offset),
      limit: String(previewPageSize),
    });
    if (focusAddress) parameters.set("address", focusAddress);
    const current = () => !controller.signal.aborted && !scope.signal.aborted;
    workspaceRequest<PreviewPage>(scope, `/${endpoint}/${id}?${parameters}`, {
      signal: controller.signal,
    })
      .then((data) => {
        if (current())
          setResponse({
            key,
            offset,
            preview: { ...data, offset: data.offset ?? offset },
          });
      })
      .catch((error: unknown) => {
        if (current()) {
          setResponse({
            key,
            offset,
            error: error instanceof Error ? error.message : "无法加载预览",
          });
        }
      });
    return () => controller.abort();
  }, [scope, kind, id, offset, focusAddress, key]);
  const matching = response?.key === key ? response : undefined;
  const loading = matching?.offset !== offset;
  return {
    preview: matching?.preview,
    previewError: loading ? undefined : matching?.error,
    loading,
  };
}
