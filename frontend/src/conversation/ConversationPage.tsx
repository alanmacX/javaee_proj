import type { RefObject } from "react";
import type { useLibraryActions } from "../library/useLibraryActions";
import type { MemoryEdit } from "../memories/useMemoryEditor";
import type { OpenPreview } from "../preview/usePreview";
import type { Supplement } from "../preview/useSupplement";
import type { Page } from "../workspace/NavigationRail";
import type { WorkspaceScope } from "../workspace/useWorkspaceDirectory";
import type { useWorkspaceResources } from "../workspace/useWorkspaceResources";
import { Composer } from "./Composer";
import { Desk } from "./Desk";
import { Turns } from "./Turns";
import type { useConversation } from "./useConversation";

type Props = {
  scope: WorkspaceScope;
  conversation: ReturnType<typeof useConversation>;
  resources: Pick<
    ReturnType<typeof useWorkspaceResources>,
    "templates" | "sources" | "memories"
  >;
  library: ReturnType<typeof useLibraryActions>;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  focusComposer: () => void;
  navigate: (page: Page) => void;
  setMemoryEdit: (edit: MemoryEdit) => void;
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
  navigate,
  setMemoryEdit,
  openPreview,
  continueArtifact,
}: Props) {
  const {
    tasks,
    eventHistory,
    templateId,
    draft,
    setDraft,
    setTemplateId,
    active,
    stopping,
    sending,
    send,
    stop,
  } = conversation;
  const { templates, sources, memories } = resources;
  const {
    uploading,
    seeding,
    pickTemplate,
    pickSource,
    seedCampusSamples,
    upload,
  } = library;
  const hasTasks = tasks.length > 0;
  const editableDoc =
    sources.find((doc) => doc.name.endsWith(".docx")) ||
    sources.find(
      (doc) => doc.name.endsWith(".md") || doc.name.endsWith(".txt"),
    );

  return (
    <>
      <div className={`thread ${hasTasks ? "" : "empty-thread"}`}>
        {hasTasks ? (
          <Turns
            scope={scope}
            tasks={tasks}
            eventHistory={eventHistory}
            stoppingTaskId={stopping && active ? active.id : undefined}
            openPreview={openPreview}
            continueArtifact={continueArtifact}
            setDraft={setDraft}
            focusComposer={focusComposer}
          />
        ) : (
          <Desk
            templates={templates}
            sources={sources}
            memories={memories}
            uploading={uploading}
            seeding={seeding}
            templateId={templateId}
            draft={draft}
            setTemplateId={setTemplateId}
            setDraft={setDraft}
            setPage={navigate}
            setMemoryEdit={setMemoryEdit}
            openPreview={openPreview}
            pickTemplate={pickTemplate}
            pickSource={pickSource}
            seedCampusSamples={seedCampusSamples}
            focusComposer={focusComposer}
          />
        )}
      </div>
      <Composer
        hasTasks={hasTasks}
        active={!!active}
        stopping={stopping}
        templates={templates}
        editableDoc={editableDoc}
        templateId={templateId}
        draft={draft}
        sending={sending}
        uploading={uploading}
        composerRef={composerRef}
        setTemplateId={setTemplateId}
        setDraft={setDraft}
        pickTemplate={pickTemplate}
        pickSource={pickSource}
        upload={upload}
        focusComposer={focusComposer}
        send={send}
        stop={stop}
      />
    </>
  );
}
