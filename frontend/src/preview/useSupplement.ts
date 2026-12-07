import { useRef, useState, type FormEvent } from "react";
import type { Artifact, Conversation, Doc } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

export type Supplement = Pick<Artifact, "id" | "name" | "report"> & {
  conversation_id?: string | null;
};
const initialText = (artifact: Supplement) =>
  (artifact.report.missing || []).map((field) => `${field}：`).join("\n");

export function useSupplement(
  scope: WorkspaceScope,
  docs: Doc[],
  refresh: () => Promise<void>,
  onSaved: (
    draft: string,
    artifact: Supplement,
    conversation: Conversation,
    document: Doc,
    templateId?: string,
  ) => void,
) {
  const [supplement, setSupplement] = useState<Supplement | null>(null);
  const [supplementText, setSupplementText] = useState("");
  const [supplementError, setSupplementError] = useState("");
  const [supplementSaving, setSupplementSaving] = useState(false);
  const upload = useRef<{
    text: string;
    operationId: string;
    name: string;
  } | null>(null);

  function continueArtifact(artifact: Supplement) {
    setSupplement(artifact);
    setSupplementText(initialText(artifact));
    setSupplementError("");
    upload.current = null;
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
      // Resolve against current server state before creating a supplementary document.
      // This also creates a derived conversation for outputs made by a standalone task.
      const conversation = await workspaceRequest<Conversation>(
        scope,
        `/artifacts/${supplement.id}/conversation`,
        { method: "POST" },
      );
      if (scope.signal.aborted) return;
      const stem = `${supplement.name.replace(/\.[^.]+$/, "")} · 补充资料`;
      const revision =
        docs.filter((doc) => doc.name.startsWith(stem)).length + 1;
      const name = `${stem} ${revision}.md`;
      if (upload.current?.text !== supplementText) {
        upload.current = {
          text: supplementText,
          operationId: crypto.randomUUID(),
          name,
        };
      }
      const attempt = upload.current;
      const body = new FormData();
      body.append(
        "file",
        new File([supplementText], attempt.name, { type: "text/markdown" }),
      );
      body.append("role", "source");
      body.append("operation_id", attempt.operationId);
      const document = await workspaceRequest<Doc>(scope, "/documents", {
        method: "POST",
        body,
      });
      await refresh();
      if (scope.signal.aborted) return;
      onSaved(
        `用刚补充的《${attempt.name}》继续把《${supplement.name}》填完。`,
        { ...supplement, conversation_id: conversation.id },
        conversation,
        document,
        docs.find(
          (doc) =>
            doc.id === supplement.report.template_id && doc.role === "template",
        )?.id,
      );
      setSupplement(null);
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
