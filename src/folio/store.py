from folio.errors import ConversationBusy as ConversationBusy
from folio.errors import NotFoundError
from folio.storage.common import uid
from folio.storage.conversations import ConversationRecords
from folio.storage.database import Database
from folio.storage.library import DocumentRecords
from folio.storage.library import fill_reference as fill_reference
from folio.storage.results import ResultRecords
from folio.storage.tasks import TaskRecords


class Store(Database, ConversationRecords, DocumentRecords, TaskRecords, ResultRecords):
    """Shared persistence entry point with one database and transaction policy."""

    def workspace(self, workspace: str):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM workspaces WHERE id=?", (workspace,)).fetchone()
        if row is None:
            raise NotFoundError("未找到该工作区")
        return dict(row)

    def create_workspace(self, name: str):
        item = {"id": uid(), "name": name}
        with self.connect() as conn:
            conn.execute("INSERT INTO workspaces VALUES (:id, :name)", item)
        return item

    def workspaces(self):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM workspaces ORDER BY rowid")]
