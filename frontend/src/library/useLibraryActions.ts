import { useRef, useState } from "react";
import type { Doc, SeedResult } from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";

type Options = {
  scope: WorkspaceScope;
  refresh: () => Promise<void>;
  fail: (error: unknown) => void;
  setError: (error: string) => void;
  setNotice: (notice: string) => void;
  onTemplateUpload: (id: string) => void;
  onDefaultTemplate: (id: string) => void;
  onDeleteDocument: (id: string) => void;
};

export function useLibraryActions({
  scope,
  refresh,
  fail,
  setError,
  setNotice,
  onTemplateUpload,
  onDefaultTemplate,
  onDeleteDocument,
}: Options) {
  const [uploading, setUploading] = useState(false);
  const [seeding, setSeeding] = useState(false);
  const [deleting, setDeleting] = useState("");
  const sourceInput = useRef<HTMLInputElement>(null);
  const templateInput = useRef<HTMLInputElement>(null);
  const pickSource = () => sourceInput.current?.click();
  const pickTemplate = () => templateInput.current?.click();

  async function upload(files: FileList, role: "source" | "template") {
    if (scope.signal.aborted || uploading || !files.length) return;
    setUploading(true);
    setError("");
    let completed = 0;
    try {
      for (const file of Array.from(files)) {
        const body = new FormData();
        body.append("file", file);
        body.append("role", role);
        const doc = await workspaceRequest<Doc>(scope, "/documents", {
          method: "POST",
          body,
        });
        if (scope.signal.aborted) return;
        if (role === "template") onTemplateUpload(doc.id);
        completed++;
      }
      setNotice(
        `已添加 ${completed} 份${role === "template" ? "表格" : "资料"}`,
      );
    } catch (error) {
      fail(error);
    } finally {
      if (!scope.signal.aborted) await refresh().catch(fail);
      if (!scope.signal.aborted) {
        setUploading(false);
        if (sourceInput.current) sourceInput.current.value = "";
        if (templateInput.current) templateInput.current.value = "";
      }
    }
  }

  async function seedCampusSamples() {
    if (seeding || scope.signal.aborted) return;
    setSeeding(true);
    setError("");
    try {
      const result = await workspaceRequest<SeedResult>(scope, "/seed", {
        method: "POST",
      });
      await refresh();
      if (scope.signal.aborted) return;
      if (result.default_template_id)
        onDefaultTemplate(result.default_template_id);
      const total = result.added_sources + result.added_templates;
      setNotice(total ? "已导入示例资料" : "示例资料已存在");
    } catch (error) {
      fail(error);
    } finally {
      if (!scope.signal.aborted) setSeeding(false);
    }
  }

  async function deleteDocument(doc: Doc) {
    if (
      deleting ||
      scope.signal.aborted ||
      !window.confirm(`从资料库删除《${doc.name}》？`)
    )
      return;
    setDeleting(doc.id);
    setError("");
    try {
      await workspaceRequest(scope, `/documents/${doc.id}`, {
        method: "DELETE",
      });
      if (scope.signal.aborted) return;
      onDeleteDocument(doc.id);
      setNotice("已从资料库删除");
      await refresh();
    } catch (error) {
      fail(error);
    } finally {
      if (!scope.signal.aborted) setDeleting("");
    }
  }

  async function removeExtraction(id: string) {
    if (scope.signal.aborted) return;
    try {
      await workspaceRequest(scope, `/extractions/${id}`, { method: "DELETE" });
      await refresh();
    } catch (error) {
      fail(error);
    }
  }

  return {
    sourceInput,
    templateInput,
    pickSource,
    pickTemplate,
    upload,
    uploading,
    seeding,
    seedCampusSamples,
    deleting,
    deleteDocument,
    removeExtraction,
  };
}
