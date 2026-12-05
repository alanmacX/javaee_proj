import {
  ArrowLeft,
  Check,
  ChevronRight,
  Files,
  Maximize2,
  X,
} from "lucide-react";
import { useEffect, useRef } from "react";

import type { Artifact, Doc } from "../api";
import { DocIcon } from "../library/documentLabels";
import { Sheet } from "../Sheet";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { ArtifactRow } from "./ArtifactRow";
import { InspectorArtifact } from "./InspectorArtifact";
import type { ArtifactReview } from "./useArtifactReview";
import type { OpenPreview, Target } from "./usePreview";

export type InspectorTab = "sources" | "outputs";

type InspectorProps = {
  scope: WorkspaceScope;
  docs: Doc[];
  sources: Doc[];
  templates: Doc[];
  outputs: Artifact[];
  templateId: string;
  inspectorTab: InspectorTab;
  setInspectorTab: (tab: InspectorTab) => void;
  setInspector: (open: boolean) => void;
  openPreview: OpenPreview;
  artifactTarget: Target | null;
  setArtifactTarget: (target: Target | null) => void;
  artifactReview: ArtifactReview;
  continueArtifact: (artifact: Artifact) => void;
};

export function Inspector({
  scope,
  docs,
  sources,
  templates,
  outputs,
  templateId,
  inspectorTab,
  setInspectorTab,
  openPreview,
  artifactTarget,
  setArtifactTarget,
  artifactReview,
  setInspector,
  continueArtifact,
}: InspectorProps) {
  const activeArtifact = outputs.find(
    (output) => output.id === artifactTarget?.id,
  );
  const activeId = activeArtifact?.id;
  const backButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (activeId) backButton.current?.focus();
  }, [activeId]);

  if (activeArtifact && artifactTarget) {
    return (
      <Sheet kind="inspector" onDismiss={() => setInspector(false)}>
        <aside
          className="inspector inspector-preview"
          role="dialog"
          aria-modal="true"
          aria-label="生成文件预览"
        >
          <div className="inspector-header dialog-heading">
            <button
              ref={backButton}
              className="icon-button"
              aria-label="返回生成文件"
              onClick={() => setArtifactTarget(null)}
            >
              <ArrowLeft size="var(--icon-md)" />
            </button>
            <div>
              <h2 title={activeArtifact.name}>{activeArtifact.name}</h2>
            </div>
            <button
              className="icon-button"
              aria-label="展开预览"
              onClick={() => openPreview(artifactTarget, "inspector")}
            >
              <Maximize2 size="var(--icon-md)" />
            </button>
            <button
              className="icon-button"
              aria-label="关闭面板"
              onClick={() => setInspector(false)}
            >
              <X size="var(--icon-md)" />
            </button>
          </div>
          <InspectorArtifact
            key={activeArtifact.id}
            scope={scope}
            target={artifactTarget}
            docs={docs}
            artifactReview={artifactReview}
            onOpenSource={(source, address) => {
              setArtifactTarget({ ...artifactTarget, address });
              openPreview(
                {
                  kind: "document",
                  id: source.document_id,
                  address: source.address,
                },
                "inspector",
              );
            }}
          />
        </aside>
      </Sheet>
    );
  }

  return (
    <Sheet kind="inspector" onDismiss={() => setInspector(false)}>
      <aside
        className="inspector"
        role="dialog"
        aria-modal="true"
        aria-label="资料与结果"
      >
        <div className="inspector-header">
          <h2>资料与结果</h2>
          <button
            className="icon-button"
            aria-label="关闭面板"
            onClick={() => setInspector(false)}
          >
            <X size="var(--icon-md)" />
          </button>
        </div>
        <div className="inspector-tabs">
          <button
            className={inspectorTab === "sources" ? "active" : ""}
            onClick={() => setInspectorTab("sources")}
          >
            资料 <span>{sources.length + templates.length}</span>
          </button>
          <button
            className={inspectorTab === "outputs" ? "active" : ""}
            onClick={() => setInspectorTab("outputs")}
          >
            生成文件 <span>{outputs.length}</span>
          </button>
        </div>
        <div className="inspector-content">
          {inspectorTab === "sources" ? (
            <>
              {templates.length > 0 && (
                <>
                  <div className="section-caption">待填表格</div>
                  {templates.map((doc) => (
                    <button
                      key={doc.id}
                      className={`inspector-file ${templateId === doc.id ? "chosen" : ""}`}
                      onClick={() =>
                        openPreview({ kind: "document", id: doc.id })
                      }
                    >
                      <span className="file-symbol">
                        <DocIcon name={doc.name} />
                      </span>
                      <span>{doc.name}</span>
                      {templateId === doc.id && <Check size="var(--icon-sm)" />}
                    </button>
                  ))}
                </>
              )}
              <div className="section-caption">个人资料</div>
              {sources.map((doc) => (
                <button
                  key={doc.id}
                  className="inspector-file"
                  onClick={() => openPreview({ kind: "document", id: doc.id })}
                >
                  <span className="file-symbol">
                    <DocIcon name={doc.name} />
                  </span>
                  <span>{doc.name}</span>
                  <ChevronRight size="var(--icon-sm)" />
                </button>
              ))}
              {!sources.length && <p className="panel-empty">暂无资料</p>}
            </>
          ) : outputs.length ? (
            outputs.map((a) => (
              <ArtifactRow
                key={a.id}
                artifact={a}
                onContinue={() => continueArtifact(a)}
                onPreview={() => {
                  const target: Target = { kind: "artifact", id: a.id };
                  if (/\.(xlsx|docx)$/i.test(a.name)) setArtifactTarget(target);
                  else openPreview(target);
                }}
              />
            ))
          ) : (
            <div className="panel-empty">
              <Files size="var(--icon-xl)" strokeWidth="var(--icon-stroke)" />
              <p>暂无生成文件</p>
            </div>
          )}
        </div>
      </aside>
    </Sheet>
  );
}
