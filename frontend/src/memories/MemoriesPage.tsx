import { ChevronRight, FolderOpen, Plus } from "lucide-react";
import { useEffect, useMemo, useRef, type ReactNode } from "react";

import type { Memory } from "../api";
import type { MemoryEdit } from "./useMemoryEditor";

const UNCATEGORIZED = "未分组";

export function MemoriesPage({
  memories,
  setMemoryEdit,
  focusRequest,
  searchAction,
}: {
  memories: Memory[];
  setMemoryEdit: (edit: MemoryEdit) => void;
  focusRequest: { id: string } | null;
  searchAction: ReactNode;
}) {
  const focusedRow = useRef<HTMLButtonElement>(null);
  const focusAvailable = memories.some(
    (memory) => memory.id === focusRequest?.id,
  );
  useEffect(() => {
    if (!focusAvailable || !focusRequest) return;
    focusedRow.current?.focus({ preventScroll: true });
    focusedRow.current?.scrollIntoView({ block: "center" });
  }, [focusAvailable, focusRequest]);

  const groups = useMemo(() => {
    const grouped = new Map<string, Memory[]>();
    for (const item of memories) {
      const key = item.category?.trim() || UNCATEGORIZED;
      const bucket = grouped.get(key) ?? [];
      bucket.push(item);
      grouped.set(key, bucket);
    }
    const entries = [...grouped.entries()];
    entries.sort(([left], [right]) => {
      if (left === UNCATEGORIZED && right !== UNCATEGORIZED) return 1;
      if (right === UNCATEGORIZED && left !== UNCATEGORIZED) return -1;
      return 0;
    });
    return entries;
  }, [memories]);

  return (
    <section className="memory-page page-scroll">
      <div className="page-heading">
        <div>
          <h1>常用信息</h1>
          {memories.length > 0 && (
            <p className="memory-subtitle">
              共 {memories.length} 项 · 按 {groups.length} 个语义分组自动整理，填表时优先匹配并支持跨会话复用
            </p>
          )}
        </div>
        <div className="heading-actions">
          {searchAction}
          <button
            className="primary"
            onClick={() => setMemoryEdit({ label: "", value: "", category: "" })}
          >
            <Plus className="icon-md" />
            添加
          </button>
        </div>
      </div>
      {memories.length ? (
        <div className="memory-groups">
          {groups.map(([groupName, items]) => (
            <section className="memory-group-card" key={groupName} aria-label={groupName}>
              <div className="memory-group-header">
                <div className="memory-group-title">
                  <FolderOpen className="icon-sm" />
                  <h2>{groupName}</h2>
                  <span className="memory-group-count">{items.length}</span>
                </div>
                <button
                  type="button"
                  className="text-button"
                  onClick={() =>
                    setMemoryEdit({
                      label: "",
                      value: "",
                      category: groupName === UNCATEGORIZED ? "" : groupName,
                    })
                  }
                >
                  <Plus className="icon-sm" />
                  新增到此分组
                </button>
              </div>
              <div className="memory-list">
                {items.map((memory) => (
                  <button
                    key={memory.id}
                    className="memory-row"
                    aria-label={`编辑常用信息 ${memory.label}`}
                    ref={memory.id === focusRequest?.id ? focusedRow : undefined}
                    data-search-match={memory.id === focusRequest?.id || undefined}
                    onClick={() =>
                      setMemoryEdit({
                        id: memory.id,
                        label: memory.label,
                        value: memory.value,
                        category: memory.category ?? "",
                        original: memory.label,
                      })
                    }
                  >
                    <strong title={memory.label}>{memory.label}</strong>
                    <p>{memory.value}</p>
                    <span aria-hidden="true">
                      编辑 <ChevronRight className="icon-sm" />
                    </span>
                  </button>
                ))}
              </div>
            </section>
          ))}
        </div>
      ) : (
        <div className="memory-empty">
          <FolderOpen className="icon-lg" />
          <h2>还没有常用信息</h2>
          <p>
            可以直接添加个人身份、联系方式、项目信息等高频字段；或者直接上传表格开始填写，Agent 在缺失关键信息时会引导你一次填好并同步入库。
          </p>
          <button
            className="secondary"
            onClick={() => setMemoryEdit({ label: "", value: "", category: "" })}
          >
            <Plus className="icon-md" />
            添加第一条常用信息
          </button>
        </div>
      )}
    </section>
  );
}
