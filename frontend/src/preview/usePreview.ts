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
  offset?: number;
};
export type OpenPreview = (target: Target, back?: Target) => void;
type PreviewPage = Preview & { offset?: number };

export function usePreview() {
  const [frame, setFrame] = useState<{
    target: Target;
    back?: Target;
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
    if (frame?.back) openPreview(frame.back);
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
  const [preview, setPreview] = useState<PreviewPage | null>(null);
  const [previewError, setPreviewError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const endpoint = target.kind === "document" ? "documents" : "artifacts";
    const parameters = new URLSearchParams({
      offset: String(pageOffset ?? target.offset ?? 0),
      limit: "50",
    });
    if (target.address && pageOffset === null)
      parameters.set("address", target.address);
    setPreview(null);
    setPreviewError("");
    const current = () => !controller.signal.aborted && !scope.signal.aborted;
    workspaceRequest<PreviewPage>(
      scope,
      `/${endpoint}/${target.id}?${parameters}`,
      {
        signal: controller.signal,
      },
    )
      .then((data) => {
        if (current()) setPreview(data);
      })
      .catch((error: unknown) => {
        if (current())
          setPreviewError(
            error instanceof Error ? error.message : "无法加载预览",
          );
      });
    return () => controller.abort();
  }, [scope, target, pageOffset]);
  return { preview, previewError };
}
