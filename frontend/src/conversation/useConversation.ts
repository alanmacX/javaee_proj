import {
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import {
  json,
  type Artifact,
  type Conversation,
  type Provider,
  type Task,
} from "../api";
import {
  workspaceRequest,
  type WorkspaceScope,
} from "../workspace/useWorkspaceDirectory";
import { running } from "./taskEvents";
import { useTaskStream } from "./useTaskStream";

type Options = {
  scope: WorkspaceScope;
  conversations: Conversation[];
  setConversations: Dispatch<SetStateAction<Conversation[]>>;
  loading: boolean;
  provider: Provider | null;
  showModelSettings: () => void;
  fail: (error: unknown) => void;
  clearError: () => void;
  refreshResources: () => Promise<void>;
};

export function useConversation({
  scope,
  conversations,
  setConversations,
  loading,
  provider,
  showModelSettings,
  fail,
  clearError,
  refreshResources,
}: Options) {
  const [selected, setSelected] = useState("");
  const [tasks, setTasks] = useState<Task[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [stoppingIds, setStoppingIds] = useState<string[]>([]);
  const [removalTarget, setRemovalTarget] = useState<Conversation | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removalError, setRemovalError] = useState("");
  const restored = useRef(false);
  const currentConversation = useRef("");
  const freshConversation = useRef("");
  const conversationKey = `folio.conversation.${scope.id}`;
  const active = tasks.find(running);
  const stopping = !!active && stoppingIds.includes(active.id);
  const latestTask = tasks.at(-1);
  const outputs = tasks.flatMap((task) => task.artifacts || []);
  const currentTitle =
    conversations.find((item) => item.id === selected)?.title || "新对话";

  const { eventHistory, resetEvents } = useTaskStream({
    scope,
    conversationId: selected,
    latestTask,
    refreshResources,
    fail,
    onTask: updateTask,
    onRunning: (taskId) =>
      setTasks((old) =>
        old.map((task) =>
          task.id === taskId && running(task)
            ? { ...task, status: "running" }
            : task,
        ),
      ),
    onTitle: (updated) =>
      setConversations((old) =>
        old.map((item) =>
          item.id === updated.id ? { ...item, title: updated.title } : item,
        ),
      ),
  });

  function clearStopping(taskId: string) {
    setStoppingIds((old) =>
      old.includes(taskId) ? old.filter((id) => id !== taskId) : old,
    );
  }

  function updateTask(updated: Task) {
    if (!running(updated)) clearStopping(updated.id);
    setTasks((old) =>
      old.map((task) =>
        task.id === updated.id && (running(task) || !running(updated))
          ? updated
          : task,
      ),
    );
  }

  function publishArtifact(artifact: Artifact) {
    const previous = new Set(artifact.versions?.map(({ id }) => id) ?? []);
    if (artifact.report.parent_artifact_id)
      previous.add(artifact.report.parent_artifact_id);
    setTasks((old) =>
      old.map((task) =>
        task.artifacts?.some(({ id }) => previous.has(id))
          ? {
              ...task,
              artifacts: task.artifacts.map((file) =>
                previous.has(file.id) ? artifact : file,
              ),
            }
          : task,
      ),
    );
  }

  useEffect(() => {
    if (restored.current || loading || scope.signal.aborted) return;
    restored.current = true;
    const saved = localStorage.getItem(conversationKey);
    const session = conversations.find((item) => item.id === saved);
    if (!session) return;
    currentConversation.current = session.id;
    setSelected(session.id);
    setTemplateId(session.template_id || "");
  }, [conversationKey, conversations, loading, scope]);

  useEffect(() => {
    if (!selected || scope.signal.aborted) return;
    if (freshConversation.current === selected) {
      freshConversation.current = "";
      return;
    }
    const controller = new AbortController();
    const current = () =>
      !controller.signal.aborted &&
      !scope.signal.aborted &&
      currentConversation.current === selected;
    workspaceRequest<Conversation>(scope, `/conversations/${selected}`, {
      signal: controller.signal,
    })
      .then((session) => {
        if (!current()) return;
        setTasks((local) => {
          const history = session.tasks || [];
          const live = new Map(local.map((task) => [task.id, task]));
          const merged = history.map((task) => {
            const newer = live.get(task.id);
            live.delete(task.id);
            return newer && (!running(newer) || running(task)) ? newer : task;
          });
          return [...merged, ...live.values()];
        });
      })
      .catch((error: unknown) => {
        if (current()) fail(error);
      });
    return () => controller.abort();
  }, [scope, selected, fail]);

  function selectConversation(conversation?: Conversation) {
    const id = conversation?.id ?? "";
    currentConversation.current = id;
    if (id) localStorage.setItem(conversationKey, id);
    else localStorage.removeItem(conversationKey);
    setSelected(id);
    setTasks([]);
    resetEvents();
    setTemplateId(conversation?.template_id || "");
    setDraft("");
    clearError();
  }

  function requestRemoval(conversation: Conversation) {
    setRemovalTarget(conversation);
    setRemovalError("");
  }

  function cancelRemoval() {
    if (!removing) setRemovalTarget(null);
  }

  async function confirmRemoval() {
    if (!removalTarget || removing || sending || scope.signal.aborted) return;
    const { id } = removalTarget;
    setRemoving(true);
    setRemovalError("");
    try {
      await workspaceRequest(scope, `/conversations/${id}`, {
        method: "DELETE",
      });
      if (scope.signal.aborted) return;
      if (currentConversation.current === id) selectConversation();
      setConversations((old) => old.filter((item) => item.id !== id));
      setRemovalTarget(null);
    } catch (error) {
      if (!scope.signal.aborted) {
        setRemovalError(error instanceof Error ? error.message : "删除失败");
      }
    } finally {
      if (!scope.signal.aborted) setRemoving(false);
    }
  }

  function forgetTemplate(id: string) {
    setTemplateId((old) => (old === id ? "" : old));
    setConversations((old) =>
      old.map((session) =>
        session.template_id === id
          ? { ...session, template_id: null }
          : session,
      ),
    );
  }

  async function send() {
    if (!draft.trim() || sending || active || scope.signal.aborted) return;
    if (!provider?.configured) {
      showModelSettings();
      return;
    }
    setSending(true);
    clearError();
    try {
      let id = selected;
      if (!id) {
        const conversation = await workspaceRequest<Conversation>(
          scope,
          "/conversations",
          json("POST", { name: "新对话" }),
        );
        if (scope.signal.aborted) return;
        id = conversation.id;
        freshConversation.current = id;
        currentConversation.current = id;
        localStorage.setItem(conversationKey, id);
        setSelected(id);
        setConversations((old) => [conversation, ...old]);
      }
      const task = await workspaceRequest<Task>(
        scope,
        "/tasks",
        json("POST", {
          instruction: draft.trim(),
          template_id: templateId || null,
          clear_template: !templateId,
          conversation_id: id,
        }),
      );
      if (scope.signal.aborted) return;
      setTasks((old) => [
        ...old.filter((item) => item.id !== task.id),
        { ...task, artifacts: [] },
      ]);
      const title = task.conversation_title;
      if (title)
        setConversations((old) =>
          old.map((item) => (item.id === id ? { ...item, title } : item)),
        );
      setDraft("");
    } catch (error) {
      fail(error);
    } finally {
      if (!scope.signal.aborted) setSending(false);
    }
  }

  async function stop() {
    if (!active || stopping || scope.signal.aborted) return;
    const { id } = active;
    setStoppingIds((old) => [...old, id]);
    clearError();
    try {
      const task = await workspaceRequest<Task>(scope, `/tasks/${id}/cancel`, {
        method: "POST",
      });
      if (!scope.signal.aborted && !running(task)) updateTask(task);
    } catch (error) {
      if (!scope.signal.aborted) {
        clearStopping(id);
        fail(error);
      }
    }
  }

  return {
    selected,
    tasks,
    active,
    stopping,
    latestTask,
    outputs,
    sending,
    currentTitle,
    draft,
    templateId,
    eventHistory,
    setDraft,
    setTemplateId,
    selectConversation,
    removal: {
      target: removalTarget,
      busy: removing,
      error: removalError,
      requestRemoval,
      cancelRemoval,
      confirmRemoval,
    },
    forgetTemplate,
    publishArtifact,
    send,
    stop,
  };
}
