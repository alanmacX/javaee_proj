import { useId } from "react";
import type { Provider, RuntimeNumberField, RuntimeSettings } from "../api";
import "../advanced-runtime.css";

export type RuntimeDraft = Partial<
  Record<RuntimeNumberField, number | ""> &
    Pick<RuntimeSettings, "thinking_mode" | "log_level">
>;

const numericFields = [
  {
    name: "max_steps",
    label: "任务步骤上限",
    description: "限制任务运行时的步骤数。",
  },
  {
    name: "model_timeout",
    label: "模型超时（秒）",
    description: "单次模型请求的最长等待时间。",
  },
  {
    name: "max_input_tokens",
    label: "输入令牌上限",
    description: "用于判断何时压缩任务上下文。",
  },
  {
    name: "max_output_tokens",
    label: "输出令牌上限",
    description: "限制单次模型响应的生成令牌数。",
  },
  {
    name: "max_retries",
    label: "模型重试次数",
    description: "模型请求失败后的最大重试次数。",
  },
] satisfies { name: RuntimeNumberField; label: string; description: string }[];

const thinkingOptions: Record<RuntimeSettings["thinking_mode"], string> = {
  default: "服务商默认",
  disabled: "关闭",
  enabled: "开启",
};
const logLevels: RuntimeSettings["log_level"][] = [
  "DEBUG",
  "INFO",
  "WARNING",
  "ERROR",
  "CRITICAL",
];

export function AdvancedRuntimeSettings({
  provider,
  draft,
  disabled,
  onChange,
  onReset,
}: {
  provider: Provider;
  draft: RuntimeDraft;
  disabled: boolean;
  onChange: (change: RuntimeDraft) => void;
  onReset: () => void;
}) {
  const id = useId();

  return (
    <details
      className="advanced-runtime"
      onInvalid={(event) => {
        event.currentTarget.open = true;
      }}
    >
      <summary>高级运行参数</summary>
      <div className="advanced-runtime-fields">
        {numericFields.map(({ name, label, description }) => {
          const { min, max } = provider.runtime_limits[name];
          const fieldId = `${id}-${name}`;
          return (
            <div className="advanced-runtime-field" key={name}>
              <label htmlFor={fieldId}>{label}</label>
              <input
                id={fieldId}
                type="number"
                required
                step={1}
                min={min}
                max={max}
                aria-describedby={`${fieldId}-note`}
                disabled={disabled}
                value={draft[name] ?? provider[name]}
                onChange={(event) => {
                  const value = event.currentTarget.valueAsNumber;
                  onChange({ [name]: Number.isNaN(value) ? "" : value });
                }}
              />
              <p className="form-note" id={`${fieldId}-note`}>
                {description}范围为 {min}–{max} 的整数。
              </p>
            </div>
          );
        })}
        <div className="advanced-runtime-field">
          <label htmlFor={`${id}-thinking`}>思考模式</label>
          <select
            id={`${id}-thinking`}
            aria-describedby={`${id}-thinking-note`}
            disabled={disabled}
            value={draft.thinking_mode ?? provider.thinking_mode}
            onChange={(event) =>
              onChange({
                thinking_mode: event.currentTarget
                  .value as RuntimeSettings["thinking_mode"],
              })
            }
          >
            {Object.entries(thinkingOptions).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <p className="form-note" id={`${id}-thinking-note`}>
            适用于 DeepSeek 官方接口。默认沿用服务商设置。
          </p>
        </div>
        <div className="advanced-runtime-field">
          <label htmlFor={`${id}-log-level`}>日志级别</label>
          <select
            id={`${id}-log-level`}
            aria-describedby={`${id}-log-level-note`}
            disabled={disabled}
            value={draft.log_level ?? provider.log_level}
            onChange={(event) =>
              onChange({
                log_level: event.currentTarget
                  .value as RuntimeSettings["log_level"],
              })
            }
          >
            {logLevels.map((level) => (
              <option key={level} value={level}>
                {level}
              </option>
            ))}
          </select>
          <p className="form-note" id={`${id}-log-level-note`}>
            应用日志的最低输出级别。保存后立即生效。
          </p>
        </div>
      </div>
      <button
        type="button"
        className="secondary"
        disabled={disabled}
        onClick={onReset}
      >
        恢复默认值
      </button>
    </details>
  );
}
