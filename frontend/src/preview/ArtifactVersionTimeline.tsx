import { ChevronDown, ChevronUp, GitCommitHorizontal } from "lucide-react";
import { useState } from "react";
import type { ArtifactVersion } from "../api";
import "./artifact-grid.css";

function formatShortTime(raw?: string): string {
  if (!raw) return "";
  const date = new Date(raw.includes("T") ? raw : `${raw.replace(" ", "T")}Z`);
  if (Number.isNaN(date.getTime())) return raw.slice(0, 16);
  const now = new Date();
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();
  const hours = String(date.getHours()).padStart(2, "0");
  const mins = String(date.getMinutes()).padStart(2, "0");
  if (sameDay) return `${hours}:${mins}`;
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${month}-${day} ${hours}:${mins}`;
}

function versionKindLabel(item: ArtifactVersion): string {
  if (item.link_type === "edit") return "手动修订";
  if (item.kind === "document_edit") return "文档修改";
  if (item.parent_id) return "续填";
  return "初始生成";
}

function versionStats(item: ArtifactVersion): string[] {
  const parts: string[] = [];
  if (item.kind === "document_edit") {
    return typeof item.operation_count === "number" && item.operation_count > 0
      ? [`${item.operation_count} 处修改`]
      : [];
  }
  if (typeof item.filled_count === "number") {
    const delta =
      item.parent_id &&
      typeof item.delta_filled === "number" &&
      item.delta_filled !== 0
        ? ` (${item.delta_filled > 0 ? "+" : ""}${item.delta_filled})`
        : "";
    parts.push(`已填 ${item.filled_count} 项${delta}`);
  }
  if (typeof item.manual_count === "number" && item.manual_count > 0) {
    parts.push(`修订 ${item.manual_count} 处`);
  }
  if (typeof item.missing_count === "number") {
    parts.push(
      item.missing_count > 0 ? `待补 ${item.missing_count} 项` : "已填齐",
    );
  }
  return parts;
}

export function ArtifactVersionTimeline({
  versions,
  activeId,
  saving,
  compact = false,
  onSelect,
  onContinue,
  original,
}: {
  versions: ArtifactVersion[];
  activeId: string;
  saving: boolean;
  compact?: boolean;
  onSelect: (id: string) => void;
  onContinue?: () => void;
  original?: { name: string; open?: () => void };
}) {
  const [expanded, setExpanded] = useState(false);
  if (!versions.length) return null;
  if (compact && versions.length < 2) return null;
  if (!compact && versions.length < 2 && !original?.open) return null;

  const versionById = new Map(versions.map((item) => [item.id, item.version]));

  return (
    <div className={`artifact-version-header${compact ? " compact" : ""}`}>
      <div className="artifact-version-bar">
        <div
          className="artifact-grid-segments"
          role="group"
          aria-label="版本切换"
        >
          {original?.open && (
            <button
              type="button"
              disabled={saving}
              title={`查看原件：${original.name}`}
              onClick={original.open}
            >
              原件
            </button>
          )}
          {versions.map(({ id, version }) => (
            <button
              key={id}
              type="button"
              aria-pressed={id === activeId}
              disabled={saving}
              onClick={() => onSelect(id)}
            >
              v{version}
            </button>
          ))}
        </div>
        {versions.length >= 2 && (
          <button
            type="button"
            className="version-timeline-toggle"
            aria-expanded={expanded}
            disabled={saving}
            onClick={() => setExpanded((current) => !current)}
          >
            <GitCommitHorizontal className="icon-sm" />
            <span>历史</span>
            {expanded ? (
              <ChevronUp className="icon-sm" />
            ) : (
              <ChevronDown className="icon-sm" />
            )}
          </button>
        )}
      </div>
      {expanded && (
        <ol className="version-timeline" aria-label="生成文件版本记录">
          {original && (
            <li className="version-node">
              <span className="version-rail" aria-hidden="true">
                <span className="version-dot" />
              </span>
              <div className="version-node-card">
                <button
                  type="button"
                  className="version-node-select"
                  disabled={saving || !original.open}
                  onClick={original.open}
                >
                  <div className="version-node-head">
                    <span className="version-tag">原件</span>
                    <span className="version-summary">{original.name}</span>
                  </div>
                </button>
              </div>
            </li>
          )}
          {versions.map((item, index) => {
            const isActive = item.id === activeId;
            const parentVersion = item.parent_id
              ? versionById.get(item.parent_id)
              : undefined;
            const stats = versionStats(item);
            const timeLabel = formatShortTime(item.created_at);
            const kindKey =
              item.link_type === "edit"
                ? "edit"
                : item.parent_id
                  ? "continue"
                  : "initial";
            return (
              <li
                key={item.id}
                className="version-node"
                data-active={isActive ? "true" : undefined}
                data-last={index === versions.length - 1 ? "true" : undefined}
              >
                <span className="version-rail" aria-hidden="true">
                  <span className="version-dot" />
                </span>
                <div className="version-node-card">
                  <button
                    type="button"
                    className="version-node-select"
                    disabled={saving}
                    onClick={() => onSelect(item.id)}
                  >
                    <div className="version-node-head">
                      <span className="version-tag">v{item.version}</span>
                      <span className="version-kind-pill" data-kind={kindKey}>
                        {versionKindLabel(item)}
                      </span>
                      {parentVersion !== undefined &&
                        parentVersion !== item.version - 1 && (
                          <span className="version-parent">
                            自 v{parentVersion}
                          </span>
                        )}
                      {isActive && (
                        <span className="version-current-pill">当前</span>
                      )}
                      {timeLabel && (
                        <time className="version-time">{timeLabel}</time>
                      )}
                    </div>
                    {stats.length > 0 && (
                      <div className="version-stats">{stats.join(" · ")}</div>
                    )}
                    {item.request_summary && (
                      <div className="version-summary">
                        {item.request_summary}
                      </div>
                    )}
                  </button>
                  {isActive && onContinue && (
                    <button
                      type="button"
                      className="version-continue-btn"
                      disabled={saving}
                      onClick={onContinue}
                    >
                      继续填写
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
