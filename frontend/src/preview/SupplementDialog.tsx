import { X } from "lucide-react";
import type { FormEvent } from "react";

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
  return (
    <Sheet onDismiss={cancelSupplement} busy={supplementSaving}>
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label="补全信息"
        onSubmit={saveSupplement}
      >
        <div className="dialog-heading">
          <h2>补全信息</h2>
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
          {!!supplement.report.missing?.length && (
            <>
              <label>
                待补数据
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
                保存为参考资料，返回对话后可发送续填指令
              </p>
            </>
          )}
          {!!supplement.report.notices?.length && (
            <section className="missing-fields" aria-label="口径与风险提示">
              <h3>口径与风险提示</h3>
              {supplement.report.notices.map((notice) => (
                <p key={notice}>{notice}</p>
              ))}
            </section>
          )}
          {supplementError && (
            <p className="task-error" role="alert">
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
            {supplement.report.missing?.length ? "取消" : "关闭"}
          </button>
          {!!supplement.report.missing?.length && (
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
