import { Check, ChevronRight, PanelRightClose, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { Artifact, AnnotationItem, Doc } from "../api";
import { DocIcon } from "../library/documentLabels";
import { InspectorFrame } from "./InspectorFrame";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import { ArtifactRow } from "./ArtifactRow";
import { InspectorArtifact } from "./InspectorArtifact";
import type { ArtifactDrafts } from "./useArtifactEditing";
import type { ArtifactReview } from "./useArtifactReview";
import type { OpenPreview, Target } from "./usePreview";

export type InspectorTab = "sources" | "outputs";

type InspectorProps = {
  scope: WorkspaceScope;
  docked: boolean;
  expanded: boolean;
  setExpanded: (expanded: boolean | ((prev: boolean) => boolean)) => void;
  customWidth: number | null;
  onResize: (width: number | null) => void;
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
  artifactDrafts: ArtifactDrafts;
  continueArtifact: (artifact: Artifact) => void;
  onRunAnnotations?: (items: AnnotationItem[], target: Target, targetName: string) => void;
};

export function Inspector({
  scope,
  docked,
  expanded,
  setExpanded,
  customWidth,
  onResize,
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
  artifactDrafts,
  setInspector,
  continueArtifact,
  onRunAnnotations,
}: InspectorProps) {
  const [history, setHistory] = useState<Target[]>([]);
  useEffect(() => {
    if (!artifactTarget) setHistory([]);
  }, [artifactTarget]);

  const activeArtifact = outputs.find(
    (output) =>
      output.id === artifactTarget?.id ||
      output.versions?.some((version) => version.id === artifactTarget?.id),
  );

  function openTargetInInspector(next: Target, pushCurrent = true) {
    if (pushCurrent && artifactTarget) {
      setHistory((prev) => [...prev, artifactTarget]);
    }
    setArtifactTarget(next);
  }

  if (artifactTarget) {
    return (
      <InspectorArtifact
        key={`${artifactTarget.kind}-${artifactTarget.id}-${artifactTarget.address ?? ""}-${artifactTarget.slot_index ?? ""}`}
        scope={scope}
        docked={docked}
        expanded={expanded}
        customWidth={customWidth}
        onResize={onResize}
        target={artifactTarget}
        artifactName={activeArtifact?.name}
        docs={docs}
        hasBack={history.length > 0}
        artifactReview={artifactReview}
        artifactDrafts={artifactDrafts}
        onBack={() => {
          if (history.length > 0) {
            const prev = history[history.length - 1];
            setHistory((list) => list.slice(0, -1));
            setArtifactTarget(prev);
            return;
          }
          setExpanded(false);
          setArtifactTarget(null);
        }}
        onClose={() => {
          setExpanded(false);
          setHistory([]);
          setInspector(false);
        }}
        onToggleExpand={() => {
          if (docked) {
            setExpanded((value) => !value);
          } else {
            openPreview(artifactTarget, "inspector");
          }
        }}
        onOpenTarget={(next) => openTargetInInspector(next, true)}
        onRunAnnotations={onRunAnnotations}
        onOpenSource={(source, current) => {
          setHistory((prev) => [...prev, current]);
          setArtifactTarget({
            kind: "document",
            id: source.document_id,
            address: source.address,
          });
        }}
      />
    );
  }

  return (
    <InspectorFrame
      docked={docked}
      customWidth={customWidth}
      onResize={onResize}
      onClose={() => setInspector(false)}
      label="资料与结果"
    >
      <div className="inspector-header">
        <h2>资料与结果</h2>
        <button
          className="icon-button"
          aria-label="关闭面板"
          onClick={() => setInspector(false)}
        >
          {docked ? (
            <PanelRightClose className="icon-md" />
          ) : (
            <X className="icon-md" />
          )}
        </button>
      </div>
      <div className="inspector-tabs" role="group" aria-label="资料与结果视图">
        <button
          aria-pressed={inspectorTab === "sources"}
          onClick={() => setInspectorTab("sources")}
        >
          资料 <span>{sources.length + templates.length}</span>
        </button>
        <button
          aria-pressed={inspectorTab === "outputs"}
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
                      setArtifactTarget({ kind: "document", id: doc.id })
                    }
                  >
                    <span className="file-symbol">
                      <DocIcon name={doc.name} />
                    </span>
                    <span title={doc.name}>{doc.name}</span>
                    {templateId === doc.id ? (
                      <Check className="icon-sm" />
                    ) : (
                      <ChevronRight className="icon-sm" />
                    )}
                  </button>
                ))}
              </>
            )}
            <div className="section-caption">个人资料</div>
            {sources.map((doc) => (
              <button
                key={doc.id}
                className="inspector-file"
                onClick={() => setArtifactTarget({ kind: "document", id: doc.id })}
              >
                <span className="file-symbol">
                  <DocIcon name={doc.name} />
                </span>
                <span title={doc.name}>{doc.name}</span>
                <ChevronRight className="icon-sm" />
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
              onPreview={(showMissing) => {
                setArtifactTarget({
                  kind: "artifact",
                  id: a.id,
                  showMissing,
                });
              }}
            />
          ))
        ) : (
          <p className="panel-empty">暂无生成文件</p>
        )}
      </div>
    </InspectorFrame>
  );
}
