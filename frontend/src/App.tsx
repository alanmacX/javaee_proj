import { EnvironmentGlass } from "./EnvironmentGlass";
import { GlassSelect } from "./GlassSelect";
import { Sheet } from "./Sheet";
import { DocumentContent } from "./DocumentContent";
import { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  BookOpen,
  BrainCircuit,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Circle,
  Download,
  Files,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  LoaderCircle,
  Menu,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Paperclip,
  PenLine,
  Plus,
  Search,
  Settings,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  api,
  json,
  type AgentEvent,
  type Artifact,
  type Conversation,
  type Doc,
  type ExtractionRecord,
  type Memory,
  type ModelList,
  type Preview,
  type Provider,
  type SeedResult,
  type Task,
  type Workspace,
} from "./api";

type Page = "agent" | "documents" | "memories" | "settings";
type Target = { kind: "document" | "artifact"; id: string; address?: string };
type TaskEvent = AgentEvent & {
  payload: { call_id?: string; summary?: string; status?: string };
};
type TaskEventHistory = { rows: TaskEvent[]; complete: boolean };
const eventPageSize = 200;
const running = (t: Task) => ["queued", "running"].includes(t.status);

const toolNames: Record<string, string> = {
  list_documents: "查看资料列表",
  read_document: "读取文档",
  search_sources: "检索资料",
  fill_template: "填写并核对表单",
  fill_word_from_workbook: "将 Excel 数据填入 Word",
  fill_table_rows: "批量填写 Excel",
  fill_table_from_source: "按来源批量填写 Excel",
  inspect_form: "查看表单结构",
  inspect_data_merge: "核对数据类型、口径与覆盖范围",
  generate_table: "生成表格",
  save_extraction: "保存提取结果",
  edit_document: "修改文档",
  list_memories: "读取常用信息",
  remember_user_fact: "保存常用信息",
  read_output: "读取上次结果",
};

const agentNames: Record<string, string> = {
  folio: "Folio",
  "evidence-reader": "资料查证",
  "template-reviewer": "表格检查",
};

const dataTypeNames: Record<string, string> = {
  text: "文本",
  number: "数值",
  date: "日期",
  contact: "联系方式",
  identifier: "编号",
  boolean: "布尔",
};

function addressLabel(address: string) {
  const paragraph = address.match(/^paragraph:(\d+)$/);
  if (paragraph) return `第 ${Number(paragraph[1]) + 1} 段`;
  const header = address.match(/^header:(\d+)\/paragraph:(\d+)$/);
  if (header) return `页眉 · 第 ${Number(header[2]) + 1} 段`;
  const footer = address.match(/^footer:(\d+)\/paragraph:(\d+)$/);
  if (footer) return `页脚 · 第 ${Number(footer[2]) + 1} 段`;
  const line = address.match(/^line:(\d+)\/offset:(\d+)$/);
  if (line)
    return `第 ${Number(line[1]) + 1} 行${Number(line[2]) ? "（续）" : ""}`;
  const cell = address.match(/^table:(\d+)\/row:(\d+)\/cell:(\d+)$/);
  if (cell)
    return `表 ${Number(cell[1]) + 1} · ${Number(cell[2]) + 1} 行 ${Number(cell[3]) + 1} 列`;
  return address.replace("!", " · ");
}

function formatDuration(ms?: number | null) {
  if (!ms || ms <= 0) return "";
  return `${(ms / 1000).toFixed(1)}s`;
}

function docTone(name: string) {
  const lower = name.toLowerCase();
  if (lower.endsWith(".xlsx")) return "sheet";
  if (lower.endsWith(".docx")) return "word";
  if (lower.endsWith(".md")) return "note";
  return "text";
}

function DocIcon({
  name,
  size = "var(--icon-md)",
}: {
  name: string;
  size?: number | string;
}) {
  return name.toLowerCase().endsWith(".xlsx") ? (
    <FileSpreadsheet size={size} />
  ) : (
    <FileText size={size} />
  );
}

function DocBadge({
  name,
  size = "sm",
}: {
  name: string;
  size?: "sm" | "md";
}) {
  return (
    <span className={`doc-badge doc-badge-${size} tone-${docTone(name)}`}>
      <DocIcon
        name={name}
        size={size === "md" ? "var(--icon-md)" : "var(--icon-sm)"}
      />
    </span>
  );
}

function Markdown({ children }: { children: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children, ...props }) => (
            <a {...props} target="_blank" rel="noopener noreferrer">
              {children}
            </a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}

