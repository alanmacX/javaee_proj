import { Search } from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import type { WorkspaceScope } from "./useWorkspaceDirectory";
import {
  resultGroups,
  useWorkspaceSearch,
  type SpotlightResult,
} from "./workspaceSearch";

export function useSpotlight(workspace: string) {
  const [opened, setOpened] = useState<string | null>(null);
  const open = workspace === opened;
  const show = useCallback(() => setOpened(workspace), [workspace]);
  const close = useCallback(() => setOpened(null), []);

  useEffect(close, [close, workspace]);

  useEffect(() => {
    // Window capture gives the topmost dialog priority over existing sheets.
    function onKeyDown(event: KeyboardEvent) {
      if (open && (event.key === "Escape" || event.key === "Tab")) {
        event.stopPropagation();
        if (event.isComposing || event.keyCode === 229) return;
        event.preventDefault();
        if (event.key === "Escape") close();
        return;
      }
      if (
        event.key.toLowerCase() !== "k" ||
        !(event.ctrlKey || event.metaKey) ||
        event.altKey ||
        event.shiftKey
      )
        return;

      event.preventDefault();
      event.stopPropagation();
      if (!event.repeat)
        setOpened((current) => (current === workspace ? null : workspace));
    }
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [close, open, workspace]);

  return { open, show, close };
}

export function SpotlightTrigger({ onClick }: { onClick: () => void }) {
  const shortcut = /Mac|iPhone|iPad|iPod/.test(navigator.platform)
    ? "⌘K"
    : "Ctrl+K";
  return (
    <button
      type="button"
      className="spotlight-trigger"
      aria-label="搜索工作区"
      aria-haspopup="dialog"
      aria-keyshortcuts="Meta+K Control+K"
      title={`搜索工作区（${shortcut}）`}
      onClick={onClick}
    >
      <Search size="var(--icon-sm)" aria-hidden="true" />
      <span>搜索</span>
      <kbd aria-hidden="true">{shortcut}</kbd>
    </button>
  );
}

type SpotlightProps = {
  scope: WorkspaceScope;
  open: boolean;
  onClose: () => void;
  onSelect: (result: SpotlightResult) => void;
};

export function Spotlight({ open, ...props }: SpotlightProps) {
  return open ? <SpotlightDialog key={props.scope.id} {...props} /> : null;
}

function resultText({ kind, item }: SpotlightResult) {
  switch (kind) {
    case "document":
      return { title: item.name, location: item.address, detail: item.snippet };
    case "memory":
      return { title: item.label, detail: item.value };
    case "artifact":
      return { title: item.name, detail: item.summary };
    case "conversation":
      return { title: item.title };
  }
}

function SpotlightDialog({
  scope,
  onClose,
  onSelect,
}: Omit<SpotlightProps, "open">) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const beganOutside = useRef(false);
  const list = useId();
  const [value, setValue] = useState("");
  const [composing, setComposing] = useState(false);
  const [selected, setSelected] = useState(0);
  const query = composing ? "" : value.trim();
  const search = useWorkspaceSearch(scope, query);
  const groups = resultGroups(
    search && "results" in search ? search.results : undefined,
  );
  const rows = groups.flatMap(({ items }) => items);
  const active = rows.length ? `${list}-${selected}` : undefined;
  const message = !query
    ? ""
    : !search
      ? "正在搜索…"
      : "error" in search
        ? search.error
        : rows.length
          ? ""
          : "未找到相关结果";

  useLayoutEffect(() => {
    const element = dialog.current!;
    element.showModal();
    input.current?.focus();
    return () => element.close();
  }, []);

  useEffect(() => {
    if (active)
      document.getElementById(active)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function dismiss() {
    dialog.current?.close();
    onClose();
  }

  function select(result: SpotlightResult) {
    dismiss();
    onSelect(result);
  }

  function onInputKeyDown(event: ReactKeyboardEvent<HTMLInputElement>) {
    if (
      composing ||
      event.nativeEvent.isComposing ||
      event.keyCode === 229 ||
      !rows.length
    )
      return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const delta = event.key === "ArrowDown" ? 1 : -1;
      setSelected((index) => (index + delta + rows.length) % rows.length);
    } else if (event.key === "Enter" && rows[selected]) {
      event.preventDefault();
      select(rows[selected]);
    }
  }

  return createPortal(
    <dialog
      ref={dialog}
      className="spotlight-layer"
      aria-label="工作区搜索"
      onCancel={(event) => {
        event.preventDefault();
        dismiss();
      }}
      onPointerDown={(event) => {
        beganOutside.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        if (beganOutside.current && event.target === event.currentTarget)
          dismiss();
      }}
    >
      <div className="spotlight-panel">
        <label className="spotlight-field">
          <Search size="var(--icon-lg)" aria-hidden="true" />
          <input
            ref={input}
            role="combobox"
            aria-label="搜索工作区"
            aria-autocomplete="list"
            aria-expanded={rows.length > 0}
            aria-controls={list}
            aria-activedescendant={active}
            placeholder="搜索工作区"
            autoComplete="off"
            spellCheck={false}
            value={value}
            onChange={(event) => {
              if (event.target.value.trim() !== value.trim()) setSelected(0);
              setValue(event.target.value);
            }}
            onCompositionStart={() => setComposing(true)}
            onCompositionEnd={(event) => {
              setComposing(false);
              setValue(event.currentTarget.value);
              setSelected(0);
            }}
            onKeyDown={onInputKeyDown}
          />
        </label>
        {message && (
          <div className="spotlight-status" role="status">
            {message}
          </div>
        )}
        <div
          className="spotlight-results"
          role="listbox"
          aria-label="搜索结果"
          id={list}
          hidden={!rows.length}
        >
          {groups.map(({ label, items }, index) => {
            const heading = `${list}-group-${index}`;
            return (
              <div role="group" aria-labelledby={heading} key={label}>
                <div className="spotlight-group-label" id={heading}>
                  {label}
                </div>
                {items.map((result) => {
                  const id = `${list}-${rows.indexOf(result)}`;
                  const { title, location, detail } = resultText(result);
                  return (
                    <div
                      className="spotlight-result"
                      key={id}
                      id={id}
                      role="option"
                      aria-selected={id === active}
                      onClick={() => select(result)}
                    >
                      <div className="spotlight-result-heading">
                        <span>{title}</span>
                        {location && <small>{location}</small>}
                      </div>
                      {detail && (
                        <div className="spotlight-result-detail">{detail}</div>
                      )}
                    </div>
                  );
                })}
              </div>
            );
          })}
        </div>
      </div>
    </dialog>,
    document.body,
  );
}
