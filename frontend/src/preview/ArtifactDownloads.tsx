import { Download, X } from "lucide-react";
import {
  createContext,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { ArtifactDownloadCheck, ArtifactPlaceholder } from "../api";
import { addressLabel } from "../library/documentLabels";
import { Sheet } from "../Sheet";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";
import type { ArtifactDrafts } from "./useArtifactEditing";

type DownloadTarget = { id: string; name: string };
type Pending = {
  target: DownloadTarget;
  check?: ArtifactDownloadCheck;
  error?: string;
};
type DownloadFlow = {
  scope: WorkspaceScope;
  drafts: ArtifactDrafts;
  busy: boolean;
  request: (target: DownloadTarget, reviewOnly?: boolean) => Promise<void>;
};
const Downloads = createContext<DownloadFlow | null>(null);

export function ArtifactDownloadProvider({
  scope,
  drafts,
  onFill,
  children,
}: {
  scope: WorkspaceScope;
  drafts: ArtifactDrafts;
  onFill: (
    check: ArtifactDownloadCheck,
    placeholder: ArtifactPlaceholder,
  ) => void;
  children: ReactNode;
}) {
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  const headingId = useId();
  useEffect(() => () => active.current?.abort(), []);

  async function download(check: ArtifactDownloadCheck, signal: AbortSignal) {
    const response = await fetch(
      `${scope.base}/artifacts/${encodeURIComponent(check.id)}/download`,
      {
        signal: AbortSignal.any([scope.signal, signal]),
      },
    );
    if (!response.ok) throw new Error(`无法下载生成文件 (${response.status})`);
    const blob = await response.blob();
    if (signal.aborted || scope.signal.aborted) return;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = check.name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    setPending(null);
  }

  async function request(target: DownloadTarget, reviewOnly = false) {
    if (active.current || scope.signal.aborted) return;
    if (!drafts.commitEditors(target.id)) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    let selected = target;
    const release = [drafts.hold(target.id)];
    try {
      const saved = await drafts.save(target.id);
      if (saved) {
        selected = saved;
        release.push(drafts.hold(saved.id));
      }
      if (controller.signal.aborted || scope.signal.aborted) return;
      const check = await workspaceRequest<ArtifactDownloadCheck>(
        scope,
        `/artifacts/${encodeURIComponent(selected.id)}/download-check`,
        { signal: controller.signal },
      );
      if (check.id !== selected.id)
        throw new Error("生成文件版本已变化，请刷新后重试");
      if (controller.signal.aborted || scope.signal.aborted) return;
      if (check.placeholders.length) setPending({ target: selected, check });
      else if (!reviewOnly) await download(check, controller.signal);
      else setPending({ target: selected, check });
    } catch (reason) {
      if (!controller.signal.aborted && !scope.signal.aborted)
        setPending({
          target: selected,
          error: reason instanceof Error ? reason.message : "无法准备下载",
        });
    } finally {
      release.forEach((unlock) => unlock());
      if (active.current === controller) active.current = null;
      if (!scope.signal.aborted) setBusy(false);
    }
  }

  async function leaveBlank() {
    if (!pending?.check || active.current || scope.signal.aborted) return;
    const check = pending.check;
    // If another visible surface changed this artifact meanwhile, inspect the saved copy again.
    if (drafts.hasDraft(check.id)) {
      await request(pending.target);
      return;
    }
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    try {
      await download(check, controller.signal);
    } catch (reason) {
      if (!controller.signal.aborted && !scope.signal.aborted)
        setPending(
          (current) =>
            current && {
              ...current,
              error: reason instanceof Error ? reason.message : "下载失败",
            },
        );
    } finally {
      active.current = null;
      if (!scope.signal.aborted) setBusy(false);
    }
  }

  function fill(placeholder: ArtifactPlaceholder) {
    if (busy || !pending?.check) return;
    const check = pending.check;
    setPending(null);
    onFill(check, placeholder);
  }
  const count =
    pending?.check?.placeholder_count ??
    pending?.check?.placeholders.length ??
    0;
  return (
    <Downloads.Provider value={{ scope, drafts, busy, request }}>
      {children}
      {pending && (
        <Sheet onDismiss={() => !busy && setPending(null)} busy={busy}>
          <section
            className="dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby={headingId}
          >
            <div className="dialog-heading">
              <h2 id={headingId}>
                {pending.check
                  ? count
                    ? "下载前还有待填内容"
                    : "下载检查完成"
                  : "暂时无法下载"}
              </h2>
              <button
                type="button"
                className="icon-button"
                aria-label="关闭下载检查"
                disabled={busy}
                onClick={() => setPending(null)}
              >
                <X size="var(--icon-md)" />
              </button>
            </div>
            <div className="sheet-body">
              <p className="sheet-context">
                {pending.check?.name ?? pending.target.name}
              </p>
              {count > 0 && (
                <>
                  <p className="sheet-context">
                    文件中还保留 {count}{" "}
                    处占位符。可继续补填，或确认这些位置留空后下载。
                  </p>
                  {pending.check?.truncated && (
                    <p className="form-note">
                      以下显示前 {pending.check.placeholders.length}{" "}
                      处；下载确认适用于全部 {count} 处。
                    </p>
                  )}
                  <div className="artifact-missing">
                    {pending.check!.placeholders.map((item, index) => (
                      <button
                        key={`${item.address}-${item.slot_index ?? index}`}
                        type="button"
                        className="artifact-missing-row"
                        disabled={busy}
                        onClick={() => fill(item)}
                      >
                        <span className="artifact-missing-label">
                          {addressLabel(item.address)} · {item.placeholder}
                          {item.slot_index !== undefined &&
                            ` · 第 ${item.slot_index + 1} 空`}
                        </span>
                        <span className="artifact-missing-action">去补填</span>
                      </button>
                    ))}
                  </div>
                </>
              )}
              {pending.error && (
                <p className="inline-error" role="alert">
                  {pending.error}
                </p>
              )}
            </div>
            <div className="dialog-actions">
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => setPending(null)}
              >
                取消
              </button>
              {pending.check ? (
                <>
                  <button
                    type="button"
                    className={count ? "secondary" : "primary"}
                    disabled={busy}
                    onClick={leaveBlank}
                  >
                    {busy ? "正在下载…" : count ? "保留占位符下载" : "下载"}
                  </button>
                  {count > 0 && (
                    <button
                      type="button"
                      className="primary"
                      disabled={busy}
                      onClick={() => fill(pending.check!.placeholders[0])}
                    >
                      继续补填
                    </button>
                  )}
                </>
              ) : (
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() => request(pending.target)}
                >
                  重试
                </button>
              )}
            </div>
          </section>
        </Sheet>
      )}
    </Downloads.Provider>
  );
}

