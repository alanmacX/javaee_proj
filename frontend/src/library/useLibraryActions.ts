import { importDocument, importDocumentsBatch } from "./uploadTransport";
import { useRef, useState } from "react";
import type { Doc, SeedResult } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

type Options = {
  scope: WorkspaceScope;
  refresh: () => Promise<void>;
  fail: (error: unknown) => void;
  setError: (error: string) => void;
  setNotice: (notice: string) => void;
  onTemplateUpload: (doc: Doc) => void;
  onDefaultTemplate: (id: string) => void;
  onDeleteDocument: (id: string) => void;
};

export type LibraryRemoval = {
  kind: "document" | "extraction";
  id: string;
  name: string;
};

export type UploadItem = {
  file: File;
  operationId: string;
  status: "queued" | "uploading" | "processing" | "done" | "failed";
  percent?: number;
  error?: string;
};

type UploadBatch = { role: Doc["role"]; items: UploadItem[] };

const MAX_UPLOAD_BYTES = 80 * 1024 * 1024;

function validateUploadFile(file: File, role: Doc["role"]): string | null {
  const allowed =
    role === "template"
      ? /\.(docx|xlsx)$/i
      : /\.(docx|xlsx|md|txt|pdf|png|jpe?g)$/i;
  if (!allowed.test(file.name)) {
    return role === "template"
      ? "待填表格仅支持 .docx、.xlsx"
      : "不支持的文件格式（仅支持 .docx、.xlsx、.md、.txt、.pdf、.png、.jpg、.jpeg）";
  }
  if (file.size === 0) return "文件为空，无法上传";
  if (file.size > MAX_UPLOAD_BYTES) return "文件超过 80 MB 上限";
  return null;
}

async function sameFile(first: File, second: File) {
  if (first === second) return true;
  if (
    first.name !== second.name ||
    first.size !== second.size ||
    first.lastModified !== second.lastModified
  )
    return false;
  try {
    const chunk = 1024 * 1024;
    for (let offset = 0; offset < first.size; offset += chunk) {
      const [left, right] = await Promise.all([
        first.slice(offset, offset + chunk).arrayBuffer(),
        second.slice(offset, offset + chunk).arrayBuffer(),
      ]);
      const other = new Uint8Array(right);
      if (!new Uint8Array(left).every((value, index) => value === other[index])) return false;
    }
    return true;
  } catch {
    return false;
  }
}

