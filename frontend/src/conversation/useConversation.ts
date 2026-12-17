import {
  useCallback,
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
  type Doc,
  type Provider,
  type Task,
  type ThinkingMode,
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
  notify: (notice: string) => void;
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
  notify,
  refreshResources,
}: Options) {
  const [selected, setSelected] = useState("");
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loadingTasks, setLoadingTasks] = useState(false);
  const [olderCursor, setOlderCursor] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const olderRequest = useRef<AbortController | null>(null);
  const [titleRequestId, setTitleRequestId] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [thinkingMode, setThinkingMode] = useState<ThinkingMode | "">("");
  const [draft, setDraftState] = useState("");
  const currentDraft = useRef("");
  const automaticDraft = useRef<string | null>(null);
  function setDraft(value: SetStateAction<string>) {
    const next =
      typeof value === "function" ? value(currentDraft.current) : value;
    currentDraft.current = next;
    automaticDraft.current = null;
    setDraftState(next);
  }
  function applyTemplate(id: string, name?: string, startDraft = true) {
    const current = currentDraft.current;
    if ((startDraft && !current.trim()) || current === automaticDraft.current) {
      const next = name ? `用我的资料填写《${name}》` : "";
      currentDraft.current = next;
      automaticDraft.current = next;
      setDraftState(next);
    }
    setTemplateId(id);
  }
  const [baseArtifact, setBaseArtifact] = useState<Pick<
    Artifact,
    "id" | "name"
  > | null>(null);
  const [supplementaryDocuments, setSupplementaryDocuments] = useState<Doc[]>(
    [],
  );
  const pendingSend = useRef<{
    fingerprint: string;
    operationId: string;
  } | null>(null);
  const recoveryRequests = useRef(new Map<string, AbortController>());
  const [recoveringIds, setRecoveringIds] = useState<string[]>([]);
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

  const updateTitle = useCallback(
    ({ id, title }: Pick<Conversation, "id" | "title">) => {
      setConversations((old) =>
        old.map((item) => (item.id === id ? { ...item, title } : item)),
      );
    },
    [setConversations],
  );

  const { eventHistory, resumeTask } = useTaskStream({
    scope,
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
    setLoadingTasks(true);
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
        updateTitle(session);
        const history = session.tasks ?? [];
        setOlderCursor(session.next_before ?? null);
        if (history.length === 1 && running(history[0]))
          setTitleRequestId(session.id);
        setTasks((local) => {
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
      })
      .finally(() => {
        if (current()) setLoadingTasks(false);
      });
    return () => {
      controller.abort();
      olderRequest.current?.abort();
    };
  }, [scope, selected, fail, updateTitle]);

  async function loadOlder() {
    if (!olderCursor || olderRequest.current || scope.signal.aborted) return;
    const controller = new AbortController();
    olderRequest.current = controller;
    setLoadingOlder(true);
    try {
      const page = await workspaceRequest<Conversation>(
        scope,
        `/conversations/${selected}?before=${encodeURIComponent(olderCursor)}`,
        { signal: controller.signal },
      );
      if (
        scope.signal.aborted ||
        controller.signal.aborted ||
        currentConversation.current !== selected
      )
        return;
      setTasks((current) => {
        const known = new Set(current.map((task) => task.id));
        return [
          ...(page.tasks ?? []).filter((task) => !known.has(task.id)),
          ...current,
        ];
      });
      setOlderCursor(page.next_before ?? null);
    } catch (error) {
      if (!scope.signal.aborted && !controller.signal.aborted) fail(error);
    } finally {
      if (olderRequest.current === controller) {
        olderRequest.current = null;
        if (!scope.signal.aborted && !controller.signal.aborted)
          setLoadingOlder(false);
      }
    }
  }

  useEffect(() => {
    if (!titleRequestId || titleRequestId !== selected || scope.signal.aborted)
      return;
    const controller = new AbortController();
    const current = () => !controller.signal.aborted && !scope.signal.aborted;
    // Title generation belongs to the conversation and may finish after the task stream ends.
    workspaceRequest<Conversation>(scope, `/conversations/${selected}/title`, {
      method: "POST",
      signal: controller.signal,
    })
      .then((session) => {
        if (current()) updateTitle(session);
      })
      .catch(() => {
        if (current()) fail(new Error("无法刷新对话标题"));
      })
      .finally(() => {
        if (current()) setTitleRequestId("");
      });
    return () => controller.abort();
  }, [scope, selected, titleRequestId, fail, updateTitle]);

  function selectConversation(conversation?: Conversation) {
    recoveryRequests.current.forEach((controller) => controller.abort());
    recoveryRequests.current.clear();
    setRecoveringIds([]);
    pendingSend.current = null;
    olderRequest.current?.abort();
    olderRequest.current = null;
    setOlderCursor(null);
    setLoadingOlder(false);
    const id = conversation?.id ?? "";
    currentConversation.current = id;
    if (id) localStorage.setItem(conversationKey, id);
    else localStorage.removeItem(conversationKey);
    setSelected(id);
    setLoadingTasks(!!id);
    setTitleRequestId("");
    setTasks([]);
    setBaseArtifact(null);
    setSupplementaryDocuments([]);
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
      notify("已删除对话");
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
    await runSend(draft.trim(), true);
  }

  async function submitPrompt(
    instruction: string,
    options?: {
      baseArtifactId?: string | null;
      templateId?: string | null;
      annotationIds?: string[];
    },
  ) {
    await runSend(instruction.trim(), false, options);
  }

  async function runSend(
    instructionText: string,
    clearDraftAfterSend: boolean,
    options?: {
      baseArtifactId?: string | null;
      templateId?: string | null;
      annotationIds?: string[];
    },
  ) {
    if (
      !instructionText ||
      sending ||
      loadingTasks ||
      active ||
      scope.signal.aborted
    )
      return;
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
      const resolvedTemplateId =
        options && "templateId" in options
          ? options.templateId ?? ""
          : templateId;
      const resolvedBaseArtifactId =
        options && "baseArtifactId" in options
          ? options.baseArtifactId ?? null
          : baseArtifact?.id ?? null;
      const payload = {
        instruction: instructionText,
        ...(thinkingMode ? { thinking_mode: thinkingMode } : {}),
        template_id: resolvedTemplateId || null,
        clear_template: !resolvedTemplateId,
        conversation_id: id,
        base_artifact_id: resolvedBaseArtifactId,
        supplementary_document_ids: supplementaryDocuments
          .map((doc) => doc.id)
          .sort(),
        ...(options?.annotationIds?.length
          ? { annotation_ids: options.annotationIds }
          : {}),
      };
      const fingerprint = JSON.stringify(payload);
      if (pendingSend.current?.fingerprint !== fingerprint) {
        pendingSend.current = { fingerprint, operationId: crypto.randomUUID() };
      }
      const submitted = await workspaceRequest<Task>(
        scope,
        "/tasks",
        json("POST", {
          ...payload,
          operation_id: pendingSend.current.operationId,
        }),
      );
      const task = running(submitted)
        ? submitted
        : await workspaceRequest<Task>(scope, `/tasks/${submitted.id}`);
      if (scope.signal.aborted) return;
      setTasks((old) => [
        ...old.filter((item) => item.id !== task.id),
        { ...task, artifacts: task.artifacts ?? [] },
      ]);
      setConversations((old) =>
        old.map((item) =>
          item.id === id
            ? {
                ...item,
                title: task.conversation_title ?? item.title,
                template_id: resolvedTemplateId || null,
              }
            : item,
        ),
      );
      if (!tasks.length) setTitleRequestId(id);
      if (clearDraftAfterSend) setDraft("");
      pendingSend.current = null;
      setBaseArtifact(null);
      setSupplementaryDocuments([]);
      if (!running(task)) void refreshResources().catch(fail);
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

  async function retryRecovery(taskId: string) {
    if (recoveryRequests.current.has(taskId) || scope.signal.aborted) return;
    const controller = new AbortController();
    recoveryRequests.current.set(taskId, controller);
    setRecoveringIds((old) => [...old, taskId]);
    clearError();
    try {
      const submitted = await workspaceRequest<Task>(
        scope,
        `/tasks/${taskId}/recover`,
        {
          method: "POST",
          signal: controller.signal,
        },
      );
      if (controller.signal.aborted || scope.signal.aborted) return;
      const task = running(submitted)
        ? submitted
        : await workspaceRequest<Task>(scope, `/tasks/${taskId}`, {
            signal: controller.signal,
          });
      if (controller.signal.aborted || scope.signal.aborted) return;
      setTasks((old) =>
        old.map((previous) => (previous.id === taskId ? task : previous)),
      );
      if (running(task)) resumeTask(task);
      else await refreshResources();
    } catch (error) {
      if (!controller.signal.aborted && !scope.signal.aborted) fail(error);
    } finally {
      if (recoveryRequests.current.get(taskId) === controller) {
        recoveryRequests.current.delete(taskId);
        if (!scope.signal.aborted)
          setRecoveringIds((old) => old.filter((id) => id !== taskId));
      }
    }
  }

  return {
    selected,
    tasks,
    loadingTasks,
    hasOlder: !!olderCursor,
    loadingOlder,
    loadOlder,
    active,
    stopping,
    latestTask,
    outputs,
    sending,
    currentTitle,
    draft,
    templateId,
    baseArtifact,
    setBaseArtifact,
    supplementaryDocuments,
    setSupplementaryDocuments,
    async decide(
      taskId: string,
      kind: "file" | "session" | "memory",
      id: number,
      approved: boolean,
    ) {
      const endpoint = `/tasks/${taskId}`;
      let updated: Task;
      try {
        updated = await workspaceRequest<Task>(
          scope,
          `${endpoint}/${kind}-confirmation`,
          json("POST", { id, approved }),
        );
      } catch (reason) {
        if ((kind === "file" || kind === "session") && !scope.signal.aborted) {
          const current = await workspaceRequest<Task>(scope, endpoint);
          const currentId =
            kind === "file"
              ? current.file_confirmation?.id
              : current.session_confirmation?.id;
          if (currentId !== id) {
            updateTask(current);
            return;
          }
        }
        throw reason;
      }
      if (scope.signal.aborted) return;
      if (kind === "file" || kind === "session") updateTask(updated);
      else {
        setTasks((old) => old.map((task) => task.id === taskId
          ? { ...task, memory_suggestions: task.memory_suggestions?.filter((item) => item.id !== id) }
          : task));
        if (approved) void refreshResources().catch(fail);
      }
    },
    eventHistory,
    setDraft,
    thinkingMode: thinkingMode || provider?.thinking_mode || "low",
    setThinkingMode,
    setTemplateId,
    applyTemplate,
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
    submitPrompt,
    stop,
    recoveringIds,
    retryRecovery,
  };
}
