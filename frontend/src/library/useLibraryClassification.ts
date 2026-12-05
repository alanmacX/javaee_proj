import { useEffect, useState } from "react";
import type { ClassificationJob } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

const pollInterval = 750;
const retryDelays = [1500, 3000, 5000];

type Options = {
  scope: WorkspaceScope;
  enabled: boolean;
  hasDocuments: boolean;
  refresh: (signal: AbortSignal) => Promise<void>;
  fail: (error: unknown) => void;
  setError: (error: string) => void;
  notify: (message: string) => void;
};

function completionMessage({ items }: ClassificationJob) {
  const semantic = items.filter(
    (item) => item.recognition_source === "语义识别",
  ).length;
  const structural = items.filter(
    (item) => item.recognition_source === "结构识别",
  ).length;
  const counts = [
    semantic && `${semantic} 份语义识别`,
    structural && `${structural} 份结构识别`,
  ].filter(Boolean);
  return ["智能分类完成", ...counts].join(" · ");
}

export function useLibraryClassification({
  scope,
  enabled,
  hasDocuments,
  refresh,
  fail,
  setError,
  notify,
}: Options) {
  const [job, setJob] = useState<{ id?: string } | null>(null);
  const [recovering, setRecovering] = useState(true);

  useEffect(() => {
    if (!enabled || scope.signal.aborted) return;
    const controller = new AbortController();
    const signal = AbortSignal.any([scope.signal, controller.signal]);
    setRecovering(true);
    workspaceRequest<ClassificationJob | null>(scope, "/classify", { signal })
      .then((active) => {
        if (!signal.aborted && active)
          setJob((current) => current ?? { id: active.id });
      })
      .catch((error: unknown) => {
        if (!signal.aborted) fail(error);
      })
      .finally(() => {
        if (!signal.aborted) setRecovering(false);
      });
    return () => controller.abort();
  }, [scope, enabled, fail]);

  function classify() {
    if (!enabled || !hasDocuments || recovering || job || scope.signal.aborted)
      return;
    setError("");
    setJob((current) => current ?? {});
  }

  useEffect(() => {
    if (!job || scope.signal.aborted) return;
    const { id } = job;
    if (!enabled) {
      if (!id) setJob(null);
      return;
    }

    const controller = new AbortController();
    const signal = AbortSignal.any([scope.signal, controller.signal]);
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;

    function reportError(error: unknown) {
      if (signal.aborted) return;
      setJob(null);
      fail(error);
    }

    async function poll(id: string) {
      if (signal.aborted) return;
      let result: ClassificationJob;
      try {
        result = await workspaceRequest<ClassificationJob>(
          scope,
          `/classify/${id}`,
          { signal },
        );
      } catch (error) {
        if (signal.aborted) return;
        const delay = retryDelays[failures++];
        if (delay !== undefined) timer = setTimeout(() => poll(id), delay);
        else reportError(error);
        return;
      }
      if (signal.aborted) return;
      failures = 0;
      if (result.status === "queued" || result.status === "running") {
        timer = setTimeout(() => poll(id), pollInterval);
        return;
      }
      if (result.status !== "completed") {
        reportError(new Error(result.error || "智能分类失败，请稍后重试"));
        return;
      }
      try {
        await refresh(signal);
        if (signal.aborted) return;
        notify(completionMessage(result));
        setJob(null);
      } catch (error) {
        reportError(error);
      }
    }

    if (id) {
      void poll(id);
    } else {
      workspaceRequest<ClassificationJob>(scope, "/classify", {
        method: "POST",
        signal,
      })
        .then((ticket) => {
          if (!signal.aborted) setJob({ id: ticket.id });
        })
        .catch(reportError);
    }

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [scope, enabled, job, refresh, fail, notify]);

  return { classify, recovering, isClassifying: job !== null };
}
