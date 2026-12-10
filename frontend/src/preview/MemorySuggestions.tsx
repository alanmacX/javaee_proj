import { ArrowUpRight, BookmarkPlus, Check, ChevronDown, ChevronUp } from "lucide-react";
import { useEffect, useState } from "react";
import { json, type Doc, type Memory, type MemoryCandidate } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

type CandidateStatus = "new" | "update" | "saved";

function candidateStatus(
  candidate: MemoryCandidate,
  memoryByLabel: Map<string, Memory>,
): CandidateStatus {
  const existing = memoryByLabel.get(candidate.label);
  if (!existing) return "new";
  return existing.value.trim() === candidate.value.trim() ? "saved" : "update";
}

export function MemorySuggestions({
  scope,
  candidates,
  memories,
  templates,
  currentTemplateId,
  onSaved,
  onUseTemplate,
}: {
  scope: WorkspaceScope;
  candidates: MemoryCandidate[];
  memories: Memory[];
  templates: Doc[];
  currentTemplateId?: string;
  onSaved: (count: number) => void;
  onUseTemplate?: (id: string) => void;
}) {
  const memoryByLabel = new Map(memories.map((item) => [item.label, item]));
  const items = candidates.map((candidate) => ({
    candidate,
    status: candidateStatus(candidate, memoryByLabel),
  }));
  const savable = items.filter(({ status }) => status !== "saved");
  const [expanded, setExpanded] = useState(savable.length > 0);
  const [selected, setSelected] = useState<Set<string>>(
    () => new Set(items.filter((i) => i.status === "new").map((i) => i.candidate.label)),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [nextTemplateId, setNextTemplateId] = useState("");

  useEffect(() => {
    setSelected(
      new Set(
        candidates
          .filter((c) => candidateStatus(c, memoryByLabel) === "new")
          .map((c) => c.label),
      ),
    );
    setError("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candidates, memories]);

  const otherTemplates = templates.filter(
    (doc) => doc.id !== currentTemplateId,
  );
  const activeTemplateId =
    otherTemplates.find((doc) => doc.id === nextTemplateId)?.id ??
    otherTemplates[0]?.id ??
    "";

  function toggleLabel(label: string) {
    if (saving) return;
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(label)) next.delete(label);
      else next.add(label);
      return next;
    });
  }

  function toggleAllSavable() {
    if (saving) return;
    const allSelected = savable.every(({ candidate }) =>
      selected.has(candidate.label),
    );
    setSelected(
      allSelected
        ? new Set()
        : new Set(savable.map(({ candidate }) => candidate.label)),
    );
  }

  async function saveSelected() {
    const chosen = savable.filter(({ candidate }) =>
      selected.has(candidate.label),
    );
    if (!chosen.length || saving || scope.signal.aborted) return;
    setSaving(true);
    setError("");
    let savedCount = 0;
    try {
      for (const { candidate } of chosen) {
        if (scope.signal.aborted) return;
        await workspaceRequest(
          scope,
          "/memories",
          json("PUT", { label: candidate.label, value: candidate.value }),
        );
        savedCount += 1;
      }
      if (!scope.signal.aborted) {
        onSaved(savedCount);
      }
    } catch (reason) {
      if (!scope.signal.aborted) {
        if (savedCount > 0) onSaved(savedCount);
        setError(reason instanceof Error ? reason.message : "保存常用信息失败");
      }
    } finally {
      if (!scope.signal.aborted) setSaving(false);
    }
  }

  const chosenCount = savable.filter(({ candidate }) =>
    selected.has(candidate.label),
  ).length;

  return (
    <section className="memory-suggestions" aria-label="沉淀常用信息">
      <div className="memory-suggestions-header">
        <button
          type="button"
          className="memory-suggestions-toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded((current) => !current)}
        >
          <BookmarkPlus size="var(--icon-sm)" />
          <span>
            可沉淀为常用信息 · {candidates.length} 项
            {savable.length === 0 ? "（已全部保存）" : ""}
          </span>
          {expanded ? (
            <ChevronUp size="var(--icon-sm)" />
          ) : (
            <ChevronDown size="var(--icon-sm)" />
          )}
        </button>
        {onUseTemplate && otherTemplates.length > 0 && (
          <div className="memory-cross-fill">
            {otherTemplates.length === 1 ? (
              <button
                type="button"
                className="memory-cross-btn"
                onClick={() => onUseTemplate(otherTemplates[0].id)}
              >
                <span>用常用信息填「{otherTemplates[0].name}」</span>
                <ArrowUpRight size="var(--icon-sm)" />
              </button>
            ) : (
              <>
                <select
                  aria-label="选择要继续填写的表格"
                  value={activeTemplateId}
                  onChange={(event) => setNextTemplateId(event.target.value)}
                >
                  {otherTemplates.map((doc) => (
                    <option key={doc.id} value={doc.id}>
                      {doc.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="memory-cross-btn"
                  onClick={() => activeTemplateId && onUseTemplate(activeTemplateId)}
                >
                  <span>去填此表</span>
                  <ArrowUpRight size="var(--icon-sm)" />
                </button>
              </>
            )}
          </div>
        )}
      </div>

      {expanded && (
        <div className="memory-suggestions-body">
          <div className="memory-chips" role="group" aria-label="候选常用信息">
            {items.map(({ candidate, status }) => {
              const isSaved = status === "saved";
              const isChecked = !isSaved && selected.has(candidate.label);
              return (
                <button
                  key={`${candidate.label}-${candidate.address}`}
                  type="button"
                  className="memory-chip"
                  data-status={status}
                  aria-pressed={isSaved ? undefined : isChecked}
                  disabled={saving || isSaved}
                  onClick={() => toggleLabel(candidate.label)}
                  title={`${candidate.label}：${candidate.value}`}
                >
                  {isSaved && <Check size="var(--icon-sm)" />}
                  <span className="memory-chip-label">{candidate.label}</span>
                  <span className="memory-chip-value">{candidate.value}</span>
                  {status === "update" && (
                    <span className="memory-chip-badge">更新</span>
                  )}
                  {isSaved && (
                    <span className="memory-chip-badge">已保存</span>
                  )}
                </button>
              );
            })}
          </div>
          {error && (
            <p className="inline-error" role="alert">
              {error}
            </p>
          )}
          {savable.length > 0 && (
            <div className="memory-suggestions-actions">
              <button
                type="button"
                className="memory-select-all"
                disabled={saving}
                onClick={toggleAllSavable}
              >
                {savable.every(({ candidate }) => selected.has(candidate.label))
                  ? "取消全选"
                  : `全选可保存 (${savable.length})`}
              </button>
              <button
                type="button"
                className="primary memory-save-btn"
                disabled={saving || chosenCount === 0}
                onClick={() => void saveSelected()}
              >
                {saving
                  ? "正在保存…"
                  : chosenCount > 0
                    ? `保存到常用信息 (${chosenCount})`
                    : "请选择要保存的信息"}
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
