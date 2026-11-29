import { Check, ChevronRight, Files, X } from "lucide-react";

import type { Artifact, Doc } from "../api";
import { DocIcon } from "../library/documentLabels";
import { Sheet } from "../Sheet";
import { ArtifactRow } from "./ArtifactRow";
import type { OpenPreview } from "./usePreview";

export type InspectorTab = "sources" | "outputs";

type InspectorProps = {
  sources: Doc[];
  templates: Doc[];
  outputs: Artifact[];
  templateId: string;
  inspectorTab: InspectorTab;
  setInspectorTab: (tab: InspectorTab) => void;
  setInspector: (open: boolean) => void;
  openPreview: OpenPreview;
  continueArtifact: (artifact: Artifact) => void;
};

export function Inspector({
  sources,
  templates,
  outputs,
  templateId,
  inspectorTab,
  setInspectorTab,
  openPreview,
  setInspector,
  continueArtifact,
}: InspectorProps) {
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
                onPreview={() => openPreview({ kind: "artifact", id: a.id })}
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