export function useLibraryActions({
  scope,
  refresh,
  fail,
  setError,
  setNotice,
  onTemplateUpload,
  onDefaultTemplate,
  onDeleteDocument,
}: Options) {
  const [uploading, setUploading] = useState(false);
  const [batch, setBatch] = useState<UploadBatch | null>(null);
  const uploadBusy = useRef(false);
  const refreshInFlight = useRef(false);
  const refreshQueued = useRef(false);
  const [seeding, setSeeding] = useState(false);
  const [removalTarget, setRemovalTarget] = useState<LibraryRemoval | null>(
    null,
  );
  const [removing, setRemoving] = useState(false);
  const [removalError, setRemovalError] = useState("");
  const sourceInput = useRef<HTMLInputElement>(null);
  const templateInput = useRef<HTMLInputElement>(null);
  const pickSource = () => sourceInput.current?.click();
  const pickTemplate = () => templateInput.current?.click();

  async function flushRefresh() {
    if (scope.signal.aborted) return;
    if (refreshInFlight.current) {
      refreshQueued.current = true;
      return;
    }
    refreshInFlight.current = true;
    try {
      do {
        refreshQueued.current = false;
        await refresh().catch(fail);
      } while (refreshQueued.current && !scope.signal.aborted);
    } finally {
      refreshInFlight.current = false;
    }
  }

  async function runBatch(
    { role, items }: UploadBatch,
    imported: UploadItem[] = [],
  ) {
    if (scope.signal.aborted || uploadBusy.current) return;
    uploadBusy.current = true;
    setUploading(true);
    setError("");
    const progress = items.map((item): UploadItem =>
      item.status === "done"
        ? item
        : { ...item, status: "queued", error: undefined },
    );
    const publish = () => setBatch({ role, items: [...progress] });
    try {
      for (const [index, item] of progress.entries()) {
        if (item.status === "done") continue;
        for (const [match, previous] of imported.entries()) {
          if (await sameFile(previous.file, item.file)) {
            [progress[index]] = imported.splice(match, 1);
            break;
          }
        }
      }
      if (scope.signal.aborted) return;
      const validPendingIndices: number[] = [];
      for (let index = 0; index < progress.length; index += 1) {
        const item = progress[index];
        if (item.status === "done") continue;
        const validationError = validateUploadFile(item.file, role);
        if (validationError) {
          progress[index] = {
            file: item.file,
            operationId: item.operationId,
            status: "failed",
            error: validationError,
          };
        } else {
          validPendingIndices.push(index);
        }
      }
      if (validPendingIndices.length !== progress.filter((p) => p.status !== "done").length) {
        publish();
      }

      const BATCH_MAX_TOTAL_BYTES = 20 * 1024 * 1024;
      const totalPendingBytes = validPendingIndices.reduce(
        (sum, idx) => sum + progress[idx].file.size,
        0,
      );

      if (
        validPendingIndices.length >= 2 &&
        totalPendingBytes <= BATCH_MAX_TOTAL_BYTES &&
        typeof importDocumentsBatch === "function"
      ) {
        for (const idx of validPendingIndices) {
          progress[idx] = { ...progress[idx], status: "uploading", percent: 5 };
        }
        publish();
        try {
          const results = await importDocumentsBatch(
            scope,
            validPendingIndices.map((idx) => ({
              file: progress[idx].file,
              operationId: progress[idx].operationId,
            })),
            role,
            (percent) => {
              if (scope.signal.aborted) return;
              for (const idx of validPendingIndices) {
                progress[idx] = {
                  ...progress[idx],
                  percent,
                  status: percent >= 100 ? "processing" : "uploading",
                };
              }
              publish();
            },
          );
          if (scope.signal.aborted) return;
          validPendingIndices.forEach((idx, pos) => {
            const res = results[pos];
            if (res?.ok) {
              progress[idx] = {
                file: progress[idx].file,
                operationId: progress[idx].operationId,
                status: "done",
              };
              if (role === "template") onTemplateUpload(res.document);
            } else {
              progress[idx] = {
                file: progress[idx].file,
                operationId: progress[idx].operationId,
                status: "failed",
                error: res && !res.ok ? res.error : "上传失败",
              };
            }
          });
        } catch (error) {
          if (scope.signal.aborted) return;
          const msg = error instanceof Error ? error.message : "批量上传失败";
          for (const idx of validPendingIndices) {
            progress[idx] = {
              file: progress[idx].file,
              operationId: progress[idx].operationId,
              status: "failed",
              error: msg,
            };
          }
        }
        publish();
      } else {
        const CONCURRENCY = 1;
        const queueOrder = validPendingIndices
          .map((idx) => ({ idx, size: progress[idx].file.size }))
          .sort((a, b) => a.size - b.size)
          .map((entry) => entry.idx);
        let cursor = 0;
        async function uploadNext() {
          while (!scope.signal.aborted) {
            const pos = cursor;
            cursor += 1;
            if (pos >= queueOrder.length) return;
            const index = queueOrder[pos];
            const item = progress[index];
            const operationId = item.operationId;
            progress[index] = { file: item.file, operationId, status: "uploading" };
            publish();
            try {
              const doc = await importDocument(scope, item.file, role, operationId, (percent) => {
                if (scope.signal.aborted || percent === progress[index].percent) return;
                progress[index] = {
                  ...progress[index], percent, status: percent === 100 ? "processing" : "uploading",
                };
                publish();
              });
              if (scope.signal.aborted) return;
              progress[index] = { file: item.file, operationId, status: "done" };
              if (role === "template") onTemplateUpload(doc);
            } catch (error) {
              if (scope.signal.aborted) return;
              progress[index] = {
                file: item.file,
                operationId,
                status: "failed",
                error: error instanceof Error ? error.message : "上传失败",
              };
            }
            publish();
          }
        }
        await Promise.all(
          Array.from(
            { length: Math.min(CONCURRENCY, queueOrder.length) },
            () => uploadNext(),
          ),
        );
      }
      if (scope.signal.aborted) return;
      if (progress.every((item) => item.status === "done")) {
        setNotice(
          role === "template"
            ? `已添加 ${progress.length} 份待填表格`
            : `已上传 ${progress.length} 个文件`,
        );
        setBatch(null);
      } else publish();
    } finally {
      if (!scope.signal.aborted) await flushRefresh();
      uploadBusy.current = false;
      if (!scope.signal.aborted) {
        setUploading(false);
        if (sourceInput.current) sourceInput.current.value = "";
        if (templateInput.current) templateInput.current.value = "";
      }
    }
  }

  function upload(files: FileList, role: Doc["role"]) {
    if (!files.length || uploadBusy.current) return;
    const selected = Array.from(files);
    const retrying =
      batch?.role === role &&
      batch.items.some(
        ({ file, status }) =>
          status === "failed" &&
          selected.some((candidate) => candidate.name === file.name),
      );
    const imported = retrying ? [...batch.items] : [];
    const items = selected.map((file): UploadItem => ({
      file,
      operationId: crypto.randomUUID(),
      status: "queued",
    }));
    return runBatch({ role, items }, imported);
  }

  async function seedCampusSamples() {
    if (seeding || scope.signal.aborted) return;
    setSeeding(true);
    setError("");
    try {
      const result = await workspaceRequest<SeedResult>(scope, "/seed", {
        method: "POST",
      });
      await refresh();
      if (scope.signal.aborted) return;
      if (result.default_template_id)
        onDefaultTemplate(result.default_template_id);
      const total = result.added_sources + result.added_templates;
      setNotice(total ? "已导入示例资料" : "示例资料已存在");
    } catch (error) {
      fail(error);
    } finally {
      if (!scope.signal.aborted) setSeeding(false);
    }
  }

  function requestRemoval(target: LibraryRemoval) {
    setRemovalTarget(target);
    setRemovalError("");
  }

  function cancelRemoval() {
    if (!removing) setRemovalTarget(null);
  }

  async function confirmRemoval() {
    if (!removalTarget || removing || scope.signal.aborted) return;
    const { id, kind } = removalTarget;
    setRemoving(true);
    setRemovalError("");
    setError("");
    try {
      const path = kind === "document" ? "/documents" : "/extractions";
      await workspaceRequest(scope, `${path}/${id}`, {
        method: "DELETE",
      });
      if (scope.signal.aborted) return;
      if (kind === "document") onDeleteDocument(id);
      await refresh().catch(fail);
      if (scope.signal.aborted) return;
      setRemovalTarget(null);
      setNotice(kind === "document" ? "已从资料库删除" : "已删除提取记录");
    } catch (error) {
      if (!scope.signal.aborted) {
        setRemovalError(error instanceof Error ? error.message : "删除失败");
      }
    } finally {
      if (!scope.signal.aborted) setRemoving(false);
    }
  }

  return {
    sourceInput,
    templateInput,
    pickSource,
    pickTemplate,
    upload,
    uploading,
    batch,
    retryUpload: () => batch && runBatch(batch),
    dismissUpload: () => setBatch(null),
    seeding,
    seedCampusSamples,
    removal: {
      target: removalTarget,
      busy: removing,
      error: removalError,
      requestRemoval,
      cancelRemoval,
      confirmRemoval,
    },
  };
}
