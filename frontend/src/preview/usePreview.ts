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
  const [preview, setPreview] = useState<PreviewPage | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const endpoint = target.kind === "document" ? "documents" : "artifacts";
    const offset = pageOffset ?? target.offset ?? 0;
    const parameters = new URLSearchParams({
      offset: String(offset),
      limit: String(previewPageSize),
    });
    if (target.kind === "document" && target.address && pageOffset === null)
      parameters.set("address", target.address);
    setLoading(true);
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
        if (current()) setPreview({ ...data, offset: data.offset ?? offset });
      })
      .catch((error: unknown) => {
        if (current()) {
          setPreview(null);
          setPreviewError(
            error instanceof Error ? error.message : "无法加载预览",
          );
        }
      })
      .finally(() => {
        if (current()) setLoading(false);
      });
    return () => controller.abort();
  }, [scope, target, pageOffset]);
  return { preview, previewError, loading };
}
