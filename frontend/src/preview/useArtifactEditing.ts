import { useCallback, useEffect, useRef, useState } from "react";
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
export type PendingArtifactEditor = {
  commit: () => boolean;
  dirty: () => boolean;
  focus: () => void;
};

export function artifactEditKey(
  cell: Pick<ArtifactGridCell, "address" | "placeholder" | "slot_index">,
) {
  return cell.slot_index !== undefined
    ? `${cell.address}\u0000${JSON.stringify({ slot_index: cell.slot_index })}`
    : cell.placeholder
      ? `${cell.address}\u0000${JSON.stringify({ placeholder: cell.placeholder })}`
      : (cell.address ?? "");
}

export function sameArtifactSlot(
  left: { placeholder?: string; slot_index?: number },
  right: { placeholder?: string; slot_index?: number },
) {
  return left.slot_index !== undefined && right.slot_index !== undefined
    ? left.slot_index === right.slot_index
    : left.placeholder === right.placeholder;
}

export function artifactSlotLabel(slot: {
  placeholder?: string;
  slot_index?: number;
}) {
  return slot.slot_index !== undefined &&
    (!slot.placeholder || /^[_\s]+$/.test(slot.placeholder))
    ? `第 ${slot.slot_index + 1} 空`
    : slot.placeholder || "填入值";
}

export function supportsArtifactEditing(name: string) {
  return /\.(xlsx|docx)$/i.test(name);
}

