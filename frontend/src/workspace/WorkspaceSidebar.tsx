import {
  MessageSquare,
  PanelLeftClose,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { useState } from "react";

import type { Conversation } from "../api";

type SidebarProps = {
  conversations: Conversation[];
  selected: string;
  hasTasks: boolean;
  active: boolean;
  sending: boolean;
  narrowScreen: boolean;
  sidebarCollapsed: boolean;
  setSidebarOpen: (open: boolean) => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  newConversation: () => void;
  chooseConversation: (conversation: Conversation) => void;
  requestRemoval: (conversation: Conversation) => void;
};

export function WorkspaceSidebar({
  conversations,
  selected,
  hasTasks,
  active,
  sending,
  narrowScreen,
  sidebarCollapsed,
  setSidebarOpen,
  setSidebarCollapsed,
  newConversation,
  chooseConversation,
  requestRemoval,
}: SidebarProps) {
  const [query, setQuery] = useState("");
  return (
    <aside
      className={`sidebar workspace-rail ${!narrowScreen && sidebarCollapsed ? "collapsed" : ""}`}
      role={narrowScreen ? "dialog" : undefined}
      aria-modal={narrowScreen || undefined}
      aria-hidden={!narrowScreen && sidebarCollapsed ? true : undefined}
      inert={!narrowScreen && sidebarCollapsed ? true : undefined}
      aria-label="对话"
    >
      <div className="sidebar-heading">
        <span>对话</span>
        <div className="sidebar-heading-actions">
          {(Boolean(selected) || hasTasks) && (
            <button
              className="icon-button"
              aria-label="新建对话"
              title="新建对话"
              onClick={newConversation}
            >
              <Plus className="icon-md" />
            </button>
          )}
          {narrowScreen ? (
            <button
              className="icon-button"
              aria-label="收起侧栏"
              onClick={() => setSidebarOpen(false)}
            >
              <X className="icon-md" />
            </button>
          ) : (
            <button
              className="icon-button"
              aria-label="收起对话侧栏"
              title="收起侧栏"
              onClick={() => setSidebarCollapsed(true)}
            >
              <PanelLeftClose className="icon-md" />
            </button>
          )}
        </div>
      </div>
      {(conversations.length >= 4 || Boolean(query)) && (
        <label className="search">
          <Search className="icon-md" />
          <input
            placeholder="搜索对话"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
      )}
      <div className="conversation-list">
        {conversations
          .filter((c) => c.title.includes(query))
          .map((c) => (
            <div
              className={`conversation-item ${selected === c.id ? "selected" : ""}`}
              key={c.id}
            >
              <button
                className={`conversation ${selected === c.id ? "selected" : ""}`}
                onClick={() => chooseConversation(c)}
              >
                <MessageSquare className="icon-md" />
                <span>{c.title}</span>
              </button>
              <button
                className="icon-button conversation-delete"
                aria-label={`删除 ${c.title}`}
                title="删除"
                disabled={sending || (selected === c.id && !!active)}
                onClick={() => requestRemoval(c)}
              >
                <Trash2 className="icon-sm" />
              </button>
            </div>
          ))}
        {!conversations.length && <p className="sidebar-empty">暂无对话</p>}
        {query &&
          conversations.length > 0 &&
          !conversations.some((c) => c.title.includes(query)) && (
            <p className="sidebar-empty">无匹配对话</p>
          )}
      </div>
    </aside>
  );
}
