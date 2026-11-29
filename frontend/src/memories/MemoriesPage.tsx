import { ChevronRight, Plus } from "lucide-react";

import type { Memory } from "../api";
import type { MemoryEdit } from "./useMemoryEditor";

export function MemoriesPage({
  memories,
  setMemoryEdit,
}: {
  memories: Memory[];
  setMemoryEdit: (edit: MemoryEdit) => void;
}) {
  return (
    <section className="memory-page page-scroll">
      <div className="page-heading">
        <h1>常用信息</h1>
        <button
          className="primary"
          onClick={() => setMemoryEdit({ label: "", value: "" })}
        >
          <Plus size="var(--icon-md)" />
          添加
        </button>
      </div>
      {memories.length ? (
        <div className="memory-list">
          {memories.map((memory) => (
            <button
              key={memory.id}
              className="memory-row"
              onClick={() =>
                setMemoryEdit({
                  id: memory.id,
                  label: memory.label,
                  value: memory.value,
                  original: memory.label,
                })
              }
            >
              <strong>{memory.label}</strong>
              <p>{memory.value}</p>
              <span>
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
