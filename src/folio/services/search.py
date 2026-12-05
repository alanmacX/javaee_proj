from folio.store import Store
from folio.tools.search import find_source_hits

SEARCH_GROUP_LIMIT = 50


def _snippet(text: str, query: str) -> str:
    width = 144
    text = " ".join(text.split())
    if len(text) <= width:
        return text

    folded = text.casefold()
    match = max(0, folded.find(" ".join(query.split())))
    if match and len(folded) != len(text):
        # Case folding can expand one source character into several characters.
        remaining = match
        for match, character in enumerate(text):
            remaining -= len(character.casefold())
            if remaining < 0:
                break
    start = max(0, match - width // 6)
    end = start + width
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def search_workspace(store: Store, workspace: str, q: str, limit: int):
    store.workspace(workspace)
    query = q.strip().casefold()
    if not query:
        return {"documents": [], "memories": [], "artifacts": [], "conversations": []}
    if "\0" in query:
        raise ValueError("检索词不能包含空字符")

    limit = max(1, min(SEARCH_GROUP_LIMIT, limit))
    hits = find_source_hits(store, workspace, [query], limit, include_memory_documents=False)
    documents = [
        {
            "document_id": hit["document_id"],
            "name": hit["name"],
            "role": "source",
            "offset": hit["offset"],
            "address": hit["address"],
            "snippet": _snippet(hit["text"], query),
        }
        for hit in hits
    ]
    exact_names = []
    partial_names = []
    matched_documents = {item["document_id"] for item in documents}
    for document in store.documents(workspace, include_memory_documents=False):
        name = document["name"].casefold()
        if query not in name:
            continue
        entry = {
            "document_id": document["id"], "name": document["name"], "role": document["role"],
            "snippet": document.get("doc_type") or "文件名匹配",
        }
        if query == name:
            exact_names.append(entry)
        elif document["id"] not in matched_documents:
            partial_names.append(entry)
    exact_ids = {entry["document_id"] for entry in exact_names}
    documents = [
        *exact_names,
        *(entry for entry in documents if entry["document_id"] not in exact_ids),
        *partial_names,
    ][:limit]
    artifacts = store.search_artifacts(workspace, query, limit)
    for artifact in artifacts:
        artifact["summary"] = _snippet(artifact["summary"], query)
    return {
        "documents": documents,
        "memories": store.search_memories(workspace, query, limit),
        "artifacts": artifacts,
        "conversations": store.search_conversations(workspace, query, limit),
    }
