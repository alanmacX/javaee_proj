from collections.abc import Iterable

from folio.store import Store
from folio.tools.models import Citation


def verify_citations(
    store: Store, workspace: str, task_id: str, citations: Iterable[Citation], *, target_id=None
):
    documents = {}
    for citation in citations:
        document_id = citation.document_id
        if document_id == target_id:
            raise ValueError("填写依据须来自目标表单之外的资料")
        if document_id not in documents:
            if document_id == "task_input":
                task = store.task(workspace, task_id)
                documents[document_id] = {"request": task["request"]}
            else:
                doc = store.document(workspace, document_id)
                if doc["role"] != "source":
                    raise ValueError("仅可引用个人资料中的内容")
                documents[document_id] = {b["address"]: b["text"] for b in doc["blocks"]}
        text = documents[document_id].get(citation.address)
        if text is None or citation.quote not in text:
            raise ValueError(f"引用原文不匹配：{document_id}/{citation.address}")
