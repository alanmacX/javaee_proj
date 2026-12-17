import {
  BrainCircuit,
  Check,
  ChevronDown,
  ChevronRight,
  Circle,
  LoaderCircle,
  X,
} from "lucide-react";
import type { ActivityReference, Task } from "../api";
import { addressLabel } from "../library/documentLabels";
import { InstructionCitation } from "../preview/InstructionCitation";
import type { OpenPreview } from "../preview/usePreview";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import {
  activitySteps,
  running,
  type ActivityStep,
  type TaskEventHistory,
} from "./taskEvents";
import { useTaskActivity } from "./useTaskActivity";

const toolNames: Record<string, string> = {
  list_documents: "查看资料列表",
  read_document: "读取文档",
  search_sources: "检索资料",
  fill_template: "填写并核对待填表格",
  generate_table: "生成表格",
  save_extraction: "保存提取结果",
  edit_document: "修改文档",
  remember_user_fact: "保存常用信息",
};
const agentNames: Record<string, string> = {
  folio: "Folio",
  "evidence-reader": "资料查证",
  "template-reviewer": "表格检查",
};

function actionName(step: ActivityStep) {
  return step.event.kind === "delegation"
    ? `委派${agentNames[step.event.payload.subagent_type || ""] || "子任务"}`
    : toolNames[step.event.payload.name || ""] ||
        step.event.payload.name ||
        "工具操作";
}
function failedStep(step: ActivityStep) {
  return (
    step.outcome?.kind === "tool_error" ||
    step.outcome?.payload.status === "error"
  );
}
function duration(value?: number) {
  return value !== undefined && Number.isFinite(value) && value >= 1000
    ? `${(value / 1000).toFixed(1)}s`
    : "";
}

function Reference({
  reference,
  scope,
  openPreview,
  ready,
}: {
  reference: ActivityReference;
  scope: WorkspaceScope;
  openPreview: OpenPreview;
  ready: boolean;
}) {
  const name =
    reference.label ||
    (reference.kind === "artifact"
      ? "生成文件"
      : reference.kind === "task_input"
        ? "来源指令"
        : "资料原文");
  if (!ready)
    return <span className="activity-unavailable">{name} · 正在核对位置</span>;
  if (reference.available === false)
    return (
      <span className="activity-unavailable">
        {name}{reference.address && ` · ${addressLabel(reference.address)}`} ·{" "}
        {reference.kind === "artifact"
          ? "中间版本已清理或不可用"
          : "当前不可用"}
      </span>
    );
  if (reference.kind === "task_input")
    return (
      <InstructionCitation
        scope={scope}
        source={{
          document_id: "task_input",
          address: "request",
          quote: "",
          source_task_id: reference.source_task_id ?? reference.id,
        }}
      />
    );
  if (!reference.id) return null;
  return (
    <button
      type="button"
      className="activity-reference"
      onClick={() =>
        openPreview({
          kind: reference.kind as "document" | "artifact",
          id: reference.id!,
          address: reference.address,
          slot_index: reference.slot_index,
        })
      }
    >
      <span>
        {name}
        {reference.address && ` · ${addressLabel(reference.address)}`}
      </span>
      <ChevronRight className="icon-sm" aria-hidden="true" />
    </button>
  );
}

