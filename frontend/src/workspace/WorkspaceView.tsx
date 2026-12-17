import { Check } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { json, type AnnotationItem, type Conversation, type Provider } from "../api";
import { ConversationPage } from "../conversation/ConversationPage";
import { useConversation } from "../conversation/useConversation";
import { LibraryPage } from "../library/LibraryPage";
import { useLibraryActions } from "../library/useLibraryActions";
import { useLibraryClassification } from "../library/useLibraryClassification";
import { MemoriesPage } from "../memories/MemoriesPage";
import { useMemoryEditor } from "../memories/useMemoryEditor";
import { Inspector, type InspectorTab } from "../preview/Inspector";
import {
  supportsArtifactEditing,
  useArtifactDrafts,
} from "../preview/useArtifactEditing";
import { ArtifactDownloadProvider } from "../preview/ArtifactDownloads";
import { useArtifactReview } from "../preview/useArtifactReview";
import { usePreview, type Target } from "../preview/usePreview";
import { useSupplement, type Supplement } from "../preview/useSupplement";
import { SettingsPage } from "../settings/SettingsPage";
import type { useAppearance } from "../settings/useAppearance";
import { Sheet } from "../Sheet";
import { Spotlight, SpotlightTrigger, useSpotlight } from "./Spotlight";
import { WorkspaceDialogs } from "./WorkspaceDialogs";
import { ErrorBanner, Loading, UploadFeedback } from "./WorkspaceFeedback";
import { WorkspaceHeader } from "./WorkspaceHeader";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import type { useNavigation } from "./useNavigation";
import {
  workspaceRequest,
  type useWorkspaceDirectory,
  type WorkspaceScope,
} from "./useWorkspaceDirectory";
import { useWorkspaceResources } from "./useWorkspaceResources";
import { useWorkspaceSearchResults } from "./useWorkspaceSearchResults";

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
    | "workspaceSaving"
    | "setWorkspaceCreating"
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
  const { workspaces, provider, setProvider, changeWorkspace } = directory;
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [inspector, setInspector] = useState(false);
  const [inspectorDocked, setInspectorDocked] = useState(
    () => window.matchMedia("(min-width: 1001px)").matches,
  );
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("sources");
  const [inspectorArtifact, setInspectorArtifact] = useState<Target | null>(
    null,
  );
  const [inspectorExpanded, setInspectorExpanded] = useState(false);
  const [inspectorWidth, setInspectorWidth] = useState<number | null>(null);
  const [focusRequest, setFocusRequest] = useState(0);
  const handledFocus = useRef(0);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const focusComposer = () => setFocusRequest((sequence) => sequence + 1);
  const spotlight = useSpotlight(scope.id);

  const fail = useCallback(
    (reason: unknown) => {
      if (!scope.signal.aborted)
        setError(reason instanceof Error ? reason.message : "操作失败");
    },
    [scope],
  );
  const resources = useWorkspaceResources(scope, fail);
  const classification = useLibraryClassification({
    scope,
    enabled: page === "documents",
    hasDocuments: resources.sources.length + resources.templates.length > 0,
    refresh: resources.refresh,
    fail,
    setError,
    notify: setNotice,
  });
  const conversation = useConversation({
    scope,
    conversations: resources.conversations,
    setConversations: resources.setConversations,
    loading: resources.loading,
    provider,
    showModelSettings: () => showSettings("model"),
    fail,
    clearError: () => setError(""),
    notify: setNotice,
    refreshResources: resources.refresh,
  });
  const { removal } = conversation;
  const resourceView =
    page === "agent" ? `agent/${conversation.selected}` : page;
  const previousView = useRef(resourceView);
  const refreshResources = resources.refresh;
  useEffect(() => {
    if (previousView.current === resourceView) return;
    previousView.current = resourceView;
    if (page === "settings") return;
    const controller = new AbortController();
    refreshResources(controller.signal).catch((error) => {
      if (!controller.signal.aborted) fail(error);
    });
    return () => controller.abort();
  }, [resourceView, page, refreshResources, fail]);
  const preview = usePreview();
  const artifactReview = useArtifactReview(scope.id);
  const { target, openPreview, closePreview, forgetDocument } = preview;
  const artifactDrafts = useArtifactDrafts(scope, (artifact) => {
    conversation.publishArtifact(artifact);
    if (target?.kind === "artifact") {
      if (
        artifact.versions?.some(({ id }) => id === target.id) ||
        artifact.report.parent_artifact_id === target.id
      )
        openPreview({ ...target, id: artifact.id, slot_index: undefined });
    }
    setInspectorArtifact((previous) =>
      previous && artifact.versions?.some(({ id }) => id === previous.id)
        ? { ...previous, id: artifact.id, slot_index: undefined }
        : previous,
    );
  });
  const memory = useMemoryEditor(scope, resources.refresh, setNotice, fail);

  function returnToComposer() {
    closePreview();
    setInspector(false);
    setInspectorExpanded(false);
    navigate("agent");
    focusComposer();
  }

  function previewInWorkspace(nextTarget: Target) {
    if (page === "agent" && inspectorDocked) {
      setInspector(true);
      setInspectorArtifact(nextTarget);
      return;
    }
    openPreview(nextTarget);
  }

  function handleRunAnnotations(
    items: AnnotationItem[],
    annTarget: Target,
    targetName: string,
  ) {
    if (!items.length || conversation.sending || !!conversation.active) return;
    setInspectorExpanded(false);
    const lines = items.map((item, idx) => {
      const pageLabel = item.page ? `第 ${item.page} 页` : item.address;
      return `${idx + 1}. [${pageLabel}] ${item.content}`;
    });
    const instruction =
      items.length === 1
        ? `请结合我框选标注的「${targetName}」（${items[0].page ? `第 ${items[0].page} 页` : items[0].address}）视觉定位图，按批注意见核对并修改对应位置：\n- ${items[0].content}`
        : `请结合我框选标注的「${targetName}」多处视觉定位图，按以下批注意见逐一核对并修改：\n${lines.join("\n")}`;
    const doc = resources.docs.find((d) => d.id === annTarget.id);
    void conversation.submitPrompt(instruction, {
      baseArtifactId:
        annTarget.kind === "artifact"
          ? annTarget.id
          : conversation.baseArtifact?.id ?? null,
      templateId:
        conversation.templateId ||
        (doc?.role === "template" ? doc.id : null),
      annotationIds: items.map((item) => item.id),
    });
  }

  function selectTemplate(id: string, startDraft = true) {
    const next =
      resources.templates.find((template) => template.id === id) ??
      resources.docs.find((doc) => doc.id === id);
    conversation.applyTemplate(id, next?.name, startDraft);
  }

  async function fillDocumentAsTemplate(id: string) {
    const doc = resources.docs.find((item) => item.id === id);
    if (doc && doc.role !== "template") {
      try {
        await workspaceRequest(
          scope,
          `/documents/${id}`,
          json("PATCH", { role: "template" }),
        );
        await resources.refresh();
      } catch (error) {
        fail(error);
        return;
      }
    }
    selectTemplate(id, true);
    returnToComposer();
  }

  const supplement = useSupplement(
    scope,
    resources.docs,
    resources.refresh,
    (draft, artifact, source, document, templateId) => {
      resources.setConversations((current) => [
        source,
        ...current.filter(({ id }) => id !== source.id),
      ]);
      if (source.id !== conversation.selected)
        conversation.selectConversation(source);
      conversation.setDraft(draft);
      conversation.setTemplateId(templateId ?? "");
      conversation.setBaseArtifact({ id: artifact.id, name: artifact.name });
      conversation.setSupplementaryDocuments([document]);
      returnToComposer();
    },
  );
  const library = useLibraryActions({
    scope,
    refresh: resources.refresh,
    fail,
    setError,
    setNotice,
    onTemplateUpload: (doc) => {
      conversation.applyTemplate(doc.id, doc.name);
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
    const resize = () => setInspectorDocked(media.matches);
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
      removal.target ||
      library.removal.target
    ) || directory.workspaceCreating !== null;
  useEffect(() => {
    if (
      focusRequest === handledFocus.current ||
      page !== "agent" ||
      !composerRef.current ||
      modalOpen ||
      spotlight.open ||
      sidebarOpen ||
      (inspector && !inspectorDocked)
    )
      return;
    handledFocus.current = focusRequest;
    composerRef.current.focus();
  }, [focusRequest, page, modalOpen, spotlight.open, sidebarOpen, inspector, inspectorDocked]);

  function openConversation(session?: Conversation) {
    if (conversation.sending) return;
    navigate("agent");
    if (session && session.id === conversation.selected) return;
    conversation.selectConversation(session);
    setInspectorTab("sources");
    setInspectorArtifact(null);
    setInspectorExpanded(false);
    if (!session) focusComposer();
  }

  const { memoryFocus, openSearchResult } = useWorkspaceSearchResults({
    page,
    navigate,
    preview,
    openConversation,
    sending: conversation.sending,
    submitting:
      directory.workspaceSaving ||
      removal.busy ||
      library.removal.busy ||
      memory.memorySaving ||
      supplement.supplementSaving,
    prepareNavigation() {
      setSidebarOpen(false);
      setInspector(false);
      setInspectorExpanded(false);
      removal.cancelRemoval();
      library.removal.cancelRemoval();
      memory.setMemoryEdit(null);
      supplement.cancelSupplement();
      directory.setWorkspaceCreating(null);
    },
    resources,
    fail,
  });

  function continueArtifact(artifact: Supplement) {
    setInspector(false);
    supplement.continueArtifact(artifact);
  }

  const hasTasks = conversation.tasks.length > 0;
  const effectiveExpanded =
    page === "agent" &&
    inspectorDocked &&
    inspector &&
    !!inspectorArtifact &&
    inspectorExpanded;
  const currentWorkspaceName =
    workspaces.find((item) => item.id === scope.id)?.name || "空间";
  const searchAction = <SpotlightTrigger onClick={spotlight.show} />;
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
      sidebarCollapsed={sidebarCollapsed || effectiveExpanded}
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
    <ArtifactDownloadProvider
      scope={scope}
      drafts={artifactDrafts}
      onFill={(check, placeholder) => {
        if (supportsArtifactEditing(check.name)) {
          const fillTarget: Target = {
            kind: "artifact",
            id: check.id,
            address: placeholder.address,
            slot_index: placeholder.slot_index,
          };
          if (page === "agent" && inspectorDocked) {
            setInspector(true);
            setInspectorArtifact(fillTarget);
          } else {
            setInspector(false);
            openPreview(fillTarget);
          }
        } else {
          setInspector(false);
          supplement.continueArtifact({
            id: check.id,
            name: check.name,
            report: {
              ...check.report,
              missing: check.placeholders.map(
                (item) =>
                  `${item.label || item.placeholder}（${item.address}）`,
              ),
            },
          });
        }
      }}
    >
      <input
        hidden
        type="file"
        multiple
        ref={library.sourceInput}
        accept=".docx,.xlsx,.md,.txt,.pdf,.png,.jpg,.jpeg"
        onChange={(event) =>
          event.target.files && library.upload(event.target.files, "source")
        }
      />
      <input
        hidden
        type="file"
        ref={library.templateInput}
        accept=".docx,.xlsx"
        onChange={(event) =>
          event.target.files && library.upload(event.target.files, "template")
        }
      />
      {narrowScreen
        ? sidebarOpen && (
            <Sheet kind="navigation" onDismiss={() => setSidebarOpen(false)}>
              {sidebar}
            </Sheet>
          )
        : sidebar}

      <main className={`main${effectiveExpanded ? " main-collapsed" : ""}`}>
        {page === "agent" && (
          <WorkspaceHeader
            narrowScreen={narrowScreen}
            sidebarCollapsed={sidebarCollapsed || effectiveExpanded}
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
            searchAction={searchAction}
          />
        )}
        <ErrorBanner error={error} dismiss={() => setError("")} />
        {library.batch && (
          <UploadFeedback
            items={library.batch.items}
            uploading={library.uploading}
            retry={library.retryUpload}
            dismiss={library.dismissUpload}
          />
        )}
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
            selectTemplate={selectTemplate}
            navigate={navigate}
            openPreview={previewInWorkspace}
            continueArtifact={continueArtifact}
          />
        ) : page === "settings" ? (
          <SettingsPage
            searchAction={searchAction}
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
            searchAction={searchAction}
            scope={scope}
            docs={resources.docs}
            templates={resources.templates}
            sources={resources.sources}
            extractions={resources.extractions}
            sessionGroups={resources.sessionGroups}
            memoryDocuments={resources.memoryDocuments}
            uploading={library.uploading}
            seeding={library.seeding}
            isClassifying={classification.isClassifying}
            checkingClassification={classification.recovering}
            onClassify={classification.classify}
            onUpload={library.upload}
            active={!!conversation.active}
            openPreview={openPreview}
            onFillTemplate={(id) => {
              void fillDocumentAsTemplate(id);
            }}
            requestRemoval={library.removal.requestRemoval}
            seedCampusSamples={library.seedCampusSamples}
            pickSource={library.pickSource}
          />
        ) : (
          <MemoriesPage
            memories={resources.memories}
            setMemoryEdit={memory.setMemoryEdit}
            focusRequest={memoryFocus}
            searchAction={searchAction}
          />
        )}
      </main>

      {page === "agent" && inspector && (inspectorDocked || !modalOpen) && (
        <Inspector
          docked={inspectorDocked}
          expanded={effectiveExpanded}
          setExpanded={setInspectorExpanded}
          customWidth={inspectorWidth}
          onResize={setInspectorWidth}
          scope={scope}
          docs={resources.docs}
          sources={resources.sources}
          templates={resources.templates}
          outputs={conversation.outputs}
          templateId={conversation.templateId}
          inspectorTab={inspectorTab}
          setInspectorTab={setInspectorTab}
          setInspector={(open) => {
            if (!open) setInspectorExpanded(false);
            setInspector(open);
          }}
          openPreview={openPreview}
          artifactTarget={inspectorArtifact}
          setArtifactTarget={setInspectorArtifact}
          artifactReview={artifactReview}
          artifactDrafts={artifactDrafts}
          continueArtifact={continueArtifact}
          onRunAnnotations={handleRunAnnotations}
        />
      )}
      {notice && (
        <div className="toast" role="status">
          <Check className="icon-md" />
          {notice}
        </div>
      )}
      <WorkspaceDialogs
        removal={removal}
        libraryRemoval={library.removal}
        supplement={supplement}
        memory={memory}
        preview={preview}
        scope={scope}
        docs={resources.docs}
        memories={resources.memories}
        templates={resources.templates}
        artifactReview={artifactReview}
        artifactDrafts={artifactDrafts}
        continueArtifact={continueArtifact}
        onUseTemplate={(id) => {
          void fillDocumentAsTemplate(id);
        }}
        onMemoriesSaved={(count) => {
          void resources.refresh();
          setNotice(`已保存 ${count} 条常用信息`);
        }}
        onCite={(citeText) => {
          conversation.setDraft((current) =>
            current.trim() ? `${current.trim()}\n\n${citeText}` : citeText,
          );
          setNotice("已添加到对话引用");
          returnToComposer();
        }}
      />
      <Spotlight
        scope={scope}
        open={spotlight.open}
        onClose={spotlight.close}
        onSelect={openSearchResult}
      />
    </ArtifactDownloadProvider>
  );
}
