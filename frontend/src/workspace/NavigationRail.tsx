import {
  BrainCircuit,
  FolderOpen,
  MessageSquare,
  Settings,
} from "lucide-react";

export type Page = "agent" | "documents" | "memories" | "settings";
export type SettingsSection = "appearance" | "model";

export function NavigationRail({
  page,
  setPage,
  showSettings,
}: {
  page: Page;
  setPage: (page: Page) => void;
  showSettings: (section: SettingsSection) => void;
}) {
  return (
    <nav
      className="rail"
      aria-label="主导航"
      style={
        {
          "--selected-row":
            page === "settings"
              ? 3
              : page === "agent"
                ? 0
                : page === "documents"
                  ? 1
                  : 2,
        } as React.CSSProperties
      }
    >
      <canvas className="ornament-glass" aria-hidden="true" />
      <span className="rail-selection" aria-hidden="true" />
      <div className="rail-links">
        {(
          [
            { id: "agent", label: "工作台", icon: MessageSquare },
            { id: "documents", label: "资料库", icon: FolderOpen },
            { id: "memories", label: "常用信息", icon: BrainCircuit },
          ] as const
        ).map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            className={`rail-link ${page === id ? "active" : ""}`}
            onClick={(e) => {
              setPage(id);

              if (e.detail > 0) e.currentTarget.blur();
            }}
            aria-label={label}
            aria-current={page === id ? "page" : undefined}
          >
            <Icon
              size="var(--icon-lg)"
              strokeWidth={
                page === id ? "var(--icon-stroke-active)" : "var(--icon-stroke)"
              }
            />
            <span>{label}</span>
          </button>
        ))}
      </div>
      <button
        className={`rail-link rail-settings ${page === "settings" ? "active" : ""}`}
        onClick={(e) => {
          showSettings("appearance");
          if (e.detail > 0) e.currentTarget.blur();
        }}
        aria-label="设置"
        aria-current={page === "settings" ? "page" : undefined}
      >
        <Settings
          size="var(--icon-lg)"
          strokeWidth={
            page === "settings"
              ? "var(--icon-stroke-active)"
              : "var(--icon-stroke)"
          }
        />
        <span>设置</span>
      </button>
    </nav>
  );
}
