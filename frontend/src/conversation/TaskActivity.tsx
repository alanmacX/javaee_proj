import { BrainCircuit, Check, Circle, X } from "lucide-react";
import type { AgentEvent, Task } from "../api";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { running, type TaskEventHistory } from "./taskEvents";
import { useTaskActivity } from "./useTaskActivity";

const toolNames: Record<string, string> = {
  list_documents: "查看资料列表",
  read_document: "读取文档",
  search_sources: "检索资料",
  fill_template: "填写并核对表单",
  fill_word_from_workbook: "将 Excel 数据填入 Word",
  fill_table_rows: "批量填写 Excel",
  fill_table_from_source: "按来源批量填写 Excel",
  inspect_form: "查看表单结构",
  inspect_data_merge: "核对数据类型、口径与覆盖范围",
  generate_table: "生成表格",
  save_extraction: "保存提取结果",
  edit_document: "修改文档",
  list_memories: "读取常用信息",
  remember_user_fact: "保存常用信息",
  read_output: "读取上次结果",
};

const agentNames: Record<string, string> = {
  folio: "Folio",
  "evidence-reader": "资料查证",
  "template-reviewer": "表格检查",
};

function eventLabel(event: AgentEvent) {
  const { subagent_type, name, summary, description, detail, error } =
    event.payload;
  if (event.kind === "delegation") {
    return [
      agentNames[subagent_type || ""] || subagent_type,
      summary,
      description,
      detail,
    ]
      .filter(Boolean)
      .join(" · ");
  }
  return [
    toolNames[name || ""] || name,
    summary,
    detail,
    event.kind === "tool_error" && error,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function TaskActivity({
  task,
  scope,
  live,
}: {
  task: Task;
  scope: WorkspaceScope;
  live?: TaskEventHistory;
}) {
  const { rows, loaded, error, open, setOpen } = useTaskActivity(
    scope,
    task.id,
    running(task),
    live,
  );
  return (
    <details
      className="activity"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        {running(task) ? "处理中…" : "执行记录"}
        {rows.length > 0 && (
          <span>{rows.filter((e) => e.kind === "tool_end").length} 步</span>
        )}
      </summary>
      <div>
        {rows
          .filter((e) =>
            ["tool_start", "tool_error", "delegation"].includes(e.kind),
          )
          .map((e) => (
            <div
              key={e.seq}
              className={`activity-row ${e.kind === "tool_error" ? "activity-error" : ""}`}
            >
              {e.kind === "delegation" ? (
                <BrainCircuit size="var(--icon-sm)" />
              ) : e.kind === "tool_error" ? (
                <X size="var(--icon-sm)" />
              ) : rows.some(
                  (done) =>
                    done.kind === "tool_end" &&
                    done.seq > e.seq &&
                    (e.payload.call_id
                      ? done.payload.call_id === e.payload.call_id
                      : done.payload.name === e.payload.name &&
                        done.payload.actor === e.payload.actor),
                ) ? (
                <Check size="var(--icon-sm)" />
              ) : (
                <Circle size="var(--icon-sm)" />
              )}
              <span>{eventLabel(e)}</span>
              {e.payload.actor && e.payload.actor !== "folio" && (
                <small>{agentNames[e.payload.actor] || e.payload.actor}</small>
              )}
            </div>
          ))}
        {loaded &&
          !rows.some((e) => ["tool_start", "delegation"].includes(e.kind)) && (
            <p>未调用工具</p>
          )}
        {error && <p className="inline-error">{error}</p>}
      </div>
    </details>
  );
}
