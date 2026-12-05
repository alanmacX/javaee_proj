import { Check } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { Conversation, Provider } from "../api";
import { ConversationPage } from "../conversation/ConversationPage";
import { DeleteConversationDialog } from "../conversation/DeleteConversationDialog";
import { useConversation } from "../conversation/useConversation";
import { LibraryPage } from "../library/LibraryPage";
import { useLibraryActions } from "../library/useLibraryActions";
import { MemoriesPage } from "../memories/MemoriesPage";
import { MemoryDialog } from "../memories/MemoryDialog";
import { useMemoryEditor } from "../memories/useMemoryEditor";
import { Inspector, type InspectorTab } from "../preview/Inspector";
import { PreviewDialog } from "../preview/PreviewDialog";
import { SupplementDialog } from "../preview/SupplementDialog";
import { usePreview } from "../preview/usePreview";
import { useSupplement, type Supplement } from "../preview/useSupplement";
import { SettingsPage } from "../settings/SettingsPage";
import type { useAppearance } from "../settings/useAppearance";
import { Sheet } from "../Sheet";
import { ErrorBanner, Loading } from "./WorkspaceFeedback";
import { WorkspaceHeader } from "./WorkspaceHeader";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import type { useNavigation } from "./useNavigation";
import type {
  useWorkspaceDirectory,
  WorkspaceScope,
} from "./useWorkspaceDirectory";
import { useWorkspaceResources } from "./useWorkspaceResources";

type Props = {
  scope: WorkspaceScope;
  navigation: ReturnType<typeof useNavigation>;
  appearance: ReturnType<typeof useAppearance>;
  directory: Pick<
    ReturnType<typeof useWorkspaceDirectory>,
    | "workspaces"
    | "provider"
    | "setProvider"
    | "changeWorkspace"
    | "workspaceCreating"
  >;
};

