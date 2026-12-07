import {
  useEffect,
  useId,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from "react";
import type { ArtifactGridCell, ArtifactValue, ArtifactVersion } from "../api";
import { addressLabel } from "../library/documentLabels";
import {
  artifactEditKey,
  artifactSlotLabel,
  type ArtifactEditing,
} from "./useArtifactEditing";

export function ArtifactVersions({
  versions,
  activeId,
  saving,
  onSelect,
}: {
  versions: ArtifactVersion[];
  activeId: string;
  saving: boolean;
  onSelect: (id: string) => void;
}) {
  if (versions.length < 2) return null;
  return (
    <div className="artifact-version-header">
      <div
        className="artifact-grid-segments"
        role="group"
        aria-label="版本切换"
      >
        {versions.map(({ id, version }) => (
          <button
            key={id}
            type="button"
            aria-pressed={id === activeId}
            disabled={saving}
            onClick={() => onSelect(id)}
          >
            v{version}
          </button>
        ))}
      </div>
    </div>
  );
}

export function ArtifactChanges({
  edit,
  missingAddresses,
}: {
  edit: ArtifactEditing;
  missingAddresses?: Record<string, string>;
}) {
  const addedMissing = [...edit.draft.resolved].filter(
    (item) =>
      ![...edit.draft.edits.keys()].some((key) => {
        const address = missingAddresses?.[item];
        return (
          !!address && (key === address || key.startsWith(`${address}\u0000`))
        );
      }),
  ).length;
  const count = edit.draft.edits.size + addedMissing;
  if (!count) return null;
  return (
    <>
      <div className="artifact-edit-toolbar">
        <span role="status">已修改 {count} 处</span>
        <div className="artifact-edit-actions">
          <button
            type="button"
            className="grid-review-action"
            disabled={edit.saving}
            onClick={edit.discard}
          >
            放弃
          </button>
          <button
            type="button"
            className="grid-review-action artifact-edit-save"
            disabled={edit.saving}
            onClick={edit.save}
          >
            {edit.saving ? "正在保存…" : "保存新版本"}
          </button>
        </div>
      </div>
      {edit.error && (
        <p className="inline-error" role="alert">
          {edit.error}
        </p>
      )}
    </>
  );
}

export function ArtifactValueInput({
  cell,
  initialValue,
  missing,
  onConfirm,
  onCancel,
  edit,
}: {
  cell: ArtifactGridCell;
  initialValue: ArtifactValue;
  missing?: boolean;
  onConfirm: (value: ArtifactValue) => void;
  onCancel: (returnFocus: boolean) => void;
  edit?: ArtifactEditing;
}) {
  const [value, setValue] = useState(String(initialValue));
  const currentValue = useRef(String(initialValue));
  const committed = useRef(false);
  const commitRef = useRef<() => boolean>(() => true);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const errorId = useId();
  const multiline = String(initialValue).includes("\n");
  const attributes = {
    className: "artifact-edit-input",
    "aria-label": `编辑 ${addressLabel(cell.address ?? "")}${cell.slot_index !== undefined ? ` · ${artifactSlotLabel(cell)}` : ""}`,
    "aria-invalid": !!error,
    "aria-describedby": error ? errorId : undefined,
    value,
    onChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      setValue(event.currentTarget.value);
      currentValue.current = event.currentTarget.value;
      committed.current = false;
      setError("");
      edit?.notifyEditorChange();
    },
    ref: (element: HTMLInputElement | HTMLTextAreaElement | null) => {
      input.current = element;
    },
  };

  useEffect(() => {
    input.current?.focus();
    input.current?.select();
  }, []);
  const registerEditor = edit?.registerEditor;
  useEffect(
    () =>
      registerEditor?.({
        commit: () => commitRef.current(),
        dirty: () =>
          !committed.current && currentValue.current !== String(initialValue),
        focus: () => input.current?.focus(),
      }),
    [registerEditor, initialValue],
  );

  function commit() {
    if (committed.current) return true;
    const value = currentValue.current;
    const trimmed = value.trim();
    let next: ArtifactValue = value;
    if (missing && !trimmed) {
      setError("请输入补充内容");
      return false;
    } else if (cell.edit_type === "number") {
      const number = Number(trimmed);
      if (trimmed && Number.isFinite(number)) next = number;
      else {
        setError("请输入有效数字");
        return false;
      }
    } else if (cell.edit_type === "boolean") {
      const boolean = trimmed.toLowerCase();
      if (boolean === "true" || boolean === "false") next = boolean === "true";
      else {
        setError("请输入 true 或 false");
        return false;
      }
    }
    committed.current = true;
    onConfirm(next);
    return true;
  }
  commitRef.current = commit;

  return (
    <form
      className={missing ? "artifact-missing-form" : "artifact-cell-form"}
      data-sheet-inline-editor
      onSubmit={(event: FormEvent<HTMLFormElement>) => {
        event.preventDefault();
        commit();
      }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) commit();
      }}
      onKeyDown={(event) => {
        if (event.nativeEvent.isComposing) return;
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          committed.current = true;
          onCancel(true);
        }
        if (multiline && event.key === "Enter" && !event.shiftKey) {
          event.preventDefault();
          event.currentTarget.requestSubmit();
        }
      }}
    >
      {multiline ? (
        <textarea {...attributes} rows={1} />
      ) : (
        <input
          {...attributes}
          inputMode={cell.edit_type === "number" ? "decimal" : undefined}
          placeholder={cell.edit_type === "date" ? "YYYY-MM-DD" : undefined}
        />
      )}
      {missing && (
        <button className="grid-review-action" type="submit">
          确认
        </button>
      )}
      {error && (
        <span className="artifact-edit-input-error" id={errorId} role="alert">
          {error}
        </span>
      )}
    </form>
  );
}

