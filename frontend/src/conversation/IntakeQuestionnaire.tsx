import { CheckCircle2, ClipboardList, LoaderCircle } from "lucide-react";
import { useState, type FormEvent } from "react";

import { json, type Task } from "../api";
import { workspaceRequest, type WorkspaceScope } from "../workspace/useWorkspaceDirectory";

function cleanFieldLabel(raw: string): string {
  return raw
    .replace(/[（(][^（）()]{1,64}[)）]\s*$/, "")
    .replace(/^缺失[:：]\s*/, "")
    .trim();
}

export function IntakeQuestionnaire({
  scope,
  task,
  memoriesEmpty,
  busy,
  onSavedMemories,
  onSubmit,
}: {
  scope: WorkspaceScope;
  task: Task;
  memoriesEmpty: boolean;
  busy: boolean;
  onSavedMemories: () => void;
  onSubmit: (
    instruction: string,
    baseArtifactId?: string | null,
    templateId?: string | null,
  ) => Promise<void>;
}) {
  const [dismissed, setDismissed] = useState(false);
  const [saveToMemory, setSaveToMemory] = useState(memoriesEmpty);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  if (dismissed || task.status !== "completed") return null;

  const missingEntries: { raw: string; label: string }[] = [];
  const seen = new Set<string>();
  let targetArtifact = task.artifacts?.at(-1);

  for (const artifact of task.artifacts ?? []) {
    const missing = artifact.report?.missing ?? [];
    if (missing.length) targetArtifact = artifact;
    for (const item of missing) {
      const normalized = item.trim();
      if (!normalized || seen.has(normalized)) continue;
      seen.add(normalized);
      missingEntries.push({
        raw: normalized,
        label: cleanFieldLabel(normalized) || normalized,
      });
    }
  }

  if (!missingEntries.length) return null;

  const filledEntries = missingEntries.filter(
    (entry) => (answers[entry.raw] ?? "").trim().length > 0,
  );

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (submitting || busy || scope.signal.aborted) return;
    if (!filledEntries.length) {
      setError("请至少填写一项后再提交，或点击跳过。");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      if (saveToMemory) {
        for (const entry of filledEntries) {
          const val = answers[entry.raw].trim();
          const label = entry.label.slice(0, 80);
          if (!label || !val) continue;
          await workspaceRequest(
            scope,
            "/memories",
            json("PUT", { label, value: val, category: "" }),
          );
        }
        onSavedMemories();
      }
      const lines = filledEntries.map(
        (entry) => `- ${entry.raw}：${answers[entry.raw].trim()}`,
      );
      const targetName = targetArtifact?.name ? `「${targetArtifact.name}」` : "当前文档";
      const instruction = `请将以下补充信息写入${targetName}，补齐对应待补项：\n${lines.join("\n")}`;
      await onSubmit(
        instruction,
        targetArtifact?.id ?? null,
        targetArtifact?.report?.template_id ?? null,
      );
      setDismissed(true);
    } catch (reason) {
      if (!scope.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "提交失败，请重试");
      }
    } finally {
      if (!scope.signal.aborted) setSubmitting(false);
    }
  }

  return (
    <form className="intake-card" onSubmit={(e) => void handleSubmit(e)} aria-label="补充缺失信息问卷">
      <div className="intake-header">
        <div className="intake-title">
          <ClipboardList className="icon-md" />
          <div>
            <strong>
              {memoriesEmpty
                ? "检测到常用信息为空，一次填写可沉淀复用"
                : `还有 ${missingEntries.length} 项待补信息，可直接填写`}
            </strong>
            <p>
              {memoriesEmpty
                ? "填完所需项后可直接写入生成文件，勾选保存即可自动存进「常用信息」。"
                : "直接补充缺失字段并自动续填当前产物；如暂不处理可先跳过。"}
            </p>
          </div>
        </div>
      </div>
      <div className="intake-fields">
        {missingEntries.slice(0, 10).map((entry) => (
          <label className="intake-field" key={entry.raw}>
            <span title={entry.raw}>{entry.label}</span>
            <input
              type="text"
              disabled={submitting || busy}
              placeholder={`填写 ${entry.label}…`}
              value={answers[entry.raw] ?? ""}
              onChange={(event) => {
                setError("");
                setAnswers((prev) => ({ ...prev, [entry.raw]: event.target.value }));
              }}
            />
          </label>
        ))}
      </div>
      <div className="intake-footer">
        <label className="intake-save-toggle">
          <input
            type="checkbox"
            checked={saveToMemory}
            disabled={submitting || busy}
            onChange={(event) => setSaveToMemory(event.target.checked)}
          />
          <span>同步保存到「常用信息」供后续填表复用</span>
        </label>
        <div className="intake-actions">
          <button
            type="button"
            className="secondary"
            disabled={submitting}
            onClick={() => setDismissed(true)}
          >
            跳过
          </button>
          <button
            type="submit"
            className="primary"
            disabled={submitting || busy || !filledEntries.length}
          >
            {submitting ? (
              <LoaderCircle className="spin icon-sm" />
            ) : (
              <CheckCircle2 className="icon-sm" />
            )}
            提交并继续填写
          </button>
        </div>
      </div>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

const SESSION_PROFILE_FIELDS: { label: string; category: string; placeholder: string }[] = [
  { label: "姓名", category: "个人身份", placeholder: "如：张三" },
  { label: "学号 / 工号", category: "个人身份", placeholder: "如：202306010118" },
  { label: "学院 / 单位", category: "个人身份", placeholder: "如：计算机科学与技术学院" },
  { label: "专业 / 班级", category: "个人身份", placeholder: "如：软件工程 2301 班" },
  { label: "联系电话", category: "联系方式", placeholder: "如：13857102345" },
  { label: "电子邮箱", category: "联系方式", placeholder: "如：name@example.edu.cn" },
];

export function SessionIntakeCard({
  scope,
  memoriesEmpty,
  onSavedMemories,
}: {
  scope: WorkspaceScope;
  memoriesEmpty: boolean;
  onSavedMemories: () => void;
}) {
  const [dismissed, setDismissed] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  if (!memoriesEmpty || dismissed) return null;

  const filled = SESSION_PROFILE_FIELDS.filter(
    (field) => (values[field.label] ?? "").trim().length > 0,
  );

  async function handleSave(event: FormEvent) {
    event.preventDefault();
    if (saving || scope.signal.aborted) return;
    if (!filled.length) {
      setError("请至少填写一项后再保存，或先跳过。");
      return;
    }
    setSaving(true);
    setError("");
    try {
      for (const field of filled) {
        const value = values[field.label].trim();
        await workspaceRequest(
          scope,
          "/memories",
          json("PUT", { label: field.label, value, category: field.category }),
        );
      }
      if (scope.signal.aborted) return;
      onSavedMemories();
      setDismissed(true);
    } catch (reason) {
      if (!scope.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "保存失败，请重试");
      }
    } finally {
      if (!scope.signal.aborted) setSaving(false);
    }
  }

  return (
    <form
      className="intake-card"
      onSubmit={(event) => void handleSave(event)}
      aria-label="首次填写常用信息"
    >
      <div className="intake-header">
        <div className="intake-title">
          <ClipboardList className="icon-md" />
          <div>
            <strong>常用信息还是空的，先填一下常用资料？</strong>
            <p>填完后后续填表和写文书可直接引用，不用每轮重复翻找；也可先跳过直接开始。</p>
          </div>
        </div>
      </div>
      <div className="intake-fields-grid">
        {SESSION_PROFILE_FIELDS.map((field) => (
          <label className="intake-field" key={field.label}>
            <span>{field.label}</span>
            <input
              type="text"
              disabled={saving}
              placeholder={field.placeholder}
              value={values[field.label] ?? ""}
              onChange={(event) => {
                setError("");
                setValues((prev) => ({ ...prev, [field.label]: event.target.value }));
              }}
            />
          </label>
        ))}
      </div>
      <div className="intake-footer">
        <div className="intake-actions">
          <button
            type="button"
            className="secondary"
            disabled={saving}
            onClick={() => setDismissed(true)}
          >
            跳过
          </button>
          <button
            type="submit"
            className="primary"
            disabled={saving || !filled.length}
          >
            {saving ? (
              <LoaderCircle className="spin icon-sm" />
            ) : (
              <CheckCircle2 className="icon-sm" />
            )}
            保存到常用信息
          </button>
        </div>
      </div>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
