import { useState, type CSSProperties, type ReactNode } from "react";
import { Sheet } from "../Sheet";

type Props = {
  docked: boolean;
  busy?: boolean;
  label?: string;
  labelledBy?: string;
  onClose: () => void;
  preview?: boolean;
  expanded?: boolean;
  customWidth?: number | null;
  onResize?: (width: number | null) => void;
  children: ReactNode;
};

export function InspectorFrame({
  docked,
  busy,
  label,
  labelledBy,
  onClose,
  preview,
  expanded,
  customWidth,
  onResize,
  children,
}: Props) {
  const [resizing, setResizing] = useState(false);
  const inlineStyle =
    docked && !expanded && customWidth
      ? ({ width: `${customWidth}px` } as CSSProperties)
      : undefined;
  const panel = (
    <aside
      className={`inspector${docked ? " inspector-docked workspace-rail" : ""}${preview ? " inspector-preview" : ""}${expanded ? " inspector-expanded" : ""}${resizing ? " inspector-resizing" : ""}`}
      style={inlineStyle}
      role={docked ? undefined : "dialog"}
      aria-modal={docked ? undefined : true}
      aria-label={label}
      aria-labelledby={labelledBy}
    >
      {docked && !expanded && onResize && (
        <div
          className="inspector-resize-handle"
          role="separator"
          aria-orientation="vertical"
          aria-label="调整右侧栏宽度"
          title="拖动调整宽度，双击还原默认"
          onDoubleClick={() => onResize(null)}
          onPointerDown={(event) => {
            event.preventDefault();
            const aside = event.currentTarget.parentElement;
            if (!aside) return;
            const startX = event.clientX;
            const startWidth = aside.getBoundingClientRect().width;
            setResizing(true);
            const onMove = (moveEvent: PointerEvent) => {
              const maxWidth = Math.round(window.innerWidth * 0.68);
              const next = Math.max(
                300,
                Math.min(maxWidth, Math.round(startWidth + (startX - moveEvent.clientX))),
              );
              onResize(next);
            };
            const onUp = () => {
              setResizing(false);
              window.removeEventListener("pointermove", onMove);
              window.removeEventListener("pointerup", onUp);
            };
            window.addEventListener("pointermove", onMove);
            window.addEventListener("pointerup", onUp);
          }}
        />
      )}
      {children}
    </aside>
  );
  return docked ? (
    panel
  ) : (
    <Sheet kind="inspector" onDismiss={onClose} busy={busy}>
      {panel}
    </Sheet>
  );
}