export default function App() {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspace, setWorkspace] = useState("");
  const [workspaceCreating, setWorkspaceCreating] = useState<string | null>(
    null,
  );
  const [workspaceSaving, setWorkspaceSaving] = useState(false);
  const [workspaceError, setWorkspaceError] = useState("");
  const [page, setPage] = useState<Page>("agent");
  const [docs, setDocs] = useState<Doc[]>([]);
  const [memories, setMemories] = useState<Memory[]>([]);
  const [extractions, setExtractions] = useState<ExtractionRecord[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [selected, setSelected] = useState("");
  const [tasks, setTasks] = useState<Task[]>([]);
  const [eventHistory, setEventHistory] = useState<
    Record<string, TaskEventHistory>
  >({});
  const [templateId, setTemplateId] = useState("");
  const [draft, setDraft] = useState("");
  const [query, setQuery] = useState("");
  const [docQuery, setDocQuery] = useState("");
  const [docFilter, setDocFilter] = useState("all");
  const [sending, setSending] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [deleting, setDeleting] = useState("");
  const [seeding, setSeeding] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [provider, setProvider] = useState<Provider | null>(null);
  const [settingsSection, setSettingsSection] = useState<
    "appearance" | "model"
  >("appearance");

  function showSettings(section: "appearance" | "model") {
    setSettingsSection(section);
    setPage("settings");
    setSidebarOpen(false);
  }

  const [memoryEdit, setMemoryEdit] = useState<{
    id?: string;
    label: string;
    value: string;
    original?: string;
  } | null>(null);
  const [supplement, setSupplement] = useState<Pick<
    Artifact,
    "name" | "report"
  > | null>(null);
  const [supplementReturn, setSupplementReturn] = useState<Target | null>(null);
  const [supplementText, setSupplementText] = useState("");
  const [supplementError, setSupplementError] = useState("");
  const [supplementSaving, setSupplementSaving] = useState(false);
  const [memoryError, setMemoryError] = useState("");
  const [memorySaving, setMemorySaving] = useState(false);
  const [inspector, setInspector] = useState(false);
  const [theme, setTheme] = useState(
    () => localStorage.getItem("folio.theme") || "system",
  );
  const [environment, setEnvironment] = useState(() =>
    localStorage.getItem("folio.environment") === "corridor"
      ? "corridor"
      : "meeting",
  );
  const [inspectorTab, setInspectorTab] = useState("sources");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => localStorage.getItem("folio.sidebarCollapsed") === "true",
  );
  const [narrowScreen, setNarrowScreen] = useState(
    () => window.matchMedia("(max-width: 700px)").matches,
  );
  const [target, setTarget] = useState<Target | null>(null);
  const [returnTarget, setReturnTarget] = useState<Target | null>(null);
  const [previewTab, setPreviewTab] = useState<"content" | "evidence">(
    "content",
  );
  const [preview, setPreview] = useState<
    (Preview & { offset?: number }) | null
  >(null);
  const [previewError, setPreviewError] = useState("");
  const [offset, setOffset] = useState(0);
  const sourceInput = useRef<HTMLInputElement>(null);
  const templateInput = useRef<HTMLInputElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const focusComposerNext = useRef(false);
  const workspaceRef = useRef("");
  const freshConversation = useRef("");
  const active = tasks.find(running);
  const latestTask = tasks.at(-1);
  const outputs = tasks.flatMap((t) => t.artifacts || []);
  const templates = docs.filter((d) => d.role === "template");
  const memoryDocuments = new Set(memories.map((memory) => memory.document_id));
  const sources = docs.filter(
    (d) => d.role === "source" && !memoryDocuments.has(d.id),
  );
  const currentTitle =
    conversations.find((c) => c.id === selected)?.title || "新对话";
  const base = `/api/workspaces/${workspace}`;

  useEffect(() => {
    if (
      focusComposerNext.current &&
      !target &&
      !supplement &&
      !sidebarOpen &&
      !inspector &&
      workspaceCreating === null
    ) {
      focusComposerNext.current = false;
      composerRef.current?.focus();
    }
  }, [target, supplement, sidebarOpen, inspector, workspaceCreating, page]);

  useEffect(() => {
    const input = composerRef.current;
    if (!input) return;
    input.style.height = "auto";
    const maximum = Number.parseFloat(getComputedStyle(input).maxHeight);
    input.style.height = `${Math.min(input.scrollHeight, maximum || input.scrollHeight)}px`;
  }, [draft, page]);

  useEffect(() => {
    const media = window.matchMedia("(min-width: 1001px)");
    const resize = () => {
      if (!media.matches) setInspector(false);
    };
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);

  useEffect(() => {
    const query = window.matchMedia("(max-width: 700px)");
    const update = () => {
      setNarrowScreen(query.matches);
      setSidebarOpen(false);
    };
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    setMemoryError("");
  }, [!!memoryEdit]);

  useEffect(() => {
    localStorage.setItem("folio.theme", theme);
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme =
        theme === "system" ? (media.matches ? "dark" : "light") : theme;
    };
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [theme]);

  useEffect(() => {
    localStorage.setItem("folio.environment", environment);
    document.documentElement.dataset.environment = environment;
  }, [environment]);

  useEffect(() => {
    localStorage.setItem("folio.sidebarCollapsed", String(sidebarCollapsed));
  }, [sidebarCollapsed]);

  function fail(e: unknown) {
    setError(e instanceof Error ? e.message : "操作失败");
  }
  async function refreshResources(
    w = workspace,
    signal?: AbortSignal,
    includeConversations = false,
  ) {
    const [documents, facts, sessions, extracted] = await Promise.all([
      api<Doc[]>(`/api/workspaces/${w}/documents`, { signal }),
      api<Memory[]>(`/api/workspaces/${w}/memories`, { signal }),
      includeConversations
        ? api<Conversation[]>(`/api/workspaces/${w}/conversations`, { signal })
        : Promise.resolve(null),
      api<ExtractionRecord[]>(`/api/workspaces/${w}/extractions`, { signal }),
    ]);
    if (!signal?.aborted && workspaceRef.current === w) {
      setDocs(documents);
      setMemories(facts);
      if (sessions) setConversations(sessions);
      setExtractions(extracted);
    }
    return sessions ?? [];
  }

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [spaces, config] = await Promise.all([
        api<Workspace[]>("/api/workspaces"),
        api<Provider>("/api/settings"),
      ]);
      const available = spaces.length
        ? spaces
        : [
            await api<Workspace>(
              "/api/workspaces",
              json("POST", { name: "默认空间" }),
            ),
          ];
      if (cancelled) return;
      setWorkspaces(available);
      setProvider(config);
      const id =
        available.find((w) => w.id === localStorage.getItem("folio.workspace"))
          ?.id || available[0].id;
      setWorkspace(id);
    })()
      .catch(fail)
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!workspace) return;
    workspaceRef.current = workspace;
    localStorage.setItem("folio.workspace", workspace);
    setSelected("");
    setTasks([]);
    setEventHistory({});
    setTemplateId("");
    setDocs([]);
    setMemories([]);
    setExtractions([]);
    setConversations([]);
    freshConversation.current = "";
    const controller = new AbortController();
    refreshResources(workspace, controller.signal, true)
      .then((sessions) => {
        if (controller.signal.aborted) return;
        const remembered = localStorage.getItem(
          `folio.conversation.${workspace}`,
        );
        const found = sessions.find((c) => c.id === remembered);
        if (found) {
          setSelected(found.id);
          setTemplateId(found.template_id || "");
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(e);
      });
    return () => controller.abort();
  }, [workspace]);

  useEffect(() => {
    if (!selected || !workspace) return;
    if (freshConversation.current === selected) {
      freshConversation.current = "";
      return;
    }
    const controller = new AbortController();
    api<Conversation>(`${base}/conversations/${selected}`, {
      signal: controller.signal,
    })
      .then((conversation) => {
        if (!controller.signal.aborted) setTasks(conversation.tasks || []);
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(e);
      });
    return () => controller.abort();
  }, [selected, workspace]);

  const latestTaskId = latestTask?.id;
  useEffect(() => {
    if (!latestTaskId || !selected || !workspace) return;
    const taskId = latestTaskId;
    const controller = new AbortController();
    const stream = new EventSource(`${base}/tasks/${taskId}/stream`);
    let cursor = 0;
    let changedResources = false;
    stream.addEventListener("events", (event) => {
      const page = (JSON.parse(event.data) as TaskEvent[]).filter(
        (event) => event.seq > cursor,
      );
      if (!page.length) return;
      cursor = page.at(-1)!.seq;
      setEventHistory((old) => ({
        ...old,
        [taskId]: {
          rows: [...(old[taskId]?.rows ?? []), ...page],
          complete: false,
        },
      }));
      if (
        page.some(
          (event) =>
            event.kind === "tool_end" &&
            event.payload.name === "remember_user_fact",
        )
      ) {
        changedResources = true;
      }
      if (
        page.some(
          (event) =>
            event.kind === "status" && event.payload.status === "running",
        )
      ) {
        setTasks((old) =>
          old.map((task) =>
            task.id === taskId && running(task)
              ? { ...task, status: "running" }
              : task,
          ),
        );
      }
    });
    stream.addEventListener("task", (event) => {
      const updated = JSON.parse(event.data) as Task;
      setTasks((old) =>
        old.map((task) => (task.id === updated.id ? updated : task)),
      );
      setEventHistory((old) => ({
        ...old,
        [taskId]: { rows: old[taskId]?.rows ?? [], complete: true },
      }));
      if (changedResources) {
        changedResources = false;
        refreshResources(workspace, controller.signal).catch((e) => {
          if (!controller.signal.aborted) fail(e);
        });
      }
    });
    stream.addEventListener("title", (event) => {
      const updated = JSON.parse(event.data) as Pick<
        Conversation,
        "id" | "title"
      >;
      setConversations((old) =>
        old.map((session) =>
          session.id === updated.id
            ? { ...session, title: updated.title }
            : session,
        ),
      );
    });
    stream.addEventListener("done", () => stream.close());
    return () => {
      controller.abort();
      stream.close();
    };
  }, [latestTaskId, selected, workspace]);

  const lastStatus = latestTask?.status;
  useEffect(() => {
    if (lastStatus === "completed") {
      setInspectorTab("outputs");
    }
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [tasks.length, lastStatus]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 3500);
    return () => clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    if (!target) return;
    let cancelled = false;
    setPreview(null);
    setPreviewError("");
    const endpoint = target.kind === "document" ? "documents" : "artifacts";
    const params = new URLSearchParams({ offset: String(offset), limit: "50" });
    if (target.address && offset === 0) params.set("address", target.address);
    api<Preview & { offset?: number }>(
      `${base}/${endpoint}/${target.id}?${params}`,
    )
      .then((data) => {
        if (!cancelled) setPreview(data);
      })
      .catch((e) => {
        if (!cancelled) setPreviewError(e.message);
      });
    return () => {
      cancelled = true;
    };
  }, [target, offset, workspace]);

  useEffect(() => {
    if (!preview || !target?.address) return;
    const match = Array.from(
      document.querySelectorAll<HTMLElement>(".sheet-preview [data-address]"),
    ).find((element) => element.dataset.address === target.address);
    match?.scrollIntoView({ block: "center" });
  }, [preview, target?.address, previewTab]);

  function openPreview(next: Target, back: Target | null = null) {
    setReturnTarget(back);
    setPreviewTab(next.kind === "artifact" ? "evidence" : "content");
    setOffset(0);
    setTarget(next);
  }

  function chooseConversation(conversation: Conversation) {
    if (sending) return;
    setPage("agent");
    setSidebarOpen(false);
    if (conversation.id === selected) return;
    localStorage.setItem(`folio.conversation.${workspace}`, conversation.id);
    setSelected(conversation.id);
    setTasks([]);
    setEventHistory({});
    setTemplateId(conversation.template_id || "");
    setDraft("");
    setError("");
    setInspectorTab("sources");
  }

  function newConversation() {
    if (sending) return;
    if (sidebarOpen) focusComposerNext.current = true;
    localStorage.removeItem(`folio.conversation.${workspace}`);
    setSelected("");
    setTasks([]);
    setEventHistory({});
    setTemplateId("");
    setDraft("");
    setPage("agent");
    setSidebarOpen(false);
    setError("");
    composerRef.current?.focus();
  }

  async function removeConversation(conversationId: string) {
    if (sending || !workspace) return;
    try {
      await api(`${base}/conversations/${conversationId}`, {
        method: "DELETE",
      });
      if (workspaceRef.current !== workspace) return;
      if (selected === conversationId) {
        localStorage.removeItem(`folio.conversation.${workspace}`);
        setSelected("");
        setTasks([]);
        setEventHistory({});
        setTemplateId("");
      }
      setConversations((old) => old.filter((item) => item.id !== conversationId));
    } catch (e) {
      fail(e);
    }
  }

  async function createWorkspaceSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!workspaceCreating?.trim() || workspaceSaving) return;
    setWorkspaceSaving(true);
    setWorkspaceError("");
    try {
      const created = await api<Workspace>(
        "/api/workspaces",
        json("POST", { name: workspaceCreating.trim() }),
      );
      setWorkspaces((old) => [...old, created]);
      setWorkspace(created.id);
      setWorkspaceCreating(null);
      setPage("agent");
    } catch (e) {
      setWorkspaceError(e instanceof Error ? e.message : "创建失败");
    } finally {
      setWorkspaceSaving(false);
    }
  }

  async function seedCampusSamples() {
    if (!workspace || seeding) return;
    setSeeding(true);
    setError("");
    try {
      const result = await api<SeedResult>(`${base}/seed`, { method: "POST" });
      await refreshResources();
      if (result.default_template_id && !templateId) {
        setTemplateId(result.default_template_id);
      }
      const totalAdded = result.added_sources + result.added_templates;
      setNotice(totalAdded ? "已导入示例资料" : "示例资料已存在");
    } catch (e) {
      fail(e);
    } finally {
      setSeeding(false);
    }
  }

  async function removeExtraction(id: string) {
    if (!workspace) return;
    try {
      await api(`${base}/extractions/${id}`, { method: "DELETE" });
      await refreshResources();
    } catch (e) {
      fail(e);
    }
  }

  function continueArtifact(artifact: Pick<Artifact, "name" | "report">) {
    setSupplementReturn(target);
    setTarget(null);
    setInspector(false);
    setSupplement(artifact);
    setSupplementText(
      (artifact.report.missing || []).map((field) => `${field}：`).join("\n"),
    );
    setSupplementError("");
  }

  function cancelSupplement() {
    setSupplement(null);
    if (supplementReturn) {
      setTarget(supplementReturn);
      setOffset(0);
      setPreviewTab("evidence");
    }
    setSupplementReturn(null);
  }

  async function saveSupplement(event: React.FormEvent) {
    event.preventDefault();
    if (!supplement || !supplementText.trim() || supplementSaving) return;
    if (
      supplementText.trim() ===
      (supplement.report.missing || [])
        .map((field) => `${field}：`)
        .join("\n")
        .trim()
    ) {
      setSupplementError("请填写至少一项");
      return;
    }
    setSupplementSaving(true);
    setSupplementError("");
    try {
      const stem = `${supplement.name.replace(/\.[^.]+$/, "")} · 补充资料`;
      const revision =
        docs.filter((doc) => doc.name.startsWith(stem)).length + 1;
      const name = `${stem} ${revision}.md`;
      const body = new FormData();
      body.append(
        "file",
        new File([supplementText], name, { type: "text/markdown" }),
      );
      body.append("role", "source");
      await api<Doc>(`${base}/documents`, { method: "POST", body });
      await refreshResources();
      setDraft(`用刚补充的《${name}》继续把《${supplement.name}》填完。`);
      if (supplement.report.template_id)
        setTemplateId(supplement.report.template_id);
      focusComposerNext.current = true;
      setSupplement(null);
      setTarget(null);
      setInspector(false);
      setPage("agent");
      composerRef.current?.focus();
    } catch (e) {
      setSupplementError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSupplementSaving(false);
    }
  }

  async function send() {
    if (!draft.trim() || sending || active || !workspace) return;
    if (!provider?.configured) {
      showSettings("model");
      return;
    }
    setSending(true);
    setError("");
    try {
      let id = selected;
      if (!id) {
        const conversation = await api<Conversation>(
          `${base}/conversations`,
          json("POST", { name: "新对话" }),
        );
        id = conversation.id;
        freshConversation.current = id;
        localStorage.setItem(`folio.conversation.${workspace}`, id);
        setSelected(id);
        setConversations((old) => [conversation, ...old]);
      }
      const task = await api<Task>(
        `${base}/tasks`,
        json("POST", {
          instruction: draft.trim(),
          template_id: templateId || null,
          clear_template: !templateId,
          conversation_id: id,
        }),
      );
      setTasks((old) => [
        ...old.filter((t) => t.id !== task.id),
        { ...task, artifacts: [] },
      ]);
      if (task.conversation_title) {
        setConversations((old) =>
          old.map((conversation) =>
            conversation.id === id
              ? { ...conversation, title: task.conversation_title! }
              : conversation,
          ),
        );
      }
      setDraft("");
    } catch (e) {
      fail(e);
    } finally {
      setSending(false);
    }
  }

  async function upload(files: FileList | File[], role: "source" | "template") {
    if (!workspace || !files.length) return;
    setUploading(true);
    setError("");
    let completed = 0;
    try {
      for (const file of Array.from(files)) {
        const body = new FormData();
        body.append("file", file);
        body.append("role", role);
        const doc = await api<Doc>(`${base}/documents`, {
          method: "POST",
          body,
        });
        if (role === "template") {
          setTemplateId(doc.id);
          setPage("agent");
        }
        completed++;
      }
      setNotice(
        `已添加 ${completed} 份${role === "template" ? "表格" : "资料"}`,
      );
    } catch (e) {
      fail(e);
    } finally {
      await refreshResources().catch(fail);
      setUploading(false);
      if (sourceInput.current) sourceInput.current.value = "";
      if (templateInput.current) templateInput.current.value = "";
    }
  }

  async function deleteDocument(doc: Doc) {
    if (deleting || !window.confirm(`从资料库删除《${doc.name}》？`)) return;
    setDeleting(doc.id);
    setError("");
    try {
      await api(`${base}/documents/${doc.id}`, { method: "DELETE" });
      if (workspaceRef.current === workspace) {
        setDocs((old) => old.filter((item) => item.id !== doc.id));
        setTemplateId((old) => (old === doc.id ? "" : old));
        setTarget((old) =>
          old?.kind === "document" && old.id === doc.id ? null : old,
        );
        setConversations((old) =>
          old.map((session) =>
            session.template_id === doc.id
              ? { ...session, template_id: null }
              : session,
          ),
        );
        setNotice("已从资料库删除");
      }
    } catch (e) {
      fail(e);
    } finally {
      setDeleting("");
    }
  }

  async function saveMemory(event: React.FormEvent) {
    event.preventDefault();
    if (!memoryEdit) return;
    setMemoryError("");
    setMemorySaving(true);
    try {
      await api(
        `${base}/memories`,
        json("PUT", { label: memoryEdit.label, value: memoryEdit.value }),
      );
      await refreshResources();
      setMemoryEdit(null);
      setNotice("已保存");
    } catch (e) {
      setMemoryError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setMemorySaving(false);
    }
  }

  async function removeMemory() {
    if (!memoryEdit?.id || memorySaving) return;
    setMemorySaving(true);
    setMemoryError("");
    try {
      await api(`${base}/memories/${memoryEdit.id}`, { method: "DELETE" });
      await refreshResources();
      setMemoryEdit(null);
    } catch (e) {
      setMemoryError(e instanceof Error ? e.message : "删除失败");
    } finally {
      setMemorySaving(false);
    }
  }

  const editableDoc =
    sources.find((d) => d.name.endsWith(".docx")) ||
    sources.find((d) => d.name.endsWith(".md") || d.name.endsWith(".txt"));

  const currentWorkspaceName =
    workspaces.find((w) => w.id === workspace)?.name || "空间";

  const sidebarContent = (
    <aside
      className={`sidebar ${!narrowScreen && sidebarCollapsed ? "collapsed" : ""}`}
      role={narrowScreen ? "dialog" : undefined}
      aria-modal={narrowScreen || undefined}
      aria-hidden={!narrowScreen && sidebarCollapsed ? true : undefined}
      aria-label="对话"
    >
      <div className="sidebar-heading">
        <span>对话</span>
        <div className="sidebar-heading-actions">
          {(Boolean(selected) || tasks.length > 0) && (
            <button
              className="icon-button"
              aria-label="新建对话"
              title="新建对话"
              onClick={newConversation}
            >
              <Plus size="var(--icon-md)" />
            </button>
          )}
          {narrowScreen ? (
            <button
              className="icon-button"
              aria-label="收起侧栏"
              onClick={() => setSidebarOpen(false)}
            >
              <X size="var(--icon-md)" />
            </button>
          ) : (
            <button
              className="icon-button"
              aria-label="收起对话侧栏"
              title="收起侧栏"
              onClick={() => setSidebarCollapsed(true)}
            >
              <PanelLeftClose size="var(--icon-md)" />
            </button>
          )}
        </div>
      </div>
      {(conversations.length >= 4 || Boolean(query)) && (
        <label className="search">
          <Search size="var(--icon-md)" />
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
                <MessageSquare size="var(--icon-md)" />
                <span>{c.title}</span>
              </button>
              <button
                className="icon-button conversation-delete"
                aria-label={`删除 ${c.title}`}
                title="删除"
                disabled={sending || (selected === c.id && !!active)}
                onClick={() => removeConversation(c.id)}
              >
                <Trash2 size="var(--icon-sm)" />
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
      <div className="sidebar-bottom">
        <BookOpen size="var(--icon-sm)" />
        <GlassSelect
          label="选择空间"
          value={workspace}
          onChange={(val) => {
            if (val === "__create__") {
              setWorkspaceError("");
              setWorkspaceCreating("");
            } else {
              setWorkspace(val);
            }
          }}
          disabled={sending || uploading}
          options={[
            ...workspaces.map((w) => ({ value: w.id, label: w.name })),
            { value: "__create__", label: "＋ 新建空间" },
          ]}
        />
      </div>
    </aside>
  );

  const filteredDocs = docs.filter(
    (d) =>
      !memoryDocuments.has(d.id) &&
      d.name.toLowerCase().includes(docQuery.toLowerCase()) &&
      (docFilter === "all" || d.role === docFilter),
  );

  const filteredExtractions = extractions.filter((item) => {
    const q = docQuery.toLowerCase();
    if (!q) return true;
    return (
      item.field_name.toLowerCase().includes(q) ||
      item.field_value.toLowerCase().includes(q) ||
      item.record_group.toLowerCase().includes(q) ||
      item.document_name.toLowerCase().includes(q)
    );
  });

  return (
    <>
      <input
        hidden
        type="file"
        multiple
        ref={sourceInput}
        accept=".docx,.xlsx,.md,.txt"
        onChange={(e) => e.target.files && upload(e.target.files, "source")}
      />
      <input
        hidden
        type="file"
        ref={templateInput}
        accept=".docx,.xlsx,.txt,.md"
        onChange={(e) => e.target.files && upload(e.target.files, "template")}
      />
      <div className={`app page-${page}`}>
        <div className="environment" aria-hidden="true" />
        <EnvironmentGlass environment={environment} />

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
                className={`rail-link ${!(page === "settings") && page === id ? "active" : ""}`}
                onClick={(e) => {
                  setPage(id);
                  setSidebarOpen(false);
                  if (e.detail > 0) e.currentTarget.blur();
                }}
                aria-label={label}
                aria-current={page === id ? "page" : undefined}
              >
                <Icon
                  size="var(--icon-lg)"
                  strokeWidth={
                    !(page === "settings") && page === id
                      ? "var(--icon-stroke-active)"
                      : "var(--icon-stroke)"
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

        {narrowScreen
          ? sidebarOpen && (
              <Sheet kind="navigation" onDismiss={() => setSidebarOpen(false)}>
                {sidebarContent}
              </Sheet>
            )
          : sidebarContent}

        <main className="main">
          {page === "agent" && (
            <header className="topbar">
              <button
                className="icon-button mobile-menu"
                aria-label="展开对话列表"
                onClick={() => setSidebarOpen(true)}
              >
                <Menu size="var(--icon-md)" />
              </button>
              {!narrowScreen && sidebarCollapsed && (
                <button
                  className="icon-button sidebar-expand-button"
                  aria-label="展开对话侧栏"
                  title="展开侧栏"
                  onClick={() => setSidebarCollapsed(false)}
                >
                  <PanelLeftOpen size="var(--icon-md)" />
                </button>
              )}
              <div className="breadcrumb">
                <h1>
                  {selected
                    ? currentTitle
                    : sidebarCollapsed && !narrowScreen
                      ? currentWorkspaceName
                      : "工作台"}
                </h1>
                <button
                  className="model-button"
                  onClick={() => showSettings("model")}
                >
                  <span
                    className={`status-dot ${provider?.configured ? "online" : ""}`}
                  />
                  {provider?.configured ? provider.model : "连接模型"}
                </button>
              </div>
              {tasks.length > 0 && (
                <div className="topbar-actions">
                  <button
                    className="icon-button"
                    aria-label={
                      inspector ? "收起侧边面板" : "展开参考资料与结果"
                    }
                    title={inspector ? "收起侧边面板" : "资料与结果"}
                    onClick={() => setInspector(!inspector)}
                  >
                    {inspector ? (
                      <PanelRightClose size="var(--icon-md)" />
                    ) : (
                      <PanelRightOpen size="var(--icon-md)" />
                    )}
                  </button>
                </div>
              )}
            </header>
          )}
          {error && (
            <div className="error-banner" role="alert">
              <span>{error}</span>
              <button
                className="icon-button"
                aria-label="关闭提示"
                onClick={() => setError("")}
              >
                <X size="var(--icon-md)" />
              </button>
            </div>
          )}
          {loading ? (
            <div className="loading">
              <LoaderCircle className="spin" />
              加载中…
            </div>
          ) : !workspace ? (
            <div className="loading">
              <button
                className="primary"
                onClick={() => window.location.reload()}
              >
                重试
              </button>
            </div>
          ) : page === "agent" ? (
            <>
              <div className={`thread ${tasks.length ? "" : "empty-thread"}`}>
                {!tasks.length ? (
                  <div className="personal-desk">
                    <section
                      className="desk-forms"
                      aria-labelledby="forms-title"
                    >
                      <div className="desk-heading">
                        <h2 id="forms-title">待填表格</h2>
                        {templates.length > 0 && (
                          <button
                            className="text-button"
                            disabled={uploading}
                            onClick={() => templateInput.current?.click()}
                          >
                            <Plus size="var(--icon-sm)" /> 上传表格
                          </button>
                        )}
                      </div>
                      {templates.length ? (
                        <div
                          className={`desk-form-list ${templates.length > 1 ? "desk-form-grid" : ""}`}
                        >
                          {templates.map((form) => {
                            const ext = form.name
                              .split(".")
                              .at(-1)
                              ?.toUpperCase();
                            const stem = form.name.replace(/\.[^.]+$/, "");
                            return (
                              <div
                                className={`desk-form ${templateId === form.id ? "chosen" : ""}`}
                                key={form.id}
                              >
                                <button
                                  className="desk-form-select"
                                  aria-pressed={templateId === form.id}
                                  onClick={() => {
                                    const autoPrompt = `用我的资料填写《${form.name}》`;
                                    if (templateId === form.id) {
                                      setTemplateId("");
                                      if (draft.trim() === autoPrompt) {
                                        setDraft("");
                                      }
                                      return;
                                    }
                                    const prevForm = templates.find(
                                      (t) => t.id === templateId,
                                    );
                                    setTemplateId(form.id);
                                    if (
                                      !draft.trim() ||
                                      (prevForm &&
                                        draft.trim() ===
                                          `用我的资料填写《${prevForm.name}》`)
                                    ) {
                                      setDraft(autoPrompt);
                                    }
                                    composerRef.current?.focus();
                                  }}
                                >
                                  <span className="desk-form-top">
                                    <DocBadge name={form.name} size="md" />
                                    {templateId === form.id && (
                                      <span className="chosen-check">
                                        <Check size="var(--icon-sm)" />
                                      </span>
                                    )}
                                  </span>
                                  <span className="desk-form-copy">
                                    <strong>{stem}</strong>
                                    <small>
                                      {form.doc_type || "表格模板"}
                                      {ext ? ` · ${ext}` : ""}
                                    </small>
                                  </span>
                                </button>
                                <button
                                  className="desk-original"
                                  onClick={() =>
                                    openPreview({
                                      kind: "document",
                                      id: form.id,
                                    })
                                  }
                                  aria-label={`预览 ${form.name}`}
                                >
                                  预览
                                </button>
                              </div>
                            );
                          })}
                        </div>
                      ) : (
                        <div className="desk-empty">
                          <p>可选模板，也可直接在对话里描述要填写的文件</p>
                          <button
                            className="secondary"
                            onClick={() => templateInput.current?.click()}
                          >
                            上传表格
                          </button>
                        </div>
                      )}
                    </section>
                    <section
                      className="desk-context"
                      aria-label="个人资料与常用信息"
                    >
                      <div className="desk-source-section desk-panel">
                        <div className="desk-heading">
                          <h2>
                            个人资料 <span>{sources.length}</span>
                          </h2>
                          <button onClick={() => setPage("documents")}>
                            管理
                          </button>
                        </div>
                        {sources.length ? (
                          <div className="desk-source-list">
                            {sources.slice(0, 4).map((doc) => (
                              <button
                                key={doc.id}
                                onClick={() =>
                                  openPreview({ kind: "document", id: doc.id })
                                }
                              >
                                <DocBadge name={doc.name} size="sm" />
                                <span className="desk-source-name">
                                  {doc.name.replace(/\.[^.]+$/, "")}
                                </span>
                                <small className="desk-source-tag">
                                  {doc.doc_type ||
                                    doc.name.split(".").at(-1)?.toUpperCase()}
                                </small>
                              </button>
                            ))}
                            {sources.length > 4 && (
                              <button onClick={() => setPage("documents")}>
                                <span>其余 {sources.length - 4} 份</span>
                                <ChevronRight size="var(--icon-sm)" />
                              </button>
                            )}
                          </div>
                        ) : (
                          <>
                            <p className="desk-empty-copy">暂无资料</p>
                            <div className="desk-source-actions">
                              <button
                                className="desk-add"
                                onClick={() => sourceInput.current?.click()}
                              >
                                上传资料
                              </button>
                              <button
                                className="desk-add"
                                disabled={seeding}
                                onClick={seedCampusSamples}
                              >
                                {seeding ? "导入中…" : "导入示例"}
                              </button>
                            </div>
                          </>
                        )}
                      </div>
                      <div className="desk-memory-section desk-panel">
                        <div className="desk-heading">
                          <h2>
                            常用信息 <span>{memories.length}</span>
                          </h2>
                          <button onClick={() => setPage("memories")}>
                            管理
                          </button>
                        </div>
                        {memories.length ? (
                          <div className="desk-memory-items">
                            {memories.slice(0, 2).map((memory) => (
                              <button
                                key={memory.id}
                                className="desk-memory-item"
                                onClick={() =>
                                  setMemoryEdit({
                                    id: memory.id,
                                    label: memory.label,
                                    value: memory.value,
                                    original: memory.label,
                                  })
                                }
                              >
                                <strong>{memory.label}</strong>
                                <span>{memory.value}</span>
                              </button>
                            ))}
                          </div>
                        ) : (
                          <>
                            <p className="desk-empty-copy">暂无常用信息</p>
                            <button
                              className="desk-add"
                              onClick={() =>
                                setMemoryEdit({ label: "填表偏好", value: "" })
                              }
                            >
                              添加信息
                            </button>
                          </>
                        )}
                      </div>
                    </section>
                  </div>
                ) : (
                  <div className="turns">
                    {tasks.map((task) => {
                      const durationLabel = formatDuration(
                        task.duration_ms ?? task.result?.duration_ms,
                      );
                      return (
                        <article className="turn" key={task.id}>
                          <div className="user-message">{task.request}</div>
                          <div className="assistant-header">
                            <BookOpen size="var(--icon-md)" />
                            <strong>Folio</strong>
                            {running(task) ? (
                              <span>
                                <LoaderCircle
                                  size="var(--icon-sm)"
                                  className="spin"
                                />
                                {task.status === "queued" ? "排队中" : "处理中"}
                              </span>
                            ) : (
                              durationLabel && <span>{durationLabel}</span>
                            )}
                          </div>
                          <TaskActivity
                            task={task}
                            base={base}
                            live={eventHistory[task.id]}
                            isLatest={task.id === latestTask?.id}
                          />
                          {task.result?.message ? (
                            <Markdown>
                              {typeof task.result.message === "string"
                                ? task.result.message
                                : JSON.stringify(task.result.message)}
                            </Markdown>
                          ) : running(task) ? (
                            <div className="working-message">
                              {task.id === latestTask?.id
                                ? eventHistory[task.id]?.rows
                                    .filter((e) => e.kind === "assistant_message")
                                    .map((e) =>
                                      typeof e.payload.text === "string"
                                        ? e.payload.text
                                        : "",
                                    )
                                    .join("\n") || "正在检索资料并生成内容…"
                                : "处理中…"}
                            </div>
                          ) : (
                            <div className="task-error">
                              {task.error || "未能生成回复"}
                              <button
                                className="text-button"
                                onClick={() => {
                                  setDraft(task.request);
                                  composerRef.current?.focus();
                                }}
                              >
                                重试
                              </button>
                            </div>
                          )}
                          {task.artifacts?.map((artifact) => (
                            <ArtifactRow
                              key={artifact.id}
                              artifact={artifact}
                              onPreview={() =>
                                openPreview({
                                  kind: "artifact",
                                  id: artifact.id,
                                })
                              }
                              onContinue={() => continueArtifact(artifact)}
                            />
                          ))}
                        </article>
                      );
                    })}
                    <div ref={bottomRef} />
                  </div>
                )}
              </div>
              <div className="composer-wrap">
                <div
                  className="composer"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    upload(e.dataTransfer.files, "source");
                  }}
                >
                  {!tasks.length && (
                    <div className="desk-quick-links">
                      <button
                        className="desk-other"
                        onClick={() => {
                          setTemplateId("");
                          setDraft(
                            "汇总团队成员的学号、班级、核心课成绩、竞赛奖项和电话，生成一张 Excel 表",
                          );
                          composerRef.current?.focus();
                        }}
                      >
                        <span className="chip-icon tone-sheet">
                          <FileSpreadsheet size="var(--icon-sm)" />
                        </span>
                        汇总成绩与奖项
                      </button>
                      <button
                        className="desk-other"
                        onClick={() => {
                          setTemplateId("");
                          setDraft(
                            "提取大创项目的名称、编号、级别、指导教师、经费和获奖证书编号",
                          );
                          composerRef.current?.focus();
                        }}
                      >
                        <span className="chip-icon tone-note">
                          <Sparkles size="var(--icon-sm)" />
                        </span>
                        提取项目信息
                      </button>
                      <button
                        className="desk-other"
                        onClick={() => {
                          setTemplateId("");
                          const docLabel =
                            editableDoc?.name ||
                            "大创项目立项与阶段进展报告.docx";
                          setDraft(
                            `把《${docLabel}》里的“文档助手原型”改成“Folio”，标题黑体三号居中，正文宋体小四、1.5倍行距、首行缩进2字符`,
                          );
                          composerRef.current?.focus();
                        }}
                      >
                        <span className="chip-icon tone-word">
                          <PenLine size="var(--icon-sm)" />
                        </span>
                        排版报告格式
                      </button>
                    </div>
                  )}
                  {tasks.length > 0 && templateId && (
                    <div className="attached-template">
                      <DocIcon
                        name={
                          templates.find((t) => t.id === templateId)?.name || ""
                        }
                        size="var(--icon-md)"
                      />
                      <span>
                        {templates.find((t) => t.id === templateId)?.name ||
                          "当前表格"}
                      </span>
                      <button
                        className="icon-button"
                        aria-label="移除表格"
                        onClick={() => setTemplateId("")}
                      >
                        <X size="var(--icon-sm)" />
                      </button>
                    </div>
                  )}
                  <div className="compose-row">
                    <canvas className="ornament-glass" aria-hidden="true" />
                    <div className="input-surface">
                      <button
                        className="icon-button"
                        aria-label="上传资料"
                        title="上传资料"
                        disabled={uploading}
                        onClick={() => sourceInput.current?.click()}
                      >
                        {uploading ? (
                          <LoaderCircle
                            size="var(--icon-md)"
                            className="spin"
                          />
                        ) : (
                          <Paperclip size="var(--icon-md)" />
                        )}
                      </button>
                      <textarea
                        ref={composerRef}
                        aria-label="输入指令"
                        placeholder={
                          templateId
                            ? "描述填表要求，也可以在这里点名其他表单…"
                            : "描述要填写的文件和要求，可同时填写多份表单…"
                        }
                        value={draft}
                        onChange={(e) => setDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (
                            e.key === "Enter" &&
                            !e.shiftKey &&
                            !e.nativeEvent.isComposing &&
                            window.innerWidth > 700
                          ) {
                            e.preventDefault();
                            send();
                          }
                        }}
                        rows={1}
                      />
                      {tasks.length > 0 && !templateId && (
                        <div className="template-select">
                          <FileSpreadsheet size="var(--icon-md)" />
                          <GlassSelect
                            label="选择表格"
                            value={templateId}
                            onChange={(value) =>
                              value === "upload"
                                ? templateInput.current?.click()
                                : setTemplateId(value)
                            }
                            options={[
                              { value: "", label: "选择表格" },
                              ...templates.map((t) => ({
                                value: t.id,
                                label: t.name,
                              })),
                              { value: "upload", label: "＋ 上传表格" },
                            ]}
                          />
                        </div>
                      )}
                    </div>
                    <button
                      className="send-button"
                      aria-label="发送"
                      title="发送"
                      disabled={
                        !draft.trim() || sending || !!active || uploading
                      }
                      onClick={send}
                    >
                      {sending || active ? (
                        <LoaderCircle size="var(--icon-md)" className="spin" />
                      ) : (
                        <ArrowUp size="var(--icon-md)" />
                      )}
                    </button>
                  </div>
                </div>
              </div>
            </>
          ) : page === "settings" ? (
            <SettingsPage
              initialSection={settingsSection}
              onSectionChange={setSettingsSection}
              theme={theme}
              onTheme={setTheme}
              environment={environment}
              onEnvironment={setEnvironment}
              provider={provider}
              onSaved={(config) => {
                setProvider(config);
                setNotice("已保存");
              }}
            />
          ) : page === "documents" ? (
            <section className="library page-scroll">
              <div className="page-heading">
                <h1>资料库</h1>
                <div className="heading-actions">
                  {docFilter === "extractions" ? (
                    extractions.length > 0 && (
                      <a
                        className="primary"
                        href={`${base}/extractions/export`}
                      >
                        <Download size="var(--icon-md)" />
                        导出 Excel
                      </a>
                    )
                  ) : (
                    <>
                      {!sources.length && !templates.length && (
                        <button
                          className="secondary"
                          disabled={seeding || uploading}
                          onClick={seedCampusSamples}
                        >
                          {seeding ? "导入中…" : "导入示例"}
                        </button>
                      )}
                      <button
                        className="primary"
                        disabled={uploading}
                        onClick={() =>
                          docFilter === "template"
                            ? templateInput.current?.click()
                            : sourceInput.current?.click()
                        }
                      >
                        <Upload size="var(--icon-md)" />
                        {uploading
                          ? "上传中…"
                          : docFilter === "template"
                            ? "上传表格"
                            : "上传资料"}
                      </button>
                    </>
                  )}
                </div>
              </div>
              <div className="library-toolbar">
                <div className="tabs">
                  {[
                    ["all", "全部"],
                    ["source", "资料"],
                    ["template", "表格"],
                    ["extractions", "提取记录"],
                  ].map(([id, label]) => (
                    <button
                      key={id}
                      className={docFilter === id ? "active" : ""}
                      onClick={() => setDocFilter(id)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                {(Boolean(docQuery) ||
                  (docFilter === "extractions"
                    ? extractions.length > 0
                    : docs.some(
                        (d) =>
                          !memoryDocuments.has(d.id) &&
                          (docFilter === "all" || d.role === docFilter),
                      ))) && (
                  <label className="search">
                    <Search size="var(--icon-md)" />
                    <input
                      placeholder="搜索"
                      value={docQuery}
                      onChange={(e) => setDocQuery(e.target.value)}
                    />
                  </label>
                )}
              </div>

              {docFilter === "extractions" ? (
                <div className="file-table">
                  {filteredExtractions.length > 0 ? (
                    <>
                      <div className="extraction-row extraction-head">
                        <span>字段</span>
                        <span>内容</span>
                        <span>类型</span>
                        <span>来源</span>
                        <span />
                      </div>
                      {filteredExtractions.map((rec) => (
                        <div className="extraction-row" key={rec.id}>
                          <div className="extraction-field">
                            <strong>{rec.field_name}</strong>
                            {rec.record_group && (
                              <small>{rec.record_group}</small>
                            )}
                          </div>
                          <div className="extraction-value">
                            {rec.field_value}
                          </div>
                          <div>
                            <span className="type-pill">
                              {dataTypeNames[rec.data_type] || rec.data_type}
                            </span>
                          </div>
                          {rec.document_id === "task_input" ? (
                            <span className="extraction-source" title={rec.quote}>
                              <MessageSquare size="var(--icon-sm)" />
                              本次指令
                            </span>
                          ) : (
                            <button
                              className="extraction-source"
                              title={rec.quote}
                              onClick={() =>
                                openPreview({
                                  kind: "document",
                                  id: rec.document_id,
                                  address: rec.address,
                                })
                              }
                            >
                              <FileText size="var(--icon-sm)" />
                              <span>{rec.document_name}</span>
                            </button>
                          )}
                          <button
                            className="icon-button row-delete"
                            aria-label={`删除 ${rec.field_name}`}
                            title="删除"
                            onClick={() => removeExtraction(rec.id)}
                          >
                            <Trash2 size="var(--icon-sm)" />
                          </button>
                        </div>
                      ))}
                    </>
                  ) : (
                    <div className="table-empty">
                      {extractions.length ? "无匹配记录" : "暂无提取记录"}
                    </div>
                  )}
                </div>
              ) : (
                <div className="file-table">
                  {filteredDocs.length > 0 && (
                    <div className="file-table-head with-actions">
                      <span>文件名</span>
                      <span>类别</span>
                      <span>格式</span>
                      <span />
                    </div>
                  )}
                  {filteredDocs.map((doc) => (
                    <div
                      className="file-row-entry"
                      key={doc.id}
                      onClick={(event) => {
                        if (!(event.target as Element).closest("button")) {
                          openPreview({ kind: "document", id: doc.id });
                        }
                      }}
                    >
                      <button
                        className="file-row-main"
                        onClick={() =>
                          openPreview({ kind: "document", id: doc.id })
                        }
                      >
                        <DocBadge name={doc.name} size="sm" />
                        <span className="file-row-meta">
                          <strong>{doc.name}</strong>
                        </span>
                      </button>
                      <span className="doc-category">
                        {doc.doc_type ||
                          (doc.role === "template" ? "表格模板" : "资料")}
                      </span>
                      <span className="doc-format">
                        {doc.name.split(".").at(-1)?.toUpperCase()}
                      </span>
                      <button
                        className="icon-button row-delete"
                        aria-label={`删除 ${doc.name}`}
                        title="删除"
                        disabled={!!active || !!deleting}
                        onClick={() => deleteDocument(doc)}
                      >
                        <Trash2 size="var(--icon-sm)" />
                      </button>
                    </div>
                  ))}
                  {!filteredDocs.length && (
                    <div className="table-empty">
                      {docs.length ? "无匹配文件" : "暂无文件"}
                    </div>
                  )}
                </div>
              )}
            </section>
          ) : (
            <section className="memory-page page-scroll">
              <div className="page-heading">
                <h1>常用信息</h1>
                <button
                  className="primary"
                  onClick={() => setMemoryEdit({ label: "", value: "" })}
                >
                  <Plus size="var(--icon-md)" />
                  添加
                </button>
              </div>
              {memories.length ? (
                <div className="memory-list">
                  {memories.map((memory) => (
                    <button
                      key={memory.id}
                      className="memory-row"
                      onClick={() =>
                        setMemoryEdit({
                          id: memory.id,
                          label: memory.label,
                          value: memory.value,
                          original: memory.label,
                        })
                      }
                    >
                      <strong>{memory.label}</strong>
                      <p>{memory.value}</p>
                      <span>
                        编辑 <ChevronRight size="var(--icon-sm)" />
                      </span>
                    </button>
                  ))}
                </div>
              ) : (
                <div className="table-empty">暂无常用信息</div>
              )}
            </section>
          )}
        </main>

        {workspaceCreating !== null && (
          <Sheet
            onDismiss={() => setWorkspaceCreating(null)}
            busy={workspaceSaving}
          >
            <form
              className="dialog"
              role="dialog"
              aria-modal="true"
              aria-label="新建空间"
              onSubmit={createWorkspaceSubmit}
            >
              <div className="dialog-heading">
                <h2>新建空间</h2>
                <button
                  type="button"
                  className="icon-button"
                  aria-label="关闭"
                  disabled={workspaceSaving}
                  onClick={() => setWorkspaceCreating(null)}
                >
                  <X size="var(--icon-md)" />
                </button>
              </div>
              <div className="sheet-body">
                <label>
                  名称
                  <input
                    required
                    data-autofocus
                    maxLength={100}
                    disabled={workspaceSaving}
                    placeholder="空间名称"
                    value={workspaceCreating}
                    onChange={(e) => setWorkspaceCreating(e.target.value)}
                  />
                </label>
                {workspaceError && (
                  <p className="inline-error" role="alert">
                    {workspaceError}
                  </p>
                )}
              </div>
              <div className="dialog-actions">
                <button
                  type="button"
                  className="secondary"
                  disabled={workspaceSaving}
                  onClick={() => setWorkspaceCreating(null)}
                >
                  取消
                </button>
                <button
                  type="submit"
                  className="primary"
                  disabled={workspaceSaving || !workspaceCreating.trim()}
                >
                  {workspaceSaving && (
                    <LoaderCircle size="var(--icon-md)" className="spin" />
                  )}
                  创建
                </button>
              </div>
            </form>
          </Sheet>
        )}

        {supplement && (
          <Sheet onDismiss={cancelSupplement} busy={supplementSaving}>
            <form
              className="dialog"
              role="dialog"
              aria-modal="true"
              aria-label="补全信息"
              onSubmit={saveSupplement}
            >
              <div className="dialog-heading">
                <h2>补全信息</h2>
                <button
                  type="button"
                  className="icon-button"
                  aria-label="关闭"
                  disabled={supplementSaving}
                  onClick={cancelSupplement}
                >
                  <X size="var(--icon-md)" />
                </button>
              </div>
              <div className="sheet-body">
                <p className="sheet-context">{supplement.name}</p>
                {!!supplement.report.missing?.length && (
                  <>
                    <label>
                      待补数据
                      <textarea
                        data-autofocus
                        rows={5}
                        required
                        disabled={supplementSaving}
                        maxLength={12000}
                        value={supplementText}
                        onChange={(e) => setSupplementText(e.target.value)}
                      />
                    </label>
                    <p className="form-intro">
                      保存为参考资料，返回对话后可发送续填指令
                    </p>
                  </>
                )}
                {!!supplement.report.notices?.length && (
                  <section
                    className="missing-fields"
                    aria-label="口径与风险提示"
                  >
                    <h3>口径与风险提示</h3>
                    {supplement.report.notices.map((notice) => (
                      <p key={notice}>{notice}</p>
                    ))}
                  </section>
                )}
                {supplementError && (
                  <p className="task-error" role="alert">
                    {supplementError}
                  </p>
                )}
              </div>
              <div className="dialog-actions">
                <button
                  type="button"
                  className="secondary"
                  disabled={supplementSaving}
                  onClick={cancelSupplement}
                >
                  {supplement.report.missing?.length ? "取消" : "关闭"}
                </button>
                {!!supplement.report.missing?.length && (
                  <button
                    type="submit"
                    className="primary"
                    disabled={supplementSaving || !supplementText.trim()}
                  >
                    {supplementSaving ? "保存中…" : "保存并返回对话"}
                  </button>
                )}
              </div>
            </form>
          </Sheet>
        )}

        {page === "agent" &&
          inspector &&
          !target &&
          !memoryEdit &&
          !supplement &&
          workspaceCreating === null && (
            <Sheet kind="inspector" onDismiss={() => setInspector(false)}>
              <aside
                className="inspector"
                role="dialog"
                aria-modal="true"
                aria-label="资料与结果"
              >
                <div className="inspector-header">
                  <h2>资料与结果</h2>
                  <button
                    className="icon-button"
                    aria-label="关闭面板"
                    onClick={() => setInspector(false)}
                  >
                    <X size="var(--icon-md)" />
                  </button>
                </div>
                <div className="inspector-tabs">
                  <button
                    className={inspectorTab === "sources" ? "active" : ""}
                    onClick={() => setInspectorTab("sources")}
                  >
                    资料 <span>{sources.length + templates.length}</span>
                  </button>
                  <button
                    className={inspectorTab === "outputs" ? "active" : ""}
                    onClick={() => setInspectorTab("outputs")}
                  >
                    生成文件 <span>{outputs.length}</span>
                  </button>
                </div>
                <div className="inspector-content">
                  {inspectorTab === "sources" ? (
                    <>
                      {templates.length > 0 && (
                        <>
                          <div className="section-caption">待填表格</div>
                          {templates.map((doc) => (
                            <button
                              key={doc.id}
                              className={`inspector-file ${templateId === doc.id ? "chosen" : ""}`}
                              onClick={() =>
                                openPreview({ kind: "document", id: doc.id })
                              }
                            >
                              <span className="file-symbol">
                                <DocIcon name={doc.name} />
                              </span>
                              <span>{doc.name}</span>
                              {templateId === doc.id && (
                                <Check size="var(--icon-sm)" />
                              )}
                            </button>
                          ))}
                        </>
                      )}
                      <div className="section-caption">个人资料</div>
                      {docs
                        .filter(
                          (d) =>
                            d.role === "source" && !memoryDocuments.has(d.id),
                        )
                        .map((doc) => (
                          <button
                            key={doc.id}
                            className="inspector-file"
                            onClick={() =>
                              openPreview({ kind: "document", id: doc.id })
                            }
                          >
                            <span className="file-symbol">
                              <DocIcon name={doc.name} />
                            </span>
                            <span>{doc.name}</span>
                            <ChevronRight size="var(--icon-sm)" />
                          </button>
                        ))}
                      {!sources.length && (
                        <p className="panel-empty">暂无资料</p>
                      )}
                    </>
                  ) : outputs.length ? (
                    outputs.map((a) => (
                      <ArtifactRow
                        key={a.id}
                        artifact={a}
                        onContinue={() => continueArtifact(a)}
                        onPreview={() =>
                          openPreview({ kind: "artifact", id: a.id })
                        }
                      />
                    ))
                  ) : (
                    <div className="panel-empty">
                      <Files
                        size="var(--icon-xl)"
                        strokeWidth="var(--icon-stroke)"
                      />
                      <p>暂无生成文件</p>
                    </div>
                  )}
                </div>
              </aside>
            </Sheet>
          )}

        {notice && (
          <div className="toast" role="status">
            <Check size="var(--icon-md)" />
            {notice}
          </div>
        )}
        {memoryEdit && (
          <Sheet onDismiss={() => setMemoryEdit(null)} busy={memorySaving}>
            <form
              className="dialog"
              role="dialog"
              aria-modal="true"
              aria-label="常用信息"
              onSubmit={saveMemory}
            >
              <div className="dialog-heading">
                <h2>常用信息</h2>
                <button
                  type="button"
                  className="icon-button"
                  aria-label="关闭"
                  disabled={memorySaving}
                  onClick={() => setMemoryEdit(null)}
                >
                  <X size="var(--icon-md)" />
                </button>
              </div>
              <div className="sheet-body">
                <label>
                  名称
                  <input
                    required
                    disabled={memorySaving}
                    maxLength={80}
                    data-autofocus
                    placeholder="如：学号、邮箱、填表偏好"
                    value={memoryEdit.label}
                    readOnly={!!memoryEdit.original}
                    onChange={(e) =>
                      setMemoryEdit({ ...memoryEdit, label: e.target.value })
                    }
                  />
                </label>
                <label>
                  内容
                  <textarea
                    required
                    disabled={memorySaving}
                    rows={4}
                    maxLength={4000}
                    value={memoryEdit.value}
                    onChange={(e) =>
                      setMemoryEdit({ ...memoryEdit, value: e.target.value })
                    }
                    placeholder="具体内容…"
                  />
                </label>
                {memoryError && (
                  <p className="inline-error" role="alert">
                    {memoryError}
                  </p>
                )}
              </div>
              <div className="dialog-actions">
                {memoryEdit.id && (
                  <button
                    type="button"
                    className="danger-button"
                    disabled={memorySaving}
                    onClick={removeMemory}
                  >
                    <Trash2 size="var(--icon-sm)" />
                    删除
                  </button>
                )}
                <button
                  type="button"
                  className="secondary"
                  disabled={memorySaving}
                  onClick={() => setMemoryEdit(null)}
                >
                  取消
                </button>
                <button
                  className="primary"
                  type="submit"
                  disabled={memorySaving}
                >
                  {memorySaving && (
                    <LoaderCircle size="var(--icon-md)" className="spin" />
                  )}
                  保存
                </button>
              </div>
            </form>
          </Sheet>
        )}
        {target && (
          <Sheet kind="preview" onDismiss={() => setTarget(null)}>
            <section
              className="preview-dialog"
              role="dialog"
              aria-modal="true"
              aria-label="预览"
            >
              <div className="dialog-heading">
                {returnTarget && (
                  <button
                    className="icon-button"
                    aria-label="返回"
                    onClick={() => openPreview(returnTarget)}
                  >
                    <ArrowLeft size="var(--icon-md)" />
                  </button>
                )}
                <div>
                  <h2>{preview?.name || "加载中…"}</h2>
                </div>
                <button
                  className="icon-button"
                  aria-label="关闭预览"
                  onClick={() => setTarget(null)}
                >
                  <X size="var(--icon-md)" />
                </button>
              </div>
              {preview?.report && (
                <div
                  className="preview-tabs"
                  role="group"
                  aria-label="视图切换"
                >
                  <button
                    aria-pressed={previewTab === "evidence"}
                    onClick={() => setPreviewTab("evidence")}
                  >
                    {preview.report.operations?.length ? "修改记录" : "来源"}
                  </button>
                  <button
                    aria-pressed={previewTab === "content"}
                    onClick={() => setPreviewTab("content")}
                  >
                    正文
                  </button>
                </div>
              )}
              <div className="preview-scroll">
                {previewError ? (
                  <p role="alert" className="inline-error">
                    {previewError}
                  </p>
                ) : !preview ? (
                  <div className="loading">
                    <LoaderCircle className="spin" />
                    加载中…
                  </div>
                ) : (
                  <>
                    {preview.report && previewTab === "evidence" && (
                      <div className="evidence-report">
                        {preview.report.operations?.length ? (
                          <div className="operation-list">
                            {preview.report.operations.map((op, idx) => (
                              <div className="operation-item" key={idx}>
                                <Check size="var(--icon-sm)" />
                                <span>{op}</span>
                              </div>
                            ))}
                          </div>
                        ) : (
                          (
                            preview.report.patches ||
                            preview.report.fields ||
                            []
                          ).map((patch, i) => (
                            <div className="evidence-row" key={i}>
                              <div className="evidence-head">
                                <code>
                                  {patch.record_group
                                    ? `${patch.record_group} · ${addressLabel(patch.address)}`
                                    : addressLabel(patch.address)}
                                </code>
                                {patch.data_type && (
                                  <span className="type-pill">
                                    {dataTypeNames[patch.data_type] ||
                                      patch.data_type}
                                  </span>
                                )}
                              </div>
                              <p>{String(patch.value)}</p>
                              {patch.explanation && (
                                <small>{patch.explanation}</small>
                              )}
                              {patch.sources.map((source, si) =>
                                source.document_id === "task_input" ? (
                                  <div className="citation" key={si}>
                                    <MessageSquare size="var(--icon-sm)" />
                                    <span>
                                      本次指令<q>{source.quote}</q>
                                    </span>
                                  </div>
                                ) : (
                                  <button
                                    key={si}
                                    className="citation"
                                    onClick={() =>
                                      openPreview(
                                        {
                                          kind: "document",
                                          id: source.document_id,
                                          address: source.address,
                                        },
                                        target,
                                      )
                                    }
                                  >
                                    <FileText size="var(--icon-sm)" />
                                    <span>
                                      {docs.find(
                                        (d) => d.id === source.document_id,
                                      )?.name || "资料"}
                                      <q>{source.quote}</q>
                                    </span>
                                    <ChevronRight size="var(--icon-sm)" />
                                  </button>
                                ),
                              )}
                            </div>
                          ))
                        )}
                        {!!preview.report.missing?.length && (
                          <div className="missing-fields">
                            <div className="desk-heading">
                              <h3>待补数据</h3>
                              <button
                                onClick={() =>
                                  continueArtifact({
                                    name: preview.name,
                                    report: preview.report!,
                                  })
                                }
                              >
                                补全
                              </button>
                            </div>
                            {preview.report.missing.map((m) => (
                              <p key={m}>{m}</p>
                            ))}
                          </div>
                        )}
                        {!!preview.report.notices?.length && (
                          <section
                            className="missing-fields"
                            aria-label="口径与风险提示"
                          >
                            <h3>口径与风险提示</h3>
                            {preview.report.notices.map((notice) => (
                              <p key={notice}>{notice}</p>
                            ))}
                          </section>
                        )}
                      </div>
                    )}
                    {(!preview.report || previewTab === "content") &&
                      (preview.blocks.length ? (
                        <DocumentContent
                          blocks={preview.blocks}
                          highlighted={target.address}
                        />
                      ) : (
                        <p className="panel-empty">无内容</p>
                      ))}
                  </>
                )}
              </div>
              <div className="preview-footer">
                <div>
                  {preview && preview.total > 50 && (
                    <>
                      <button
                        className="icon-button"
                        aria-label="上一页"
                        disabled={(preview.offset ?? offset) === 0}
                        onClick={() =>
                          setOffset(
                            Math.max(0, (preview.offset ?? offset) - 50),
                          )
                        }
                      >
                        <ChevronLeft size="var(--icon-md)" />
                      </button>
                      <span>
                        {(preview.offset ?? offset) + 1}–
                        {Math.min(
                          (preview.offset ?? offset) + 50,
                          preview.total,
                        )}{" "}
                        / {preview.total}
                      </span>
                      <button
                        className="icon-button"
                        aria-label="下一页"
                        disabled={
                          (preview.offset ?? offset) + 50 >= preview.total
                        }
                        onClick={() =>
                          setOffset((preview.offset ?? offset) + 50)
                        }
                      >
                        <ChevronRight size="var(--icon-md)" />
                      </button>
                    </>
                  )}
                </div>
                {target.kind === "document" &&
                docs.find((d) => d.id === target.id)?.role === "template" ? (
                  <button
                    className="primary"
                    onClick={() => {
                      focusComposerNext.current = true;
                      setTemplateId(target.id);
                      setInspector(false);
                      setPage("agent");
                      setTarget(null);
                      if (!draft) setDraft("用我的资料填写这张表");
                      composerRef.current?.focus();
                    }}
                  >
                    填写此表 <ArrowUp size="var(--icon-md)" />
                  </button>
                ) : target.kind === "artifact" ? (
                  <a
                    className="primary"
                    href={`${base}/artifacts/${target.id}/download`}
                  >
                    <Download size="var(--icon-md)" />
                    下载
                  </a>
                ) : (
                  <a
                    className="secondary"
                    href={`${base}/documents/${target.id}/download`}
                  >
                    <Download size="var(--icon-md)" />
                    下载原文件
                  </a>
                )}
              </div>
            </section>
          </Sheet>
        )}
      </div>
    </>
  );
}

function ArtifactRow({
  artifact,
  onPreview,
  onContinue,
}: {
  artifact: Artifact;
  onPreview: () => void;
  onContinue: () => void;
}) {
  const fields = artifact.report.patches ?? artifact.report.fields ?? [];
  const count = fields.length;
  const operationsCount = artifact.report.operations?.length || 0;
  const sourceCount = new Set(
    fields.flatMap((field) =>
      field.sources.map((source) => source.document_id),
    ),
  ).size;
  const missing = artifact.report.missing?.length || 0;
  const notices = artifact.report.notices?.length || 0;

  let summary = "查看";
  if (operationsCount > 0) {
    summary = `${operationsCount} 处修改`;
  } else if (artifact.report.fields?.length) {
    summary = `${count} 项字段`;
  } else if (count > 0) {
    summary = `${count} 项${sourceCount ? ` · ${sourceCount} 份来源` : ""}`;
  }
  if (missing) summary += ` · ${missing} 项待补`;

  return (
    <div className="artifact">
      <button className="artifact-main" onClick={onPreview}>
        <DocBadge name={artifact.name} size="md" />
        <span>
          <strong>{artifact.name}</strong>
          <small>{summary}</small>
        </span>
      </button>
      {(missing > 0 || notices > 0) && (
        <button className="artifact-continue" onClick={onContinue}>
          {missing ? "补全信息" : "查看提示"}
        </button>
      )}
      <a
        className="icon-button"
        href={artifact.download_url}
        aria-label={`下载 ${artifact.name}`}
      >
        <ArrowDown size="var(--icon-md)" />
      </a>
    </div>
  );
}

function TaskActivity({
  task,
  base,
  live,
  isLatest,
}: {
  task: Task;
  base: string;
  live?: TaskEventHistory;
  isLatest: boolean;
}) {
  const [history, setHistory] = useState<TaskEvent[] | null>(null);
  const [error, setError] = useState("");
  const loading = useRef(false);
  const rows = history ?? live?.rows ?? [];
  const loaded = history !== null || live?.complete;
  async function load() {
    if (isLatest || loaded || loading.current) return;
    loading.current = true;
    setError("");
    try {
      const all: TaskEvent[] = [];
      let after = 0;
      while (true) {
        const page = await api<TaskEvent[]>(
          `${base}/tasks/${task.id}/events?after=${after}`,
        );
        all.push(...page);
        if (page.length < eventPageSize) break;
        after = page.at(-1)!.seq;
      }
      setHistory(all);
    } catch (e) {
      setError(e instanceof Error ? e.message : "无法加载执行记录");
    } finally {
      loading.current = false;
    }
  }
  return (
    <details
      className="activity"
      open={running(task)}
      onToggle={(e) => {
        if (e.currentTarget.open) load();
      }}
    >
      <summary>
        {running(task) ? "处理中…" : "执行记录"}
        {rows.length > 0 && (
          <span>{rows.filter((e) => e.kind === "tool_end").length} 步</span>
        )}
      </summary>
      <div>
        {rows
          .filter((e) =>
            ["tool_start", "tool_error", "delegation"].includes(e.kind),
          )
          .map((e) => (
            <div
              key={e.seq}
              className={`activity-row ${e.kind === "tool_error" ? "activity-error" : ""}`}
            >
              {e.kind === "delegation" ? (
                <BrainCircuit size="var(--icon-sm)" />
              ) : e.kind === "tool_error" ? (
                <X size="var(--icon-sm)" />
              ) : rows.some(
                  (done) =>
                    done.kind === "tool_end" &&
                    done.seq > e.seq &&
                    (e.payload.call_id
                      ? done.payload.call_id === e.payload.call_id
                      : done.payload.name === e.payload.name &&
                        done.payload.actor === e.payload.actor),
                ) ? (
                <Check size="var(--icon-sm)" />
              ) : (
                <Circle size="var(--icon-sm)" />
              )}
              <span>
                {e.kind === "delegation"
                  ? agentNames[e.payload.subagent_type || ""] ||
                    e.payload.subagent_type
                  : e.kind === "tool_error"
                    ? e.payload.error
                    : [
                        toolNames[e.payload.name || ""] || e.payload.name,
                        e.payload.summary,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
              </span>
              {e.payload.actor && e.payload.actor !== "folio" && (
                <small>{agentNames[e.payload.actor]}</small>
              )}
            </div>
          ))}
        {loaded &&
          !rows.some((e) => ["tool_start", "delegation"].includes(e.kind)) && (
            <p>未调用工具</p>
          )}
        {error && <p className="inline-error">{error}</p>}
      </div>
    </details>
  );
}

function SettingsPage({
  initialSection,
  onSectionChange,
  theme,
  onTheme,
  environment,
  onEnvironment,
  provider,
  onSaved,
}: {
  initialSection: "appearance" | "model";
  onSectionChange: (section: "appearance" | "model") => void;
  theme: string;
  onTheme: (theme: string) => void;
  environment: string;
  onEnvironment: (environment: string) => void;
  provider: Provider | null;
  onSaved: (p: Provider) => void;
}) {
  const section = initialSection;
  const [model, setModel] = useState(provider?.model || "deepseek-chat");
  const [url, setUrl] = useState(
    provider?.base_url || "https://api.deepseek.com",
  );
  const [key, setKey] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [modelError, setModelError] = useState("");
  const [modelPickerOpen, setModelPickerOpen] = useState(false);
  const modelQuery = model.trim().toLocaleLowerCase();
  const matchingModels = [...models].sort((left, right) => {
    const rank = (item: string) => {
      const value = item.toLocaleLowerCase();
      if (!modelQuery) return 1;
      if (value === modelQuery) return 0;
      if (value.startsWith(modelQuery)) return 1;
      if (value.includes(modelQuery)) return 2;
      return 3;
    };
    return rank(left) - rank(right);
  });
  async function fetchModels() {
    setLoadingModels(true);
    setModelError("");
    try {
      const result = await api<ModelList>(
        "/api/settings/models",
        json("POST", { base_url: url, api_key: key }),
      );
      setModels(result.models);
      if (result.models.length) {
        setModelPickerOpen(true);
      } else {
        setModelError("未返回可用模型");
      }
    } catch (e) {
      setModelError(e instanceof Error ? e.message : "获取失败");
    } finally {
      setLoadingModels(false);
    }
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (section !== "model") return;
    setSaving(true);
    setError("");
    try {
      onSaved(
        await api<Provider>(
          "/api/settings",
          json("PUT", { model, base_url: url, api_key: key }),
        ),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }
  return (
    <form
      className="settings-page page-scroll"
      aria-label="设置"
      onSubmit={save}
    >
      <div className="page-heading">
        <h1>设置</h1>
      </div>
      <div className="settings-tabs" role="group" aria-label="设置分类">
        <button
          type="button"
          disabled={saving}
          aria-pressed={section === "appearance"}
          onClick={() => onSectionChange("appearance")}
        >
          外观
        </button>
        <button
          type="button"
          disabled={saving}
          aria-pressed={section === "model"}
          onClick={() => onSectionChange("model")}
        >
          模型
        </button>
      </div>
      {section === "appearance" ? (
        <>
          <div className="settings-fields">
            <div className="appearance-setting">
              <span>主题</span>
              <div
                className="appearance-segments"
                role="group"
                aria-label="主题"
              >
                {[
                  { value: "system", label: "跟随系统" },
                  { value: "light", label: "浅色" },
                  { value: "dark", label: "深色" },
                ].map((option) => (
                  <button
                    type="button"
                    key={option.value}
                    aria-pressed={theme === option.value}
                    onClick={() => onTheme(option.value)}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>
            <div
              className="environment-picker"
              role="group"
              aria-labelledby="environment-label"
            >
              <span id="environment-label" className="environment-label">
                背景
              </span>
              <div className="environment-options">
                {[
                  {
                    id: "meeting",
                    name: "窗边会议室",
                    image: "/environments/office-lounge.jpg",
                  },
                  {
                    id: "corridor",
                    name: "玻璃办公区",
                    image: "/environments/office-loft.jpg",
                  },
                ].map((scene) => (
                  <button
                    type="button"
                    key={scene.id}
                    aria-pressed={environment === scene.id}
                    onClick={() => onEnvironment(scene.id)}
                  >
                    <img src={scene.image} alt="" />
                    <span>
                      {scene.name}
                      {environment === scene.id && (
                        <Check size="var(--icon-sm)" />
                      )}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </>
      ) : (
        <>
          <div className="settings-fields">
            <label>
              接口地址
              <input
                required
                disabled={saving || loadingModels}
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://api.deepseek.com"
              />
            </label>
            <label>
              API Key
              <input
                type="password"
                disabled={saving || loadingModels}
                autoComplete="off"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                placeholder={
                  provider?.configured ? "已保存，留空不变" : "sk-..."
                }
              />
            </label>
            <label>
              模型
              <div className="model-picker">
                <div className="model-combobox">
                  <input
                    required
                    disabled={saving || loadingModels}
                    value={model}
                    aria-haspopup={models.length ? "listbox" : undefined}
                    aria-expanded={models.length ? modelPickerOpen : undefined}
                    onFocus={() => models.length && setModelPickerOpen(true)}
                    onBlur={() =>
                      window.setTimeout(() => setModelPickerOpen(false), 120)
                    }
                    onChange={(e) => {
                      setModel(e.target.value);
                    }}
                    placeholder="deepseek-chat"
                  />
                  {models.length > 0 && (
                    <button
                      type="button"
                      className="model-toggle"
                      aria-label="展开模型列表"
                      aria-expanded={modelPickerOpen}
                      disabled={saving || loadingModels}
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => setModelPickerOpen((open) => !open)}
                    >
                      <ChevronDown size="var(--icon-sm)" />
                    </button>
                  )}
                  {modelPickerOpen && models.length > 0 && (
                    <div
                      className="model-suggestions"
                      role="listbox"
                      aria-label="可用模型"
                    >
                      {matchingModels.map((item) => (
                        <button
                          type="button"
                          key={item}
                          role="option"
                          aria-selected={item.toLocaleLowerCase() === modelQuery}
                          onMouseDown={(event) => event.preventDefault()}
                          onClick={() => {
                            setModel(item);
                            setModelPickerOpen(false);
                          }}
                        >
                          {item}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  className="secondary model-fetch"
                  disabled={saving || loadingModels || !url.trim()}
                  onClick={fetchModels}
                >
                  {loadingModels && (
                    <LoaderCircle className="spin" size="var(--icon-sm)" />
                  )}
                  {loadingModels ? "获取中" : "获取列表"}
                </button>
              </div>
            </label>
            {modelError && (
              <p className="inline-error" role="alert">
                {modelError}
              </p>
            )}
            {error && (
              <p className="inline-error" role="alert">
                {error}
              </p>
            )}
          </div>
          <div className="dialog-actions">
            <button
              type="submit"
              className="primary"
              disabled={saving || loadingModels}
            >
              {saving && (
                <LoaderCircle size="var(--icon-md)" className="spin" />
              )}
              保存
            </button>
          </div>
        </>
      )}
    </form>
  );
}
