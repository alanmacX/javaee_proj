import re

from folio.documents.xlsx_display import searchable_block_text
from folio.documents.xlsx_read import EXCEL_ADDR_RE, EXCEL_COMPACT_ROW_RE
from folio.store import Store


def _subterms(query: str) -> list[str]:
    parts = [p for p in re.split(r"[\s,，、/：:;；()（）\-]+", query) if len(p) >= 2]
    grams: list[str] = []
    for part in parts:
        if len(part) >= 4 and re.search(r"[\u4e00-\u9fff]", part):
            grams.extend(part[i : i + 2] for i in range(len(part) - 1))
    return list(dict.fromkeys(parts + grams))


def _row_key(address: str) -> str | None:
    excel = EXCEL_ADDR_RE.match(address)
    if excel:
        return f"xl:{excel.group('sheet')}:{excel.group('row')}"
    if address.startswith("table:") and "/row:" in address:
        return address.rsplit("/cell:", 1)[0]
    return None


def _row_context_map(blocks: list[dict], *, target_rows: set[str] | None = None) -> dict[str, str]:
    """Group table cells by row so search hits expose sibling label/value pairs."""
    groups: dict[str, list[str]] = {}
    addr_to_group: dict[str, str] = {}
    for b in blocks:
        text = b["text"].strip()
        if not text:
            continue
        addr = b["address"]
        key = _row_key(addr)
        if key is None or (target_rows is not None and key not in target_rows):
            continue
        groups.setdefault(key, []).append(f"{addr}={text[:80]}")
        addr_to_group[addr] = key
    return {
        addr: " | ".join(groups[key][:8])
        for addr, key in addr_to_group.items()
        if len(groups.get(key, [])) > 1
    }


def _add_row_context(store: Store, workspace: str, hits: list[dict]):
    needed_rows: dict[str, set[str]] = {}
    for hit in hits:
        address = hit["address"]
        if not (EXCEL_ADDR_RE.fullmatch(address) or address.startswith("table:")):
            continue
        if key := _row_key(address):
            needed_rows.setdefault(hit["document_id"], set()).add(key)
    context_by_doc = {
        doc_id: _row_context_map(store.document(workspace, doc_id)["blocks"], target_rows=keys)
        for doc_id, keys in needed_rows.items()
    }
    for hit in hits:
        row_context = context_by_doc.get(hit["document_id"], {}).get(hit["address"])
        if row_context:
            hit["row_context"] = row_context


def _fallback_search(
    store: Store,
    workspace: str,
    terms: list[str],
    limit: int,
    *,
    include_memory_documents: bool,
    include_row_context: bool,
):
    query_subterms = {t: _subterms(t) for t in terms}

    hits = []
    for summary in store.documents(workspace, include_memory_documents=include_memory_documents):
        if summary["role"] != "source":
            continue
        doc = store.document(workspace, summary["id"])
        row_ctx = _row_context_map(doc["blocks"]) if len(doc["blocks"]) <= 2000 else {}
        doc_name_low = doc["name"].casefold()
        for offset, block in enumerate(doc["blocks"]):
            raw_text = block["text"]
            if not raw_text.strip():
                continue
            low = searchable_block_text(block).casefold()
            ctx_low = row_ctx.get(block["address"], "").casefold()
            score = 0.0
            for term in terms:
                if term in low:
                    score += 10.0
                elif ctx_low and term in ctx_low:
                    score += 6.0
                else:
                    subs = query_subterms[term]
                    matched = sum(1 for sub in subs if sub in low)
                    if matched >= 2:
                        score += min(5.0, matched * 1.5)
                    elif ctx_low:
                        ctx_matched = sum(1 for sub in subs if sub in ctx_low)
                        if ctx_matched >= 2:
                            score += min(3.5, ctx_matched * 1.0)
                if len(term) >= 2 and term in doc_name_low:
                    score += 1.0
            if score > 0:
                entry = {
                    "document_id": doc["id"],
                    "name": doc["name"],
                    **block,
                    "offset": offset,
                    "score": round(score, 2),
                }
                if include_row_context and block["address"] in row_ctx:
                    entry["row_context"] = row_ctx[block["address"]]
                hits.append(entry)
    return sorted(hits, key=lambda hit: hit["score"], reverse=True)[:limit]


def find_source_hits(
    store: Store,
    workspace: str,
    terms: list[str],
    limit: int,
    *,
    include_memory_documents: bool = True,
    include_row_context: bool = False,
):
    if include_memory_documents:
        hits = store.search_sources(workspace, terms, limit)
    else:
        hits = store.search_sources(workspace, terms, limit, include_memory_documents=False)
    name_hits = []
    for summary in store.documents(workspace, include_memory_documents=include_memory_documents):
        if summary["role"] != "source":
            continue
        name = summary["name"].casefold()
        exact = any(term == name for term in terms)
        if not exact and not any(term in name for term in terms):
            continue
        doc = store.document(workspace, summary["id"])
        offset, block = next(
            ((index, block) for index, block in enumerate(doc["blocks"]) if block["text"].strip()),
            (None, None),
        )
        if block is not None:
            name_hits.append({
                "document_id": doc["id"], "name": doc["name"], **block,
                "offset": offset, "score": 1000 if exact else 100,
            })
    if not hits and not name_hits:
        hits = _fallback_search(
            store, workspace, terms, limit,
            include_memory_documents=include_memory_documents,
            include_row_context=include_row_context,
        )
    merged = {}
    for hit in [*hits, *name_hits]:
        key = hit["document_id"], hit["address"]
        if key not in merged or hit["score"] > merged[key]["score"]:
            merged[key] = hit
    result = sorted(merged.values(), key=lambda hit: hit["score"], reverse=True)[:limit]
    if include_row_context:
        _add_row_context(store, workspace, result)
    return result


def search_sources(store: Store, workspace: str, queries: list[str], limit: int):
    limit = max(1, min(50, limit))
    terms = list(dict.fromkeys(q.casefold().strip() for q in queries if q.strip()))
    if len(terms) > 30 or any(len(term) > 200 or "\0" in term for term in terms):
        raise ValueError("检索词最多 30 个，每个最多 200 字")
    if not terms:
        raise ValueError("提供至少一个有效关键词")
    hits = find_source_hits(store, workspace, terms, limit, include_row_context=True)
    for hit in hits:
        address = hit["address"]
        if cell := EXCEL_ADDR_RE.fullmatch(address):
            hit.update(sheet=cell["sheet"], row=int(cell["row"]))
            continue
        sheet, separator, coordinates = address.rpartition("!")
        if separator and (row := EXCEL_COMPACT_ROW_RE.fullmatch(coordinates)):
            hit.update(sheet=sheet, row=int(row[1]))
    return hits
