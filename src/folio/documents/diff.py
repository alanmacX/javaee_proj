"""Structured block-level document comparison (.docx / .xlsx / .pdf / .md / .txt)."""

from pathlib import Path


def diff_documents(
    path_a: Path,
    path_b: Path,
    *,
    label_a: str = "A",
    label_b: str = "B",
    max_diffs: int = 200,
) -> dict:
    """Compare two documents block by block and return added, removed, and changed items."""
    from folio.documents import parse

    blocks_a = {b["address"]: b["text"] for b in parse(path_a)}
    blocks_b = {b["address"]: b["text"] for b in parse(path_b)}

    added = [
        {"address": addr, "after": blocks_b[addr][:400]}
        for addr in blocks_b
        if addr not in blocks_a and blocks_b[addr].strip()
    ]
    removed = [
        {"address": addr, "before": blocks_a[addr][:400]}
        for addr in blocks_a
        if addr not in blocks_b and blocks_a[addr].strip()
    ]
    changed = [
        {"address": addr, "before": blocks_a[addr][:400], "after": blocks_b[addr][:400]}
        for addr in blocks_a
        if addr in blocks_b and blocks_a[addr] != blocks_b[addr]
    ]

    limit = max(1, min(500, max_diffs))
    identical = not (added or removed or changed)
    return {
        "summary": {
            "label_a": label_a,
            "label_b": label_b,
            "added": len(added),
            "removed": len(removed),
            "changed": len(changed),
            "identical": identical,
        },
        "added": added[:limit],
        "removed": removed[:limit],
        "changed": changed[:limit],
        "truncated": len(added) > limit or len(removed) > limit or len(changed) > limit,
    }