export function WorkspaceView({
  scope,
  navigation,
  appearance,
  directory,
}: Props) {
  const {
    page,
    navigate,
    showSettings,
    settingsSection,
    setSettingsSection,
    narrowScreen,
    sidebarOpen,
    setSidebarOpen,
    sidebarCollapsed,
    setSidebarCollapsed,
  } = navigation;
  const {
    workspaces,
    provider,
    setProvider,
    changeWorkspace,
    workspaceCreating,
  } = directory;
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [inspector, setInspector] = useState(false);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("sources");
  const [focusRequest, setFocusRequest] = useState(0);
  const handledFocus = useRef(0);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const focusComposer = () => setFocusRequest((sequence) => sequence + 1);

  const fail = useCallback(
    (reason: unknown) => {
      if (!scope.signal.aborted)
        setError(reason instanceof Error ? reason.message : "操作失败");
    },
    [scope],
  );
  const resources = useWorkspaceResources(scope, fail);
  const conversation = useConversation({
    scope,
    conversations: resources.conversations,
    setConversations: resources.setConversations,
    loading: resources.loading,
    provider,
    showModelSettings: () => showSettings("model"),
    fail,
    clearError: () => setError(""),
    refreshResources: resources.refresh,
  });
  const { removal } = conversation;
  const { target, hasBack, openPreview, goBack, closePreview, forgetDocument } =
    usePreview();
  const memory = useMemoryEditor(scope, resources.refresh, setNotice);

  function returnToComposer() {
    closePreview();
    setInspector(false);
    navigate("agent");
    focusComposer();
  }

  const supplement = useSupplement(
    scope,
    resources.docs,
    resources.refresh,
    (draft, templateId) => {
      conversation.setDraft(draft);
      if (templateId) conversation.setTemplateId(templateId);
      returnToComposer();
    },
  );
  const library = useLibraryActions({
    scope,
    refresh: resources.refresh,
    fail,
    setError,
    setNotice,
    onTemplateUpload: (id) => {
      conversation.setTemplateId(id);
      navigate("agent");
    },
    onDefaultTemplate: (id) =>
      conversation.setTemplateId((current) => current || id),
    onDeleteDocument: (id) => {
      forgetDocument(id);
      conversation.forgetTemplate(id);
    },
  });

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 3500);
    return () => clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    const media = window.matchMedia("(min-width: 1001px)");
    const resize = () => {
      if (!media.matches) setInspector(false);
    };
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);

  const lastStatus = conversation.latestTask?.status;
  useEffect(() => {
    if (lastStatus === "completed") setInspectorTab("outputs");
  }, [lastStatus]);

  const modalOpen =
    !!(
      target ||
      supplement.supplement ||
      memory.memoryEdit ||
      removal.target
    ) || workspaceCreating !== null;
  useEffect(() => {
    if (
      focusRequest === handledFocus.current ||
      page !== "agent" ||
      !composerRef.current ||
      modalOpen ||
      sidebarOpen ||
      inspector
    )
      return;
    handledFocus.current = focusRequest;
    composerRef.current.focus();
  }, [focusRequest, page, modalOpen, sidebarOpen, inspector]);

  function openConversation(session?: Conversation) {
    if (conversation.sending) return;
    navigate("agent");
    if (session && session.id === conversation.selected) return;
    conversation.selectConversation(session);
    setInspectorTab("sources");
    if (!session) focusComposer();
  }

  function continueArtifact(artifact: Supplement) {
    setInspector(false);
    supplement.continueArtifact(artifact);
  }

  const hasTasks = conversation.tasks.length > 0;
  const currentWorkspaceName =
    workspaces.find((item) => item.id === scope.id)?.name || "空间";
  const sidebar = (
    <WorkspaceSidebar
      workspace={scope.id}
      workspaces={workspaces}
      conversations={resources.conversations}
      selected={conversation.selected}
      hasTasks={hasTasks}
      active={!!conversation.active}
      sending={conversation.sending}
      uploading={library.uploading}
      narrowScreen={narrowScreen}
      sidebarCollapsed={sidebarCollapsed}
      setSidebarOpen={setSidebarOpen}
      setSidebarCollapsed={setSidebarCollapsed}
      newConversation={() => openConversation()}
      chooseConversation={openConversation}
      requestRemoval={removal.requestRemoval}
      onWorkspaceChange={(id) => {
        setSidebarOpen(false);
        changeWorkspace(id);
      }}
    />
  );

  return (
    <>
      <input
        hidden
        type="file"
        multiple
        ref={library.sourceInput}
        accept=".docx,.xlsx,.md,.txt"
        onChange={(event) =>
          event.target.files && library.upload(event.target.files, "source")
        }
      />
      <input
        hidden
        type="file"
        ref={library.templateInput}
        accept=".docx,.xlsx,.txt,.md"
        onChange={(event) =>
          event.target.files && library.upload(event.target.files, "template")
        }
      />
      {narrowScreen
        ? sidebarOpen &&
          !removal.target && (
            <Sheet kind="navigation" onDismiss={() => setSidebarOpen(false)}>
              {sidebar}
            </Sheet>
          )
        : sidebar}

      <main className="main">
        {page === "agent" && (
          <WorkspaceHeader
            narrowScreen={narrowScreen}
            sidebarCollapsed={sidebarCollapsed}
            selected={conversation.selected}
            currentTitle={conversation.currentTitle}
            currentWorkspaceName={currentWorkspaceName}
            provider={provider}
            hasTasks={hasTasks}
            inspector={inspector}
            setSidebarOpen={setSidebarOpen}
            setSidebarCollapsed={setSidebarCollapsed}
            setInspector={setInspector}
            showSettings={showSettings}
          />
        )}
        <ErrorBanner error={error} dismiss={() => setError("")} />
        {resources.loading && page !== "settings" ? (
          <Loading />
        ) : page === "agent" ? (
          <ConversationPage
            scope={scope}
            conversation={conversation}
            resources={resources}
            library={library}
            composerRef={composerRef}
            focusComposer={focusComposer}
            navigate={navigate}
            setMemoryEdit={memory.setMemoryEdit}
            openPreview={openPreview}
            continueArtifact={continueArtifact}
          />
        ) : page === "settings" ? (
          <SettingsPage
            initialSection={settingsSection}
            onSectionChange={setSettingsSection}
            theme={appearance.theme}
            onTheme={appearance.setTheme}
            environment={appearance.environment}
            onEnvironment={appearance.setEnvironment}
            provider={provider}
            onSaved={(config: Provider) => {
              setProvider(config);
              setNotice("已保存");
            }}
          />
        ) : page === "documents" ? (
          <LibraryPage
            base={scope.base}
            docs={resources.docs}
            templates={resources.templates}
            sources={resources.sources}
            extractions={resources.extractions}
            memoryDocuments={resources.memoryDocuments}
            uploading={library.uploading}
            deleting={library.deleting}
            seeding={library.seeding}
            active={!!conversation.active}
            openPreview={openPreview}
            deleteDocument={library.deleteDocument}
            removeExtraction={library.removeExtraction}
            seedCampusSamples={library.seedCampusSamples}
            pickTemplate={library.pickTemplate}
            pickSource={library.pickSource}
          />
        ) : (
          <MemoriesPage
            memories={resources.memories}
            setMemoryEdit={memory.setMemoryEdit}
          />
        )}
      </main>

      {removal.target && (
        <DeleteConversationDialog
          title={removal.target.title}
          busy={removal.busy}
          error={removal.error}
          onCancel={removal.cancelRemoval}
          onConfirm={removal.confirmRemoval}
        />
      )}
      {supplement.supplement && (
        <SupplementDialog {...supplement} supplement={supplement.supplement} />
      )}
      {page === "agent" && inspector && !modalOpen && (
        <Inspector
          sources={resources.sources}
          templates={resources.templates}
          outputs={conversation.outputs}
          templateId={conversation.templateId}
          inspectorTab={inspectorTab}
          setInspectorTab={setInspectorTab}
          setInspector={setInspector}
          openPreview={openPreview}
          continueArtifact={continueArtifact}
        />
      )}
      {notice && (
        <div className="toast" role="status">
          <Check size="var(--icon-md)" />
          {notice}
        </div>
      )}
      {memory.memoryEdit && (
        <MemoryDialog {...memory} memoryEdit={memory.memoryEdit} />
      )}
      {target && !supplement.supplement && (
        <PreviewDialog
          key={`${target.kind}/${target.id}/${target.address || ""}`}
          scope={scope}
          target={target}
          docs={resources.docs}
          hasBack={hasBack}
          goBack={goBack}
          closePreview={closePreview}
          openPreview={openPreview}
          continueArtifact={continueArtifact}
          onUseTemplate={(id) => {
            conversation.setTemplateId(id);
            if (!conversation.draft)
              conversation.setDraft("用我的资料填写这张表");
            returnToComposer();
          }}
          onCite={(citeText) => {
            conversation.setDraft((current) =>
              current.trim() ? `${current.trim()}\n\n${citeText}` : citeText,
            );
            setNotice("已添加到对话引用");
            returnToComposer();
          }}
        />
      )}
    </>
  );
}
