import type { ReactNode } from "react";
import { Sheet } from "../Sheet";

type Props = {
  docked: boolean;
  busy?: boolean;
  label?: string;
  labelledBy?: string;
  onClose: () => void;
  preview?: boolean;
  children: ReactNode;
};

export function InspectorFrame({
  docked,
  busy,
  label,
  labelledBy,
  onClose,
  preview,
  children,
}: Props) {
  const panel = (
    <aside
      className={`inspector${docked ? " inspector-docked workspace-rail" : ""}${preview ? " inspector-preview" : ""}`}
      role={docked ? undefined : "dialog"}
      aria-modal={docked ? undefined : true}
      aria-label={label}
      aria-labelledby={labelledBy}
    >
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
