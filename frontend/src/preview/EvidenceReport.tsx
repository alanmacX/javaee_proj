import { Check, ChevronRight, Download, FileText } from "lucide-react";
import type { Artifact, Doc } from "../api";
import { addressLabel, dataTypeNames, DocBadge } from "../library/documentLabels";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { InstructionCitation } from "./InstructionCitation";
import type { Supplement } from "./useSupplement";
import type { OpenPreview, Target } from "./usePreview";

export function EvidenceReport({
  scope,
  report,
  name,
  target,
  docs,
  openPreview,
  continueArtifact,
  onFillMissing,
}: {
  scope: WorkspaceScope;
  report: Artifact["report"];
  name: string;
  target: Target;
  docs: Doc[];
  openPreview: OpenPreview;
  continueArtifact?: (artifact: Supplement) => void;
  onFillMissing?: () => void;
}) {
  const patches = report.patches ?? report.fields ?? [];
  const docMap = new Map(docs.map((d) => [d.id, d]));
  const referencedDocs: Doc[] = [];
  const seenDocIds = new Set<string>();
  for (const patch of patches) {
    for (const source of patch.sources) {
      if (source.document_id === "task_input" || seenDocIds.has(source.document_id)) continue;
      const found = docMap.get(source.document_id);
      if (found) {
        seenDocIds.add(found.id);
        referencedDocs.push(found);
      }
    }
  }
  const fallbackId = report.template_id ?? report.document_id;
  if (!referencedDocs.length && fallbackId) {
    const found = docMap.get(fallbackId);
    if (found) referencedDocs.push(found);
  }
  const currentResolutionKeys = new Set(
    (report.resolved_this_run ?? []).map((item) =>
      JSON.stringify([item.task_id, item.description, item.targets]),
    ),
  );
  const previousResolutions = (report.resolved_history ?? []).filter(
    (item) =>
      !currentResolutionKeys.has(
        JSON.stringify([item.task_id, item.description, item.targets]),
      ),
  );
  if (
    !patches.length &&
    !referencedDocs.length &&
    !report.operations?.length &&
    !report.missing?.length &&
    !report.partial &&
    !report.notices?.length &&
    !report.resolved_this_run?.length &&
    !report.resolved_history?.length &&
    !report.notices_history?.length
  ) {
    return <p className="panel-empty">暂无填写依据</p>;
  }

  return (
    <div className="evidence-report">
      {report.partial && (
        <p className="inline-error" role="status">
          {report.partial_reason ||
            "任务未完成，已生成文件保留；继续处理前请核对内容"}
        </p>
      )}
      {referencedDocs.length > 0 && (
        <div className="evidence-files" aria-label="参考文件">
          <div className="evidence-files-label">参考文件</div>
          {referencedDocs.map((doc) => (
            <div className="evidence-file-row" key={doc.id}>
              <button
                type="button"
                className="evidence-file-main"
                onClick={() => openPreview({ kind: "document", id: doc.id }, target)}
              >
                <DocBadge name={doc.name} size="sm" />
                <span title={doc.name}>{doc.name}</span>
              </button>
              <a
                className="icon-button"
                href={`${scope.base}/documents/${encodeURIComponent(doc.id)}/download`}
                aria-label={`下载 ${doc.name}`}
                title="下载原件"
              >
                <Download className="icon-sm" />
              </a>
            </div>
          ))}
        </div>
      )}
      {!!report.operations?.length && (
        <div className="operation-list">
          {report.operations.map((op, idx) => (
            <div className="operation-item" key={idx}>
              <Check className="icon-sm" />
              <span>{op}</span>
            </div>
          ))}
        </div>
      )}
      {patches.map((patch, i) => (
        <div className="evidence-row" key={i}>
          <div className="evidence-head">
            <code>
              {patch.record_group
                ? `${patch.record_group} · ${addressLabel(patch.address)}`
                : addressLabel(patch.address)}
            </code>
            {patch.data_type && (
              <span className="type-pill">
                {dataTypeNames[patch.data_type] || patch.data_type}
              </span>
            )}
            {patch.source && <span className="type-pill">{patch.source}</span>}
          </div>
          <p>{String(patch.value)}</p>
          {patch.explanation && <small>{patch.explanation}</small>}
          {patch.sources.map((source, si) =>
            source.document_id === "task_input" ? (
              <InstructionCitation
                key={`${si}-${source.source_task_id ?? "legacy"}`}
                source={source}
                scope={scope}
              />
            ) : (
              <button
                key={si}
                className="citation"
                onClick={() =>
                  openPreview(
                    {
                      kind: "document",
                      id: source.document_id,
                      address: source.address,
                    },
                    target,
                  )
                }
              >
                <FileText className="icon-sm" />
                <span>
                  {docs.find((d) => d.id === source.document_id)?.name ||
                    "资料"}
                  <q>{source.quote}</q>
                </span>
                <ChevronRight className="icon-sm" />
              </button>
            ),
          )}
        </div>
      ))}
      {!!report.resolved_this_run?.length && (
        <section className="resolved-fields" aria-label="本轮已解决">
          <h3>本轮已解决</h3>
          {report.resolved_this_run.map((item, index) => (
            <div
              className="resolution-item"
              key={`${item.description}-${index}`}
            >
              <p>
                <Check className="icon-sm" />
                {item.description}
              </p>
              <div className="activity-references">
                {item.targets.map((location, offset) => (
                  <button
                    className="activity-reference"
                    type="button"
                    key={`${location.address}-${offset}`}
                    onClick={() =>
                      openPreview({
                        ...target,
                        address: location.address,
                        slot_index: location.slot_index,
                      })
                    }
                  >
                    查看结果 · {addressLabel(location.address)}
                  </button>
                ))}
                {item.sources?.map((source, offset) =>
                  source.document_id === "task_input" ? (
                    <InstructionCitation
                      key={`source-${offset}`}
                      source={{ ...source, quote: "" }}
                      scope={scope}
                    />
                  ) : (
                    <button
                      className="activity-reference"
                      type="button"
                      key={`source-${offset}`}
                      onClick={() =>
                        openPreview(
                          {
                            kind: "document",
                            id: source.document_id,
                            address: source.address,
                          },
                          target,
                        )
                      }
                    >
                      查看依据 · {addressLabel(source.address)}
                    </button>
                  ),
                )}
              </div>
            </div>
          ))}
        </section>
      )}
      {!!report.missing?.length && (
        <div className="missing-fields">
          <div className="desk-heading">
            <h3>待补项</h3>
            {onFillMissing ? (
              <button onClick={onFillMissing}>补填</button>
            ) : (
              continueArtifact && (
                <button
                  onClick={() =>
                    continueArtifact({
                      id: target.id,
                      name,
                      report,
                      conversation_id: target.conversation_id,
                    })
                  }
                >
                  补全信息
                </button>
              )
            )}
          </div>
          {report.missing.map((m) => (
            <p key={m}>{m}</p>
          ))}
        </div>
      )}
      {!!report.notices?.length && (
        <section className="missing-fields" aria-label="当前仍需留意">
          <h3>当前仍需留意</h3>
          {report.notices.map((notice) => (
            <p key={notice}>{notice}</p>
          ))}
        </section>
      )}
      {!!(report.notices_history?.length || previousResolutions.length) && (
        <details className="report-history">
          <summary>历史说明</summary>
          {!!report.notices_history?.length && (
            <section>
              <h4>历史提醒</h4>
              {report.notices_history.map((item, index) => (
                <p key={`${item.notice}-${index}`}>{item.notice}</p>
              ))}
            </section>
          )}
          {!!previousResolutions.length && (
            <section>
              <h4>此前已解决</h4>
              {previousResolutions.map((item, index) => (
                <p key={`${item.description}-${index}`}>{item.description}</p>
              ))}
            </section>
          )}
        </details>
      )}
    </div>
  );
}
