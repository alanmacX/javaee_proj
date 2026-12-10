from folio.errors import ConversationBusy as ConversationBusy
from folio.storage.common import uid as uid
from folio.storage.conversations import ConversationRecords
from folio.storage.database import Database
from folio.storage.interactions import InteractionRecords
from folio.storage.library import DocumentRecords
from folio.storage.results import ResultRecords
from folio.storage.tasks import TaskRecords
from folio.storage.workspaces import WorkspaceRecords


class Store(
    Database,
    WorkspaceRecords,
    ConversationRecords,
    DocumentRecords,
    TaskRecords,
    InteractionRecords,
    ResultRecords,
):
    """Shared persistence entry point with one database and transaction policy."""
