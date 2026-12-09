from folio.errors import NotFoundError
from folio.storage.common import uid


class WorkspaceRecords:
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