export function useArtifactDownloads() {
  const flow = useContext(Downloads);
  if (!flow) throw new Error("Artifact downloads require a workspace provider");
  return flow;
}

export function ArtifactDownloadButton({
  id,
  name,
  iconOnly = false,
  className = "primary",
  label = "下载",
}: {
  id: string;
  name: string;
  iconOnly?: boolean;
  className?: string;
  label?: string;
}) {
  const flow = useArtifactDownloads();
  const action = flow.drafts.hasDraft(id) ? "保存并下载" : label;
  return (
    <button
      type="button"
      className={className}
      disabled={flow.busy || flow.drafts.savingIds.has(id)}
      aria-label={`${action} ${name}`}
      title={action}
      onClick={() => flow.request({ id, name })}
    >
      <Download size="var(--icon-md)" />
      {!iconOnly && action}
    </button>
  );
}

export function ArtifactAwareLink({
  href,
  children,
}: {
  href?: string;
  children: ReactNode;
}) {
  const flow = useArtifactDownloads();
  let id: string | undefined;
  if (href) {
    try {
      const url = new URL(href, window.location.href);
      const prefix = `${flow.scope.base}/artifacts/`;
      if (
        url.origin === window.location.origin &&
        url.pathname.startsWith(prefix) &&
        url.pathname.endsWith("/download")
      ) {
        id = decodeURIComponent(
          url.pathname.slice(prefix.length, -"/download".length),
        );
        if (id.includes("/")) id = undefined;
      }
    } catch {
      /* External or malformed links use the standard renderer. */
    }
  }
  return id ? (
    <button
      type="button"
      className="text-button"
      disabled={flow.busy}
      onClick={() => flow.request({ id: id!, name: "生成文件" })}
    >
      {children}
    </button>
  ) : (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}