export function useArtifactDrafts(
  scope: WorkspaceScope,
  onSaved: (artifact: Artifact) => void,
) {
  const [drafts, setDrafts] = useState<ReadonlyMap<string, Draft>>(new Map());
  const currentDrafts = useRef(drafts);
  const editors = useRef(new Map<string, Map<symbol, PendingArtifactEditor>>());
  const [, refreshEditors] = useState(0);
  const notifyEditorChange = useCallback(() => {
    if (!scope.signal.aborted) refreshEditors((revision) => revision + 1);
  }, [scope]);
  const registerEditor = useCallback(
    (id: string, editor: PendingArtifactEditor) => {
      const token = Symbol();
      const group =
        editors.current.get(id) ?? new Map<symbol, PendingArtifactEditor>();
      group.set(token, editor);
      editors.current.set(id, group);
      notifyEditorChange();
      return () => {
        group.delete(token);
        if (!group.size) editors.current.delete(id);
        notifyEditorChange();
      };
    },
    [notifyEditorChange],
  );
  const commitEditors = useCallback((id: string) => {
    for (const editor of [...(editors.current.get(id)?.values() ?? [])]) {
      if (!editor.commit()) {
        editor.focus();
        return false;
      }
    }
    return true;
  }, []);
  const [writingIds, setSavingIds] = useState<ReadonlySet<string>>(new Set());
  const [heldIds, setHeldIds] = useState<ReadonlySet<string>>(new Set());
  const locks = useRef(new Map<string, number>());
  const publish = useRef(onSaved);
  publish.current = onSaved;
  const [errors, setErrors] = useState<ReadonlyMap<string, string>>(new Map());
  const requests = useRef(
    new Map<
      string,
      { controller: AbortController; promise: Promise<Artifact | undefined> }
    >(),
  );
  useEffect(
    () => () =>
      requests.current.forEach(({ controller }) => controller.abort()),
    [],
  );

  function update(id: string, change: (previous: Draft) => Draft) {
    if (requests.current.has(id) || locks.current.has(id)) return;
    const next = new Map(currentDrafts.current);
    const draft = change(next.get(id) ?? emptyDraft);
    if (draft.edits.size || draft.resolved.size) next.set(id, draft);
    else next.delete(id);
    currentDrafts.current = next;
    setDrafts(next);
  }

  function clearError(id: string) {
    setErrors((old) => {
      const next = new Map(old);
      next.delete(id);
      return next;
    });
  }
  function hold(id: string) {
    locks.current.set(id, (locks.current.get(id) ?? 0) + 1);
    setHeldIds(new Set(locks.current.keys()));
    return () => {
      const count = (locks.current.get(id) ?? 1) - 1;
      if (count) locks.current.set(id, count);
      else locks.current.delete(id);
      if (!scope.signal.aborted) setHeldIds(new Set(locks.current.keys()));
    };
  }
  function hasDraft(id: string) {
    const draft = currentDrafts.current.get(id);
    return (
      !!(draft?.edits.size || draft?.resolved.size) ||
      [...(editors.current.get(id)?.values() ?? [])].some((editor) =>
        editor.dirty(),
      )
    );
  }
  function save(id: string): Promise<Artifact | undefined> {
    const pending = requests.current.get(id);
    if (pending) return pending.promise;
    if (!commitEditors(id))
      return Promise.reject(new Error("请先修正正在编辑的内容"));
    const draft = currentDrafts.current.get(id);
    if (!draft || !hasDraft(id) || scope.signal.aborted)
      return Promise.resolve(undefined);
    const controller = new AbortController();
    clearError(id);
    setSavingIds((old) => new Set([...old, id]));
    const promise = (async () => {
      try {
        const artifact = await workspaceRequest<Artifact>(
          scope,
          `/artifacts/${id}/edit`,
          {
            ...json("POST", {
              edits: [...draft.edits].map(([key, value]) => {
                const [address, identity] = key.split("\u0000");
                return {
                  address,
                  value,
                  ...(identity ? JSON.parse(identity) : {}),
                };
              }),
              resolved_missing: [...draft.resolved],
            }),
            signal: controller.signal,
          },
        );
        if (controller.signal.aborted || scope.signal.aborted)
          throw new DOMException("Aborted", "AbortError");
        const next = new Map(currentDrafts.current);
        next.delete(id);
        currentDrafts.current = next;
        setDrafts(next);
        publish.current(artifact);
        return artifact;
      } catch (reason) {
        if (!controller.signal.aborted && !scope.signal.aborted)
          setErrors((old) =>
            new Map(old).set(
              id,
              reason instanceof Error ? reason.message : "无法保存新版本",
            ),
          );
        throw reason;
      } finally {
        requests.current.delete(id);
        if (!scope.signal.aborted)
          setSavingIds((old) => {
            const next = new Set(old);
            next.delete(id);
            return next;
          });
      }
    })();
    requests.current.set(id, { controller, promise });
    return promise;
  }
  return {
    drafts,
    update,
    onSaved,
    save,
    hasDraft,
    savingIds: new Set([...writingIds, ...heldIds]),
    errors,
    clearError,
    hold,
    registerEditor,
    commitEditors,
    notifyEditorChange,
  };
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
    (version?.is_leaf !== undefined
      ? version.is_leaf
      : !latestId || latestId === target.id);
  const draft = store.drafts.get(target.id) ?? emptyDraft;
  const saving = store.savingIds.has(target.id);
  const error = store.errors.get(target.id) ?? "";
  const clearError = () => store.clearError(target.id);
  const registerEditor = useCallback(
    (editor: PendingArtifactEditor) => store.registerEditor(target.id, editor),
    [store.registerEditor, target.id],
  );

  function selectVersion(id: string, nextVersions = versions) {
    if (id === target.id) return;
    clearError();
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
    clearError();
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
    clearError();
    store.update(target.id, (previous) => {
      const next = new Set(previous.resolved);
      if (resolved) next.add(item);
      else next.delete(item);
      return { ...previous, resolved: next };
    });
  }

  function discard() {
    clearError();
    store.update(target.id, () => emptyDraft);
  }

  async function save() {
    if (!canEdit || scope.signal.aborted) return;
    try {
      const artifact = await store.save(target.id);
      if (artifact) selectVersion(artifact.id, artifact.versions);
      return artifact;
    } catch {
      /* The shared draft retains its values and exposes the save error. */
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
      ? {
          draft,
          saving,
          error,
          stage,
          resolve,
          discard,
          save,
          registerEditor,
          notifyEditorChange: store.notifyEditorChange,
          commitPending: () => store.commitEditors(target.id),
        }
      : undefined,
    saving,
  };
}

export type ArtifactEditing = NonNullable<
  ReturnType<typeof useArtifactEditing>["edit"]
>;
