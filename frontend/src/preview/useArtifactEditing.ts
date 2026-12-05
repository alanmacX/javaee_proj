import { useEffect, useRef, useState } from "react";
import {
  json,
  type Artifact,
  type ArtifactGridCell,
  type ArtifactValue,
  type ArtifactVersion,
} from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";
import { usePreviewContent, type Target } from "./usePreview";

type Draft = {
  edits: ReadonlyMap<string, ArtifactValue>;
  resolved: ReadonlySet<string>;
};
const emptyDraft: Draft = { edits: new Map(), resolved: new Set() };

export function artifactEditKey(
  cell: Pick<ArtifactGridCell, "address" | "placeholder">,
) {
  return cell.placeholder
    ? `${cell.address}\u0000${cell.placeholder}`
    : (cell.address ?? "");
}

export function supportsArtifactEditing(name: string) {
  return /\.(xlsx|docx)$/i.test(name);
}

export function useArtifactDrafts(onSaved: (artifact: Artifact) => void) {
  const [drafts, setDrafts] = useState<ReadonlyMap<string, Draft>>(new Map());

  function update(id: string, change: (previous: Draft) => Draft) {
    setDrafts((current) => {
      const next = new Map(current);
      const draft = change(current.get(id) ?? emptyDraft);
      if (draft.edits.size || draft.resolved.size) next.set(id, draft);
      else next.delete(id);
      return next;
    });
  }

  return { drafts, update, onSaved };
}

export type ArtifactDrafts = ReturnType<typeof useArtifactDrafts>;

export function useArtifactEditing(
  scope: WorkspaceScope,
  initialTarget: Target,
  offset: number | null,
  store: ArtifactDrafts,
) {
  const [selection, setSelection] = useState<{
    target: Target;
    versions: ArtifactVersion[];
  }>();
  const target = selection?.target ?? initialTarget;
  const { preview, previewError, loading } = usePreviewContent(
    scope,
    target,
    offset,
  );
  const versions = preview?.versions ?? selection?.versions ?? [];
  const version = versions.find(({ id }) => id === target.id);
  const latestId = versions.reduce(
    (latest, item) =>
      !latest || item.version > latest.version ? item : latest,
    undefined as ArtifactVersion | undefined,
  )?.id;
  const canEdit =
    target.kind === "artifact" &&
    !!preview &&
    supportsArtifactEditing(preview.name) &&
    (!latestId || latestId === target.id);
  const draft = store.drafts.get(target.id) ?? emptyDraft;
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  function selectVersion(id: string, nextVersions = versions) {
    if (id === target.id) return;
    setError("");
    setSelection({
      target: { ...target, kind: "artifact", id },
      versions: nextVersions,
    });
  }

  function stage(
    cell: ArtifactGridCell,
    value: ArtifactValue,
    missing?: string,
  ) {
    if (!canEdit || saving || !cell.address || !cell.editable) return;
    const address = cell.address;
    const key = artifactEditKey(cell);
    setError("");
    store.update(target.id, (previous) => {
      const edits = new Map(previous.edits);
      const resolved = new Set(previous.resolved);
      if (value === (cell.edit_value ?? cell.value)) edits.delete(key);
      else edits.set(key, value);
      if (missing) resolved.add(missing);
      if (typeof value === "string" && !value.trim()) {
        for (const [item, targetAddress] of Object.entries(
          preview?.missing_addresses ?? {},
        )) {
          if (targetAddress === address) resolved.delete(item);
        }
      }
      return { edits, resolved };
    });
  }

  function resolve(item: string, resolved: boolean) {
    if (!canEdit || saving) return;
    setError("");
    store.update(target.id, (previous) => {
      const next = new Set(previous.resolved);
      if (resolved) next.add(item);
      else next.delete(item);
      return { ...previous, resolved: next };
    });
  }

  function discard() {
    setError("");
    store.update(target.id, () => emptyDraft);
  }

  async function save() {
    if (
      !canEdit ||
      request.current ||
      (!draft.edits.size && !draft.resolved.size) ||
      scope.signal.aborted
    ) {
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setSaving(true);
    setError("");
    const current = () => !controller.signal.aborted && !scope.signal.aborted;
    try {
      const artifact = await workspaceRequest<Artifact>(
        scope,
        `/artifacts/${target.id}/edit`,
        {
          ...json("POST", {
            edits: [...draft.edits].map(([key, value]) => {
              const [address, placeholder] = key.split("\u0000");
              return {
                address,
                value,
                ...(placeholder ? { placeholder } : {}),
              };
            }),
            resolved_missing: [...draft.resolved],
          }),
          signal: controller.signal,
        },
      );
      if (!current()) return;
      discard();
      selectVersion(artifact.id, artifact.versions);
      store.onSaved(artifact);
    } catch (reason) {
      if (current())
        setError(reason instanceof Error ? reason.message : "无法保存新版本");
    } finally {
      request.current = null;
      if (current()) setSaving(false);
    }
  }

  return {
    target,
    preview,
    previewError,
    loading,
    versions,
    version,
    selectVersion,
    edit: canEdit
      ? { draft, saving, error, stage, resolve, discard, save }
      : undefined,
    saving,
  };
}

export type ArtifactEditing = NonNullable<
  ReturnType<typeof useArtifactEditing>["edit"]
>;
