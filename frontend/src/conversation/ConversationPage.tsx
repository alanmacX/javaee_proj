import type { RefObject } from "react";
import type { useLibraryActions } from "../library/useLibraryActions";
import type { OpenPreview } from "../preview/usePreview";
import type { Supplement } from "../preview/useSupplement";
import type { Page } from "../workspace/NavigationRail";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import type { useWorkspaceResources } from "../workspace/useWorkspaceResources";
import { Loading } from "../workspace/WorkspaceFeedback";
import { Composer } from "./Composer";
import { Desk } from "./Desk";
import { FileWriteDialog, SessionLinkDialog } from "./TaskDecisions";
import { Turns } from "./Turns";
import type { useConversation } from "./useConversation";

type Props = {
  scope: WorkspaceScope;
  conversation: ReturnType<typeof useConversation>;
  resources: Pick<
    ReturnType<typeof useWorkspaceResources>,
    "templates" | "sources" | "memories" | "refresh"
  >;
  library: ReturnType<typeof useLibraryActions>;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  focusComposer: () => void;
  selectTemplate: (id: string, startDraft?: boolean) => void;
  navigate: (page: Page) => void;
  openPreview: OpenPreview;
  continueArtifact: (artifact: Supplement) => void;
};

export function ConversationPage({
  scope,
  conversation,
  resources,
  library,
  composerRef,
  focusComposer,
  selectTemplate,
  navigate,
  openPreview,
  continueArtifact,
}: Props) {
  const {
    tasks,
    loadingTasks,
    eventHistory,
    templateId,
    draft,
    setDraft,
    active,
    stopping,
    sending,
    send,
    stop,
  } = conversation;
  const { templates, sources, memories } = resources;
  const { uploading, seeding, pickSource, seedCampusSamples, upload } = library;
  const hasTasks = tasks.length > 0;

  return (
    <>
      <div className={`thread ${hasTasks ? "" : "empty-thread"}`}>
        {loadingTasks ? (
          <Loading />
        ) : hasTasks ? (
          <>
            {conversation.hasOlder && (
              <button
                className="text-button"
                onClick={conversation.loadOlder}
                disabled={conversation.loadingOlder}
              >
                {conversation.loadingOlder ? "正在加载…" : "查看更早的对话"}
              </button>
            )}
            <Turns
              scope={scope}
              tasks={tasks}
              documents={[...templates, ...sources]}
              memoriesEmpty={memories.length === 0}
              busy={!!active || sending}
              decide={conversation.decide}
              eventHistory={eventHistory}
              stoppingTaskId={stopping && active ? active.id : undefined}
              openPreview={openPreview}
              continueArtifact={continueArtifact}
              setDraft={setDraft}
              focusComposer={focusComposer}
              recoveringIds={conversation.recoveringIds}
              retryRecovery={conversation.retryRecovery}
              onSavedMemories={() => {
                void resources.refresh();
              }}
              onSubmitIntake={(instruction, baseArtifactId, intakeTemplateId) =>
                conversation.submitPrompt(instruction, {
                  baseArtifactId,
                  templateId: intakeTemplateId,
                })
              }
            />
          </>
        ) : (
          <Desk
            scope={scope}
            memoriesEmpty={memories.length === 0}
            onSavedMemories={() => {
              void resources.refresh();
            }}
            templates={templates}
            sources={sources}
            uploading={uploading}
            seeding={seeding}
            sending={sending}
            templateId={templateId}
            selectTemplate={(id) => {
              selectTemplate(id, true);
              focusComposer();
            }}
            setPage={navigate}
            openPreview={openPreview}
            pickSource={pickSource}
            onUpload={(files, role) => upload(files, role)}
            seedCampusSamples={seedCampusSamples}
          />
        )}
      </div>
      {active?.file_confirmation && (
        <FileWriteDialog
          key={active.file_confirmation.id}
          confirmation={active.file_confirmation}
          decide={(id, approved) =>
            conversation.decide(active.id, "file", id, approved)
          }
        />
      )}
      {active?.session_confirmation && (
        <SessionLinkDialog
          key={active.session_confirmation.id}
          confirmation={active.session_confirmation}
          decide={(id, approved) =>
            conversation.decide(active.id, "session", id, approved)
          }
        />
      )}
      <Composer
        active={!!active}
        loadingTasks={loadingTasks}
        stopping={stopping}
        templates={templates}
        templateId={templateId}
        baseArtifact={conversation.baseArtifact}
        clearBaseArtifact={() => {
          conversation.setBaseArtifact(null);
          conversation.setSupplementaryDocuments([]);
        }}
        draft={draft}
        thinkingMode={conversation.thinkingMode}
        setThinkingMode={conversation.setThinkingMode}
        sending={sending}
        uploading={uploading}
        composerRef={composerRef}
        selectTemplate={selectTemplate}
        setDraft={setDraft}
        pickSource={pickSource}
        upload={upload}
        focusComposer={focusComposer}
        send={send}
        stop={stop}
      />
    </>
  );
}
