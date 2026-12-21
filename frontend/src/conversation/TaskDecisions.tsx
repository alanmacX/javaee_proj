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

export function MemoryDecisionGroup({
  items,
  decide,
}: {
  items: MemorySuggestion[];
  decide: (id: number, approved: boolean) => Promise<void>;
}) {
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function answerOne(id: number, approved: boolean) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await decide(id, approved);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "未能提交，请重试");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function answerAll(approved: boolean) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      for (const item of items) {
        await decide(item.id, approved);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "未能提交，请重试");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="memory-decision-group" aria-label="常用信息建议" aria-busy={busy}>
      <div className="memory-decision-group-head">
        <div className="memory-decision-group-title">
          <strong>保存到常用信息</strong>
          {items.length > 1 && <span className="memory-group-count">{items.length}</span>}
        </div>
        {items.length > 1 && (
          <div className="memory-decision-actions">
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => void answerAll(false)}
            >
              全部忽略
            </button>
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() => void answerAll(true)}
            >
              全部保存
            </button>
          </div>
        )}
      </div>
      <div className="memory-decision-list">
        {items.map((item) => (
          <div className="memory-decision-row" key={item.id}>
            <div className="memory-decision-item">
              {item.category ? <span className="memory-tag">{item.category}</span> : null}
              <strong>{item.label}</strong>
              <span>{item.value}</span>
            </div>
            <div className="memory-decision-actions">
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => void answerOne(item.id, false)}
              >
                不保存
              </button>
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() => void answerOne(item.id, true)}
              >
                保存
              </button>
            </div>
          </div>
        ))}
      </div>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
