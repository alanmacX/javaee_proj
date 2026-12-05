import { X } from "lucide-react";
import { useId, type FormEvent } from "react";

import { Sheet } from "../Sheet";
import type { Supplement } from "./useSupplement";

export function SupplementDialog({
  supplement,
  supplementText,
  supplementSaving,
  supplementError,
  setSupplementText,
  cancelSupplement,
  saveSupplement,
}: {
  supplement: Supplement;
  supplementText: string;
  supplementSaving: boolean;
  supplementError: string;
  setSupplementText: (text: string) => void;
  cancelSupplement: () => void;
  saveSupplement: (event: FormEvent) => void;
}) {
  const titleId = useId();
  const missing = supplement.report.missing ?? [];
  const hasMissing = missing.length > 0;
  return (
    <Sheet onDismiss={cancelSupplement} busy={supplementSaving}>
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={saveSupplement}
      >
        <div className="dialog-heading">
          <h2 id={titleId}>{hasMissing ? "补全信息" : "口径与风险提示"}</h2>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭"
            disabled={supplementSaving}
            onClick={cancelSupplement}
          >
            <X size="var(--icon-md)" />
          </button>
        </div>
        <div className="sheet-body">
          <p className="sheet-context">{supplement.name}</p>
          {hasMissing && (
            <>
              <section className="missing-fields" aria-label="待补项">
                <h3>待补项</h3>
                {missing.map((item) => (
                  <p key={item}>{item}</p>
                ))}
              </section>
              <label>
                补充内容
                <textarea
                  data-autofocus
                  rows={5}
                  required
                  disabled={supplementSaving}
                  maxLength={12000}
                  value={supplementText}
                  onChange={(e) => setSupplementText(e.target.value)}
                />
              </label>
              <p className="form-intro">
                保存前确认来源对话；无来源对话时创建续填对话，以所选版本继续填写
              </p>
            </>
          )}
          {!!supplement.report.notices?.length && (
            <section className="missing-fields" aria-label="口径与风险提示">
              {hasMissing && <h3>口径与风险提示</h3>}
              {supplement.report.notices.map((notice) => (
                <p key={notice}>{notice}</p>
              ))}
            </section>
          )}
          {supplementError && (
            <p className="inline-error" role="alert">
              {supplementError}
            </p>
          )}
        </div>
        <div className="dialog-actions">
          <button
            type="button"
            className="secondary"
            disabled={supplementSaving}
            onClick={cancelSupplement}
          >
            {hasMissing ? "取消" : "关闭"}
          </button>
          {hasMissing && (
            <button
              type="submit"
              className="primary"
              disabled={supplementSaving || !supplementText.trim()}
            >
              {supplementSaving ? "保存中…" : "保存并返回对话"}
            </button>
          )}
        </div>
      </form>
    </Sheet>
  );
}
