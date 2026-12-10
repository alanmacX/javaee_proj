import type { Artifact } from "../api";
import { DocBadge } from "../library/documentLabels";
import { supportsArtifactEditing } from "./useArtifactEditing";
import {
  ArtifactDownloadButton,
  useArtifactDownloads,
} from "./ArtifactDownloads";

export function ArtifactRow({
  artifact,
  onPreview,
  onContinue,
}: {
  artifact: Artifact;
  onPreview: (showMissing?: boolean) => void;
  onContinue: () => void;
}) {
  const downloads = useArtifactDownloads();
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
  const placeholders = artifact.report.remaining_placeholder_count ?? 0;
  const notices = artifact.report.notices?.length || 0;

  let summary = "查看";
  if (operationsCount > 0) {
    summary = `${operationsCount} 处修改`;
  } else if (count && artifact.report.kind === "extraction") {
    summary = `${count} 项字段`;
  } else if (count > 0) {
    summary = `${count} 项${sourceCount ? ` · ${sourceCount} 份来源` : ""}`;
  }
  if (placeholders) summary += ` · 仍有 ${placeholders} 处占位符`;
  else if (missing) summary += ` · 待补项 ${missing}`;
  if (artifact.report.resolved_this_run?.length)
    summary += ` · 本轮已解决 ${artifact.report.resolved_this_run.length} 项`;
  if (artifact.report.kind === "document_edit" || artifact.report.kind === "template_fill")
    summary += " · 查看版本记录";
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
      {(missing > 0 || placeholders > 0 || notices > 0) && (
        <button
          className="artifact-continue"
          onClick={() =>
            placeholders && !missing
              ? downloads.request(artifact, true)
              : fillDirectly
                ? onPreview(true)
                : onContinue()
          }
        >
          {placeholders && !missing
            ? "检查待填内容"
            : fillDirectly
              ? "补填待补项"
              : missing
                ? "补全信息"
                : "查看提示"}
        </button>
      )}
      <ArtifactDownloadButton
        id={artifact.id}
        name={artifact.name}
        iconOnly
        className="icon-button"
      />
    </div>
  );
}
