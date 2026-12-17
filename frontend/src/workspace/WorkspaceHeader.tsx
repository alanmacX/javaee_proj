import {
  Menu,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
} from "lucide-react";
import type { ReactNode } from "react";

import type { Provider } from "../api";
import type { SettingsSection } from "./NavigationRail";

type HeaderProps = {
  narrowScreen: boolean;
  sidebarCollapsed: boolean;
  selected: string;
  currentTitle: string;
  currentWorkspaceName: string;
  provider: Provider | null;
  hasTasks: boolean;
  inspector: boolean;
  setSidebarOpen: (open: boolean) => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setInspector: (open: boolean) => void;
  showSettings: (section: SettingsSection) => void;
  searchAction: ReactNode;
};

export function WorkspaceHeader({
  narrowScreen,
  sidebarCollapsed,
  selected,
  currentTitle,
  currentWorkspaceName,
  provider,
  hasTasks,
  inspector,
  setSidebarOpen,
  setSidebarCollapsed,
  setInspector,
  showSettings,
  searchAction,
}: HeaderProps) {
  const heading = selected
    ? currentTitle
    : sidebarCollapsed && !narrowScreen
      ? currentWorkspaceName
      : "工作台";
  const modelLabel = provider?.configured ? provider.model : "连接模型";

  return (
    <header className="topbar">
      <button
        className="icon-button mobile-menu"
        aria-label="展开对话列表"
        onClick={() => setSidebarOpen(true)}
      >
        <Menu className="icon-md" />
      </button>
      {!narrowScreen && sidebarCollapsed && (
        <button
          className="icon-button sidebar-expand-button"
          aria-label="展开对话侧栏"
          title="展开侧栏"
          onClick={() => setSidebarCollapsed(false)}
        >
          <PanelLeftOpen className="icon-md" />
        </button>
      )}
      <div className="breadcrumb">
        <h1 title={heading}>{heading}</h1>
        <button
          className="model-button"
          title={modelLabel}
          onClick={() => showSettings("model")}
        >
          <span
            className={`status-dot ${provider?.configured ? "online" : ""}`}
          />
          <span className="model-name">{modelLabel}</span>
        </button>
      </div>
      <div className="topbar-actions">
        {searchAction}
        {hasTasks && (narrowScreen || !inspector) && (
          <button
            className="icon-button"
            aria-label={inspector ? "收起侧边面板" : "展开参考资料与结果"}
            aria-expanded={inspector}
            title={inspector ? "收起侧边面板" : "资料与结果"}
            onClick={() => setInspector(!inspector)}
          >
            {inspector ? (
              <PanelRightClose className="icon-md" />
            ) : (
              <PanelRightOpen className="icon-md" />
            )}
          </button>
        )}
      </div>
    </header>
  );
}
