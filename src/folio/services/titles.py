import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Lock

from folio.agent import draft_conversation_title
from folio.config import Settings
from folio.services.provider import ProviderSettings
from folio.store import Store

logger = logging.getLogger(__name__)


class ConversationTitles:
    def __init__(
        self, store: Store, provider: ProviderSettings, model, executor: ThreadPoolExecutor
    ):
        self._store = store
        self._provider = provider
        self._model = model
        self._executor = executor
        self._jobs = {}
        self._lock = Lock()

    def generate(self, workspace: str, conversation_id: str):
        with self._provider.task_snapshot() as settings:
            job = self.schedule(workspace, conversation_id, settings)
        return job.result() if job else self.make_title(workspace, conversation_id, settings)

    def schedule(
        self, workspace: str, conversation_id: str | None, settings: Settings | None = None
    ):
        snapshot = self._provider.task_snapshot() if settings is None else nullcontext(settings)
        with snapshot as queued_settings:
            if not conversation_id or not queued_settings.api_key:
                return None
            key = workspace, conversation_id
            with self._lock:
                if key in self._jobs:
                    return self._jobs[key]
                _, first = self._store.title_request(workspace, conversation_id)
                if not first:
                    return None
                job = self._executor.submit(
                    self.make_title, workspace, conversation_id, queued_settings
                )
                self._jobs[key] = job
                return job

    def make_title(self, workspace: str, conversation_id: str, settings: Settings):
        session, request = self._store.title_request(workspace, conversation_id)
        if not request or not (settings.api_key or self._model):
            return session
        try:
            title = draft_conversation_title(settings, request, model=self._model)
        except Exception:
            logger.exception(
                "Conversation title generation failed conversation_id=%s", conversation_id
            )
            return session
        if not title or title == session["title"]:
            logger.info("Conversation title kept its preview conversation_id=%s", conversation_id)
            return session
        updated = self._store.save_generated_title(
            workspace, conversation_id, session["title"], title
        )
        logger.info("Conversation title generated conversation_id=%s", conversation_id)
        return updated
