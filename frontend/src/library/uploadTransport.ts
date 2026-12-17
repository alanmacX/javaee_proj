import type { Doc } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

type ImportReceipt =
  | { id: string; status: "processing" }
  | { id: string; status: "done"; document: Doc }
  | { id: string; status: "failed"; error: string };

export type BatchImportResult =
  | { ok: true; document: Doc }
  | { ok: false; error: string };

const DIRECT_UPLOAD_LIMIT = 5 * 1024 * 1024;

export async function importDocumentsBatch(
  scope: WorkspaceScope,
  items: { file: File; operationId: string }[],
  role: Doc["role"],
  report: (percent: number) => void,
): Promise<BatchImportResult[]> {
  const form = new FormData();
  form.append("role", role);
  for (let idx = 0; idx < items.length; idx += 1) {
    const { file, operationId } = items[idx];
    const bytes = await file.arrayBuffer();
    form.append(
      "files",
      new Blob([bytes], { type: file.type || "application/octet-stream" }),
      file.name,
    );
    form.append("operation_ids", operationId);
    report(Math.round(((idx + 1) / items.length) * 35));
  }
  const resp = await workspaceRequest<{ results: BatchImportResult[] }>(
    scope,
    "/documents/batch",
    { method: "POST", body: form },
  );
  report(100);
  return resp.results;
}

async function uploadDirect(
  scope: WorkspaceScope,
  file: File,
  role: Doc["role"],
  operationId: string,
  report: (percent: number) => void,
): Promise<Doc> {
  const bytes = await file.arrayBuffer();
  report(35);
  const form = new FormData();
  form.append(
    "file",
    new Blob([bytes], { type: file.type || "application/octet-stream" }),
    file.name,
  );
  form.append("role", role);
  form.append("operation_id", operationId);
  const doc = await workspaceRequest<Doc>(scope, "/documents", {
    method: "POST",
    body: form,
  });
  report(100);
  return doc;
}

function sendBuffer(
  url: string,
  buffer: ArrayBuffer,
  signal: AbortSignal,
  report: (percent: number) => void,
): Promise<ImportReceipt> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(new DOMException("已取消", "AbortError"));
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    xhr.open("POST", url);
    xhr.timeout = 120_000;
    xhr.responseType = "json";
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = ({ loaded, total, lengthComputable }) => {
      if (lengthComputable && total > 0) report(Math.min(95, Math.floor(loaded * 95 / total)));
    };
    xhr.upload.onload = () => report(95);
    xhr.onload = () => {
      if (xhr.status === 202 && xhr.response?.id) return resolve(xhr.response);
      const fallback =
        xhr.status === 413 ? "服务器拒绝了这个文件大小" :
        xhr.status === 504 || xhr.status === 524 ? "上传连接超时，请重试" :
        `上传失败（HTTP ${xhr.status}）`;
      reject(new Error(typeof xhr.response?.detail === "string" ? xhr.response.detail : fallback));
    };
    xhr.ontimeout = () => reject(new Error("上传等待服务器响应超时，请重试"));
    xhr.onerror = () => reject(new Error("上传连接中断，请重试"));
    xhr.onabort = () => reject(new DOMException("已取消", "AbortError"));
    xhr.onloadend = () => signal.removeEventListener("abort", abort);
    signal.addEventListener("abort", abort, { once: true });
    try {
      xhr.send(buffer);
    } catch (error) {
      signal.removeEventListener("abort", abort);
      reject(error);
    }
  });
}

function waitForCheck(signal: AbortSignal, delay: number) {
  return new Promise<void>((resolve, reject) => {
    if (signal.aborted) return reject(new DOMException("已取消", "AbortError"));
    const abort = () => {
      window.clearTimeout(timer);
      reject(new DOMException("已取消", "AbortError"));
    };
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, delay);
    signal.addEventListener("abort", abort, { once: true });
  });
}

export async function importDocument(
  scope: WorkspaceScope, file: File, role: Doc["role"],
  operationId: string, report: (percent: number) => void,
) {
  if (file.size <= DIRECT_UPLOAD_LIMIT) {
    return uploadDirect(scope, file, role, operationId, report);
  }
  const buffer = await file.arrayBuffer();
  const query = new URLSearchParams({ name: file.name, role, operation_id: operationId });
  const path = "/documents/imports";
  let job = await sendBuffer(`${scope.base}${path}?${query}`, buffer, scope.signal, report);
  report(100);
  const started = Date.now();
  let delay = 120;
  while (job.status === "processing") {
    if (Date.now() - started > 10 * 60 * 1000)
      throw new Error("处理时间过长，请先在资料库确认文件是否已添加，再重试");
    await waitForCheck(scope.signal, delay);
    job = await workspaceRequest<ImportReceipt>(scope, `${path}/${job.id}`);
    delay = Math.min(800, Math.round(delay * 1.35));
  }
  if (job.status === "failed") throw new Error(job.error);
  return job.document;
}
