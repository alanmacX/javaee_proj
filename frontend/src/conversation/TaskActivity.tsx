import { BrainCircuit, Check, Circle, LoaderCircle, X } from "lucide-react";
import type { AgentEvent, Task } from "../api";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { running, type TaskEventHistory } from "./taskEvents";
import { useTaskActivity } from "./useTaskActivity";

const toolNames: Record<string, string> = {
  list_documents: "查看资料列表",
  read_document: "读取文档",
  search_sources: "检索资料",
  fill_template: "填写并核对待填表格",
  fill_word_from_workbook: "将 Excel 数据填入 Word",
  fill_table_rows: "批量填写 Excel",
  fill_table_from_source: "按来源批量填写 Excel",
  inspect_form: "查看待填表格结构",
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

type Step = { event: AgentEvent; outcome?: AgentEvent };

function activitySteps(rows: AgentEvent[]) {
  const steps: Step[] = [];
  const calls = new Map<string, Step>();
  const legacyCalls = new Map<string, Step>();
  for (const event of rows) {
    const { call_id, actor, name } = event.payload;
    const legacyKey = JSON.stringify([actor, name]);
    if (event.kind === "tool_start" || event.kind === "delegation") {
      const step = { event };
      steps.push(step);
      if (event.kind === "tool_start") {
        if (call_id) calls.set(call_id, step);
        else legacyCalls.set(legacyKey, step);
      }
    } else if (event.kind === "tool_end" || event.kind === "tool_error") {
      const start = call_id
        ? calls.get(call_id)
        : event.kind === "tool_end"
          ? legacyCalls.get(legacyKey)
          : undefined;
      if (start) start.outcome = event;
      else steps.push({ event, outcome: event });
    }
  }
  return steps;
}

function eventLabel({ event, outcome }: Step) {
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
  return Array.from(
    new Set(
      [
        toolNames[name || ""] || name,
        outcome?.payload.summary || summary,
        detail,
        outcome?.payload.detail,
        outcome?.payload.error ?? error,
      ].filter(Boolean),
    ),
  ).join(" · ");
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
  const steps = activitySteps(rows);
  return (
    <details
      className="activity"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        执行记录
        {rows.length > 0 && (
          <span>{steps.filter((step) => step.outcome).length} 步</span>
        )}
      </summary>
      <div>
        {steps.map((step) => {
          const { event, outcome } = step;
          const failed = outcome?.kind === "tool_error";
          return (
            <div
              key={event.seq}
              className={`activity-row ${failed ? "activity-error" : ""}`}
            >
              {event.kind === "delegation" ? (
                <BrainCircuit size="var(--icon-sm)" />
              ) : failed ? (
                <X size="var(--icon-sm)" />
              ) : outcome ? (
                <Check size="var(--icon-sm)" />
              ) : (
                <Circle size="var(--icon-sm)" />
              )}
              <span>{eventLabel(step)}</span>
              {event.payload.actor && event.payload.actor !== "folio" && (
                <small>
                  {agentNames[event.payload.actor] || event.payload.actor}
                </small>
              )}
            </div>
          );
        })}
        {open && !running(task) && !loaded && !error && (
          <div className="activity-row" role="status">
            <LoaderCircle
              size="var(--icon-sm)"
              className="spin"
              aria-hidden="true"
            />
            正在加载执行记录…
          </div>
        )}
        {loaded && steps.length === 0 && <p>未调用工具</p>}
        {error && <p className="inline-error" role="alert">{error}</p>}
      </div>
    </details>
  );
}
