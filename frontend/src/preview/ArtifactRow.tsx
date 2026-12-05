import { ArrowDown } from "lucide-react";
import type { Artifact } from "../api";
import { DocBadge } from "../library/documentLabels";
import { supportsArtifactEditing } from "./useArtifactEditing";

export function ArtifactRow({
  artifact,
  onPreview,
  onContinue,
}: {
  artifact: Artifact;
  onPreview: (showMissing?: boolean) => void;
  onContinue: () => void;
}) {
  const fields = artifact.report.patches ?? artifact.report.fields ?? [];
  const count = artifact.report.field_count ?? fields.length;
  const operationsCount =
    artifact.report.operation_count ?? artifact.report.operations?.length ?? 0;
  const sourceCount =
    artifact.report.source_count ??
    new Set(
      fields.flatMap((field) =>
        field.sources.map((source) => source.document_id),
      ),
    ).size;
  const missing = artifact.report.missing?.length || 0;
  const notices = artifact.report.notices?.length || 0;

  let summary = "查看";
  if (operationsCount > 0) {
    summary = `${operationsCount} 处修改`;
  } else if (count && artifact.report.kind === "extraction") {
    summary = `${count} 项字段`;
  } else if (count > 0) {
    summary = `${count} 项${sourceCount ? ` · ${sourceCount} 份来源` : ""}`;
  }
  if (missing) summary += ` · 待补项 ${missing}`;
  if (artifact.report.partial) summary = `部分生成 · ${summary}`;
  const fillDirectly = !!missing && supportsArtifactEditing(artifact.name);

  return (
    <div className="artifact">
      <button className="artifact-main" onClick={() => onPreview()}>
        <DocBadge name={artifact.name} size="md" />
        <span>
          <strong title={artifact.name}>{artifact.name}</strong>
          <small>{summary}</small>
        </span>
      </button>
      {(missing > 0 || notices > 0) && (
        <button
          className="artifact-continue"
          onClick={() => (fillDirectly ? onPreview(true) : onContinue())}
        >
          {fillDirectly ? "补填待补项" : missing ? "补全信息" : "查看提示"}
        </button>
      )}
      <a
        className="icon-button"
        href={artifact.download_url}
        aria-label={`下载 ${artifact.name}`}
      >
        <ArrowDown size="var(--icon-md)" />
      </a>
    </div>
  );
}