export function ArtifactMissing({
  items,
  missingAddresses,
  missingTargets,
  missingUnlocated,
  cells,
  focus,
  edit,
}: {
  items: string[];
  missingAddresses?: Record<string, string>;
  missingTargets?: Record<
    string,
    { address: string; placeholder?: string; slot_index?: number }[]
  >;
  missingUnlocated?: Record<string, string>;
  cells: ReadonlyMap<string, ArtifactGridCell>;
  focus: number;
  edit?: ArtifactEditing;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const id = useId();
  const [active, setActive] = useState<string>();

  useEffect(() => {
    if (!focus) return;
    heading.current?.focus({ preventScroll: true });
    heading.current?.scrollIntoView({ block: "nearest" });
  }, [focus]);

  function finish(index: number, returnFocus: boolean) {
    setActive(undefined);
    if (returnFocus) {
      requestAnimationFrame(() =>
        list.current
          ?.querySelector<HTMLButtonElement>(`[data-missing-item="${index}"]`)
          ?.focus({ preventScroll: true }),
      );
    }
  }

  if (!items.length) return null;
  return (
    <section className="artifact-missing" aria-labelledby={id}>
      <h3 ref={heading} tabIndex={-1} id={id}>
        待补项
      </h3>
      <ul ref={list}>
        {items.map((item, index) => {
          const address = missingAddresses?.[item];
          const baseCell = address ? cells.get(address) : undefined;
          const target =
            missingTargets?.[item]?.length === 1
              ? missingTargets[item][0]
              : undefined;
          const candidates = baseCell?.edit_slots ?? [];
          const slot =
            target?.slot_index !== undefined
              ? candidates.find(
                  (candidate) => candidate.slot_index === target.slot_index,
                )
              : target?.placeholder
                ? candidates.find(
                    (candidate) => candidate.placeholder === target.placeholder,
                  )
                : candidates.filter((candidate) => candidate.pending).length ===
                    1
                  ? candidates.find((candidate) => candidate.pending)
                  : undefined;
          const cell =
            baseCell && slot
              ? { ...baseCell, ...slot, edit_slots: undefined }
              : baseCell;
          const completeCell =
            target?.slot_index === undefined &&
            !target?.placeholder &&
            candidates.length > 0 &&
            candidates.every((candidate) => !candidate.pending);
          const ambiguous = !!cell?.edit_slots?.length && !completeCell;
          const staged = edit?.draft.resolved.has(item);
          const open =
            !!edit &&
            active === item &&
            !!cell?.editable &&
            !ambiguous &&
            !completeCell;
          const unavailable =
            (!!address && !cell?.editable && !cell?.value.trim()) || ambiguous;
          const action = staged
            ? "取消标记"
            : unavailable
              ? ambiguous
                ? "请在单元格中逐项补填"
                : "目标位置不可填写"
              : cell?.editable && !completeCell
                ? "补填"
                : "标记已补充";
          return (
            <li key={`${index}-${item}`}>
              {edit ? (
                <button
                  type="button"
                  className="artifact-missing-row"
                  data-missing-item={index}
                  aria-expanded={
                    cell?.editable && !completeCell ? open : undefined
                  }
                  aria-label={`${action} ${item}`}
                  disabled={edit.saving || unavailable}
                  onClick={() => {
                    if (staged) edit.resolve(item, false);
                    else if (cell?.editable && !completeCell)
                      setActive(open ? undefined : item);
                    else edit.resolve(item, true);
                  }}
                >
                  <span className="artifact-missing-label">{item}</span>
                  {missingUnlocated?.[item] && (
                    <small>{missingUnlocated[item]}</small>
                  )}
                  {staged && <small>已补充 · 待保存</small>}
                  <span className="artifact-missing-action">{action}</span>
                </button>
              ) : (
                <div className="artifact-missing-row">
                  <span className="artifact-missing-label">{item}</span>
                </div>
              )}
              {open && edit && cell && (
                <ArtifactValueInput
                  edit={edit}
                  cell={cell}
                  initialValue={
                    edit.draft.edits.get(artifactEditKey(cell)) ??
                    cell.edit_value ??
                    ""
                  }
                  missing
                  onConfirm={(value) => {
                    edit.stage(cell, value, item);
                    finish(index, true);
                  }}
                  onCancel={(focus) => finish(index, focus)}
                />
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