function StepDetails({
  step,
  scope,
  active,
  openPreview,
  linksReady,
  taskStatus,
}: {
  step: ActivityStep;
  scope: WorkspaceScope;
  active: boolean;
  openPreview: OpenPreview;
  linksReady: boolean;
  taskStatus: Task["status"];
}) {
  const payload = { ...step.event.payload, ...step.outcome?.payload };
  const corrected = !!step.correctedBy;
  const failed = failedStep(step) && !corrected;
  const status = corrected
    ? "已纠正"
    : failed
      ? "未通过"
      : step.outcome
      ? "成功"
      : step.event.kind === "delegation"
        ? "已委派"
        : active
          ? "进行中"
          : "未完成";
  const references = [
    ...new Map(
      (payload.refs ?? []).map((reference) => [
        JSON.stringify([
          reference.kind,
          reference.id,
          reference.address,
          reference.slot_index,
          reference.source_task_id,
        ]),
        reference,
      ]),
    ).values(),
  ];
  const receipt = payload.receipt;
  const error = payload.error_info;
  const retryOf = payload.retry_of;
  const resolved = receipt?.resolved_this_run ?? [];
  const name = step.event.payload.name;
  const legacySearchCount =
    name === "search_sources"
      ? payload.summary?.match(/^已读取 (\d+) 项$/)?.[1]
      : undefined;
  const summary = legacySearchCount === undefined
    ? payload.summary
    : legacySearchCount === "0"
      ? "未找到匹配位置"
      : `命中 ${legacySearchCount} 处`;
  const actor =
    payload.actor && payload.actor !== "folio"
      ? agentNames[payload.actor] || payload.actor
      : undefined;
  const elapsed = duration(payload.duration_ms);
  const heading = (
    <>
      {failed ? (
        <X className="icon-sm" aria-hidden="true" />
      ) : step.outcome ? (
        <Check className="icon-sm" role="img" aria-label={corrected ? "已纠正" : "成功"} />
      ) : step.event.kind === "delegation" ? (
        <BrainCircuit className="icon-sm" aria-hidden="true" />
      ) : active ? (
        <LoaderCircle className="spin icon-sm" aria-hidden="true" />
      ) : (
        <Circle className="icon-sm" aria-hidden="true" />
      )}
      <span className="activity-step-name">
        <strong>{actionName(step)}</strong>
        {summary && <span className="activity-step-note">{summary}</span>}
        {actor && <span className="activity-step-note">{actor}</span>}
      </span>
      <small className="activity-step-state">
        {status !== "成功" && status}
        {retryOf && ` · 重试（第 ${payload.attempt ?? 2} 次尝试）`}
        {elapsed && ` ${elapsed}`}
      </small>
    </>
  );
  const className = `activity-step${failed ? " activity-error" : ""}`;
  const hasDetails =
    references.length ||
    payload.validation?.length ||
    receipt ||
    error ||
    payload.error ||
    typeof payload.written_count === "number";
  if (!hasDetails) {
    return (
      <div className={className}>
        <div className="activity-step-heading">{heading}</div>
      </div>
    );
  }
  return (
    <details className={className}>
      <summary className="activity-step-heading">
        {heading}
        <ChevronRight
          className="activity-disclosure icon-sm"
          aria-hidden="true"
        />
      </summary>
      <div className="activity-step-content">
        {typeof payload.written_count === "number" && (
          <p>实际写入 {payload.written_count} 处。</p>
        )}
        {(error || payload.error) && (
          <section className="activity-error-detail" aria-label={corrected ? "原拒写原因" : "校验错误"}>
            {corrected && <p>后续重试已成功，以下是本次拒写原因。</p>}
            <p>{error?.message || payload.error}</p>
            {!!error?.path?.length && (
              <p>
                参数位置：
                <code>
                  {Array.isArray(error.path)
                    ? error.path.join(".")
                    : error.path}
                </code>
              </p>
            )}
            {!!error?.received_keys?.length && (
              <p>收到的事项：{error.received_keys.join("、")}</p>
            )}
            {!!error?.allowed?.length && (
              <p>可用事项：{error.allowed.join("、")}</p>
            )}
            {!!error?.slots?.length && (
              <div>
                <p>该位置的可用空位：</p>
                {error.slots.map((slot, index) => (
                  <p key={index}>
                    {slot.address ? addressLabel(slot.address) : "当前位置"}
                    {slot.slot_index !== undefined &&
                      ` · 第 ${slot.slot_index + 1} 空`}
                    {slot.placeholder && ` · ${slot.placeholder}`}
                  </p>
                ))}
              </div>
            )}
            {!!error?.issues?.length && (
              <ul>
                {error.issues.map((issue, index) => (
                  <li key={index}>
                    <code>{issue.path.join(".")}</code> · {issue.message}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
        {!!references.length && (
          <div
            className={`activity-references${name === "search_sources" ? " activity-search-results" : ""}`}
            aria-label={name === "search_sources" ? "检索命中位置" : "本步文件与位置"}
          >
            {references.map((reference, index) => (
              <Reference
                key={`${reference.kind}-${reference.id}-${reference.address}-${index}`}
                reference={reference}
                scope={scope}
                openPreview={openPreview}
                ready={linksReady}
              />
            ))}
            {(payload.hit_count ?? 0) > references.length && (
              <small className="activity-unavailable">
                显示前 {references.length} 处
              </small>
            )}
          </div>
        )}
        {!!payload.validation?.length && (
          <ul className="activity-validations" aria-label="核验结果">
            {payload.validation.map((validation, index) => (
              <li key={`${validation.code}-${index}`}>
                <span>
                  {validation.status === "passed"
                    ? "通过"
                    : validation.status === "failed"
                      ? "未通过"
                      : "未执行"}
                </span>
                {validation.label || "核验"}
              </li>
            ))}
          </ul>
        )}
        {receipt && (
          <section className="activity-receipt" aria-label="本步处理结果">
            {receipt.commit_state === "pending_task_commit" && (
              <p>
                {taskStatus === "completed"
                  ? `提取记录已随任务完成入账${receipt.saved_records === undefined ? "" : `（${receipt.saved_records} 条）`}。`
                  : active
                    ? `已暂存 ${receipt.saved_records ?? 0} 条提取记录，任务完成后入账。`
                    : taskStatus === "recovery_failed"
                      ? "提取记录尚未发布，待任务恢复后确认。"
                      : "本轮暂存的提取记录未发布。"}
              </p>
            )}
            <p>
              本轮已解决 {receipt.resolved_count ?? resolved.length} 项 ·
              当前待补 {receipt.missing_count ?? receipt.missing?.length ?? 0}{" "}
              项
              {!!receipt.remaining_placeholder_count &&
                ` · 文件仍有 ${receipt.remaining_placeholder_count} 处占位符`}
            </p>
            {!!resolved.length && (
              <ul>
                {resolved.map((item, index) => (
                  <li key={`${item.description}-${index}`}>
                    已解决：{item.description}
                    {item.targets?.map((target, offset) => linksReady && receipt.artifact_id && references.some((reference) => reference.kind === "artifact" && reference.id === receipt.artifact_id && reference.available !== false)
                      ? <button type="button" className="activity-reference" key={`${target.address}-${offset}`}
                          onClick={() => openPreview({kind:"artifact",id:receipt.artifact_id!,address:target.address,slot_index:target.slot_index})}>查看结果 · {addressLabel(target.address)}</button>
                      : <span key={`${target.address}-${offset}`}> · {addressLabel(target.address)}</span>)}
                  </li>
                ))}
              </ul>
            )}
            {!!receipt.missing?.length && (
              <ul>
                {receipt.missing.map((item, index) => (
                  <li key={`${item}-${index}`}>待补：{item}</li>
                ))}
              </ul>
            )}
            {!!receipt.notices?.length && (
              <ul>
                {receipt.notices.map((notice, index) => (
                  <li key={`${notice}-${index}`}>当前仍需留意：{notice}</li>
                ))}
              </ul>
            )}
          </section>
        )}
      </div>
    </details>
  );
}

export function TaskActivity({
  task,
  scope,
  live,
  openPreview,
}: {
  task: Task;
  scope: WorkspaceScope;
  live?: TaskEventHistory;
  openPreview: OpenPreview;
}) {
  const active = running(task);
  const { rows, loaded, error, open, setOpen, retry } = useTaskActivity(
    scope,
    task.id,
    active,
    live,
    task.status,
  );
  const steps = activitySteps(rows);
  const correctedCount = steps.filter((step) => step.correctedBy).length;
  const uncorrectedCount = steps.filter((step) => failedStep(step) && !step.correctedBy).length;
  const pending = steps.filter(
    (step) => step.event.kind === "tool_start" && !step.outcome,
  );
  const current = pending.at(-1);
  const reads = steps.filter((step) =>
    step.outcome && !failedStep(step) &&
    ["list_documents", "read_document", "search_sources"].includes(step.event.payload.name || ""),
  );
  const readIds = new Set(reads.map((step) => step.event.seq));
  const visible = steps.filter((step) => !readIds.has(step.event.seq));
  const renderStep = (step: ActivityStep) => (
    <StepDetails
      key={step.event.seq}
      step={step}
      scope={scope}
      active={active}
      openPreview={openPreview}
      linksReady={active || loaded}
      taskStatus={task.status}
    />
  );
  const summaries = rows.filter(
    (event) =>
      event.kind === "model_summary" &&
      event.payload.public_summary?.source === "provider_public_summary" &&
      event.payload.public_summary.provider &&
      event.payload.public_summary.text,
  );
  return (
    <details
      className="activity"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        {open ? (
          <ChevronDown className="icon-sm" />
        ) : (
          <ChevronRight className="icon-sm" />
        )}
        活动
        {active ? (
          <span className="activity-current" role="status">
            {current
              ? actionName(current)
              : task.status === "queued"
                ? "等待执行"
                : "处理中"}
          </span>
        ) : (
          steps.length > 0 && (
            <span>
              {steps.length} 步
              {correctedCount > 0 && ` · ${correctedCount} 次已纠正`}
              {uncorrectedCount > 0 && ` · ${uncorrectedCount} 次未通过`}
            </span>
          )
        )}
      </summary>
      {open && <div className="activity-body">
        {reads.length > 0 && (
          <details className="activity-read-group">
            <summary>查阅资料 <small>{reads.length} 条</small></summary>
            {reads.map(renderStep)}
          </details>
        )}
        {visible.map(renderStep)}
        {summaries.map((event) => (
          <section
            className="activity-model-summary"
            key={event.seq}
            aria-label="模型摘要"
          >
            <h4>模型摘要</h4>
            <small>
              来源：{event.payload.public_summary!.provider} · 接口公开摘要
            </small>
            <p>{event.payload.public_summary!.text}</p>
          </section>
        ))}
        {open && !active && !loaded && !error && (
          <div className="activity-row" role="status">
            <LoaderCircle className="spin icon-sm" />
            正在加载处理记录…
          </div>
        )}
        {loaded && steps.length === 0 && summaries.length === 0 && <p>本轮没有文件操作</p>}
        {error && (
          <div>
            <p className="inline-error" role="alert">
              {error}
            </p>
            <button type="button" className="text-button" onClick={retry}>
              重新加载记录
            </button>
          </div>
        )}
      </div>}
    </details>
  );
}
