"""Project recorded execution facts into workspace-safe, currently usable evidence links."""

from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit


def event_references(store, workspace, events):
    groups = defaultdict(set)
    for event in events:
        for ref in event["payload"].get("refs", []):
            if isinstance(ref.get("id"), str):
                groups[ref.get("kind")].add(ref["id"])
    resources = store.trace_reference_resources(workspace, groups)
    result = []
    for event in events:
        payload = (
            {} if event["kind"] in {"memory_suggestion", "memory_decision"}
            else dict(event["payload"])
        )
        if "refs" in payload:
            refs = []
            for original in payload["refs"]:
                ref = {
                    key: original[key]
                    for key in (
                        "kind",
                        "id",
                        "source_task_id",
                        "address",
                        "slot_index",
                        "offset",
                        "label",
                    )
                    if key in original
                }
                resource = resources.get((ref.get("kind"), ref.get("id")))
                ref["available"] = bool(resource) and (
                    "path" not in resource or Path(resource["path"]).is_file()
                )
                if resource and "name" in resource:
                    ref.setdefault("label", resource["name"])
                refs.append(ref)
            payload["refs"] = refs
        result.append({**event, "payload": payload})
    return result


def provider_public_summary(message, settings):
    # reasoning_content and generic reasoning blocks are private model state, not public summaries.
    summary = message.additional_kwargs.get("public_summary")
    if summary is None and (parts := message.additional_kwargs.get("public_summary_parts")):
        text_parts, declared = [], False
        for part in parts:
            if not isinstance(part, dict) or part.get("invalid"):
                return None
            if part.get("source") == "provider_public_summary":
                declared = True
            if not declared or not isinstance(part.get("text"), str):
                return None
            text_parts.append(part["text"])
        summary = {"source": "provider_public_summary", "text": "".join(text_parts)}
    if not isinstance(summary, dict) or summary.get("source") != "provider_public_summary":
        return None
    text = summary.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    if settings.api_key:
        text = text.replace(settings.api_key, "[密钥已隐藏]")
    return {
        "text": text.strip()[:12000],
        "source": "provider_public_summary",
        "provider": urlsplit(settings.base_url).hostname or "模型服务",
    }


def model_reasoning_text(message, settings) -> str | None:
    """Extract redacted model reasoning_content for the collapsible ThinkingPanel."""
    reasoning = (getattr(message, "additional_kwargs", None) or {}).get("reasoning_content")
    if not isinstance(reasoning, str) or not reasoning.strip():
        return None
    text = reasoning.strip()
    if settings.api_key:
        text = text.replace(settings.api_key, "[密钥已隐藏]")
    return text[:12000]
