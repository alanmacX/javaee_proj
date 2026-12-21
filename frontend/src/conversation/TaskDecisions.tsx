import { useRef, useState } from "react";
import type { FileConfirmation, MemorySuggestion, SessionConfirmation } from "../api";
import { ConfirmDialog } from "../ConfirmDialog";

function useDecision(decide: (approved: boolean) => Promise<void>) {
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function answer(approved: boolean) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await decide(approved);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "未能提交，请重试");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  return { busy, error, answer };
}

export function FileWriteDialog({
  confirmation,
  decide,
}: {
  confirmation: FileConfirmation;
  decide: (id: number, approved: boolean) => Promise<void>;
}) {
  const { busy, error, answer } = useDecision((approved) =>
    decide(confirmation.id, approved),
  );
  return (
    <ConfirmDialog
      title="允许修改这些文件？"
      description={
        <>
          <p>仅生成新版本，不会改动原件。</p>
          <ul>
            {confirmation.files.map(({ id, name }) => <li key={id}>{name}</li>)}
          </ul>
        </>
      }
      confirmLabel="允许修改"
      cancelLabel="不允许"
      busy={busy}
      error={error}
      onCancel={() => void answer(false)}
      onConfirm={() => void answer(true)}
    />
  );
}

export function SessionLinkDialog({
  confirmation,
  decide,
}: {
  confirmation: SessionConfirmation;
  decide: (id: number, approved: boolean) => Promise<void>;
}) {
  const { busy, error, answer } = useDecision((approved) =>
    decide(confirmation.id, approved),
  );
  return (
    <ConfirmDialog
      title="读取历史对话？"
      description={
        <>
          <p>需要参考以下历史对话的内容和文件：</p>
          <ul>
            {confirmation.sessions.map(({ id, title, artifact_names }) => (
              <li key={id}>
                <strong>{title}</strong>
                {artifact_names.length > 0 ? `（${artifact_names.join("、")}）` : ""}
              </li>
            ))}
          </ul>
        </>
      }
      confirmLabel="允许"
      cancelLabel="不允许"
      busy={busy}
      error={error}
      onCancel={() => void answer(false)}
      onConfirm={() => void answer(true)}
    />
  );
}

export function MemoryDecisionCard({
  item,
  decide,
}: {
  item: MemorySuggestion;
  decide: (approved: boolean) => Promise<void>;
}) {
  const { busy, error, answer } = useDecision(decide);
  return (
    <section className="memory-decision" aria-label="常用信息建议" aria-busy={busy}>
      <div>
        <strong>保存为常用信息？</strong>
        <p>
          {item.category ? <span className="memory-tag">{item.category}</span> : null}
          {item.label}：{item.value}
        </p>
        {error && <p className="inline-error" role="alert">{error}</p>}
      </div>
      <div className="memory-decision-actions">
        <button className="secondary" disabled={busy} onClick={() => void answer(false)}>
          不保存
        </button>
        <button className="primary" disabled={busy} onClick={() => void answer(true)}>
          保存
        </button>
      </div>
    </section>
  );
}
