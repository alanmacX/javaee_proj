from folio.documents.validation import DocumentValidationError


def missing_arguments(missing, targets, items):
    """Normalize the one-list tool contract without inferring semantic label equivalence."""
    if items is None:
        return missing, targets, {}, {}
    if missing is not None or targets is not None:
        raise DocumentValidationError(
            "mixed_missing_contracts",
            ["missing_items"],
            "missing_items 不能与 missing 或 missing_targets 同时提交",
            allowed=["missing_items", "missing + missing_targets"],
        )
    labels, mapped, conflicts, paths = [], {}, {}, {}
    for index, item in enumerate(items):
        description = item.get("description", "").strip()
        if not description or description in mapped:
            raise DocumentValidationError(
                "duplicate_missing_item" if description else "empty_missing_item",
                ["missing_items", index, "description"],
                "待补事项描述须非空且互不重复",
                received=description,
                allowed=labels,
            )
        labels.append(description)
        mapped[description] = item.get("targets", [])
        paths[description] = ["missing_items", index, "targets"]
        if item.get("unresolved_conflict") is not None:
            if type(item["unresolved_conflict"]) is not bool:
                raise DocumentValidationError(
                    "missing_conflict_type",
                    ["missing_items", index, "unresolved_conflict"],
                    "unresolved_conflict 须为 true 或 false",
                    received=item["unresolved_conflict"],
                    allowed=[True, False],
                )
            conflicts[description] = item["unresolved_conflict"]
    return labels, mapped, conflicts, paths


def reconcile_notices(prior, notices, *, task_id=None):
    current = list(dict.fromkeys(prior.get("notices") or []))
    history = list(prior.get("notices_history") or [])
    if notices is not None:
        replacement = list(dict.fromkeys(notices))
        for notice in current:
            if notice not in replacement:
                entry = {"notice": notice, **({"task_id": task_id} if task_id else {})}
                if entry not in history:
                    history.append(entry)
        current = replacement
    return {"notices": current, "notices_history": history}
