from folio.store import Store
from folio.tools.models import Citation as Citation
from folio.tools.models import ImageEmbed as ImageEmbed
from folio.tools.models import Patch as Patch
from folio.tools.models import RowBatch as RowBatch
from folio.tools.models import SummaryRow as SummaryRow
from folio.tools.read import ReadOperations
from folio.tools.registry import register_tools
from folio.tools.write import WriteOperations


class DocumentTools(ReadOperations, WriteOperations):
    def __init__(
        self,
        store: Store,
        workspace: str,
        task: str,
        *,
        suggest_memories=False,
        vision_model=None,
        review_model=None,
    ):
        self.store = store
        self.workspace = workspace
        self.task = task
        self.suggest_memories = suggest_memories
        self.vision_model = vision_model
        self.review_model = review_model
        self._read_cache: set[tuple] = set()

    def as_tools(self, actor: str = "folio"):
        return register_tools(self, actor)
