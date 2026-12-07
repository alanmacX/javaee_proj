import { ChevronRight, Plus } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";

import type { Memory } from "../api";
import type { MemoryEdit } from "./useMemoryEditor";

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

  return (
    <section className="memory-page page-scroll">
      <div className="page-heading">
        <h1>常用信息</h1>
        <div className="heading-actions">
          {searchAction}
          <button
            className="primary"
            onClick={() => setMemoryEdit({ label: "", value: "" })}
          >
            <Plus size="var(--icon-md)" />
            添加
          </button>
        </div>
      </div>
      {memories.length ? (
        <div className="memory-list">
          {memories.map((memory) => (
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
                  original: memory.label,
                })
              }
            >
              <strong title={memory.label}>{memory.label}</strong>
              <p>{memory.value}</p>
              <span aria-hidden="true">
                编辑 <ChevronRight size="var(--icon-sm)" />
              </span>
            </button>
          ))}
        </div>
      ) : (
        <div className="table-empty">暂无常用信息</div>
      )}
    </section>
  );
}
