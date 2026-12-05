import { useState, type FormEvent } from "react";
import type { Artifact, Doc } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

export type Supplement = Pick<Artifact, "name" | "report">;
const initialText = (artifact: Supplement) =>
  (artifact.report.missing || []).map((field) => `${field}：`).join("\n");

export function useSupplement(
  scope: WorkspaceScope,
  docs: Doc[],
  refresh: () => Promise<void>,
  onSaved: (draft: string, templateId?: string) => void,
) {
  const [supplement, setSupplement] = useState<Supplement | null>(null);
  const [supplementText, setSupplementText] = useState("");
  const [supplementError, setSupplementError] = useState("");
  const [supplementSaving, setSupplementSaving] = useState(false);

  function continueArtifact(artifact: Supplement) {
    setSupplement(artifact);
    setSupplementText(initialText(artifact));
    setSupplementError("");
  }

  function cancelSupplement() {
    setSupplement(null);
  }

  async function saveSupplement(event: FormEvent) {
    event.preventDefault();
    if (
      !supplement ||
      !supplementText.trim() ||
      supplementSaving ||
      scope.signal.aborted
    )
      return;
    if (supplementText.trim() === initialText(supplement).trim()) {
      setSupplementError("请填写至少一项");
      return;
    }
    setSupplementSaving(true);
    setSupplementError("");
    try {
      const stem = `${supplement.name.replace(/\.[^.]+$/, "")} · 补充资料`;
      const revision =
        docs.filter((doc) => doc.name.startsWith(stem)).length + 1;
      const name = `${stem} ${revision}.md`;
      const body = new FormData();
      body.append(
        "file",
        new File([supplementText], name, { type: "text/markdown" }),
      );
      body.append("role", "source");
      await workspaceRequest<Doc>(scope, "/documents", {
        method: "POST",
        body,
      });
      await refresh();
      if (scope.signal.aborted) return;
      setSupplement(null);
      onSaved(
        `用刚补充的《${name}》继续把《${supplement.name}》填完。`,
        docs.find(
          (doc) =>
            doc.id === supplement.report.template_id && doc.role === "template",
        )?.id,
      );
    } catch (error) {
      if (!scope.signal.aborted) {
        setSupplementError(error instanceof Error ? error.message : "保存失败");
      }
    } finally {
      if (!scope.signal.aborted) setSupplementSaving(false);
    }
  }

  return {
    supplement,
    supplementText,
    supplementError,
    supplementSaving,
    setSupplementText,
    continueArtifact,
    cancelSupplement,
    saveSupplement,
  };
}
