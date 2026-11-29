import json
import logging

from langchain_openai import ChatOpenAI

from folio.config import Settings
from folio.documents import classify_document
from folio.services.runtime import Runtime
from folio.store import Store

logger = logging.getLogger(__name__)


def submit_classification(runtime: Runtime, workspace: str, doc_ids: list[str] | None):
    store = runtime.store
    store.workspace(workspace)
    settings = runtime.provider.snapshot()
    return runtime.enqueue(
        lambda: store.create_classification(workspace),
        lambda job, _queued_at: run_classification(
            store, workspace, job["id"], doc_ids, settings, runtime.model
        ),
    )


def run_classification(
    store: Store,
    workspace: str,
    job_id: str,
    doc_ids: list[str] | None,
    settings: Settings,
    model,
):
    store.set_classification(job_id, "running")
    try:
        mem_docs = {m["document_id"] for m in store.memories(workspace)}
        candidates = [d for d in store.documents(workspace) if d["id"] not in mem_docs]
        if doc_ids:
            wanted = set(doc_ids)
            candidates = [d for d in candidates if d["id"] in wanted]

        llm = None
        if settings.api_key and model is None:
            llm = ChatOpenAI(
                model=settings.model,
                api_key=settings.api_key,
                base_url=settings.base_url,
                use_responses_api=False,
                timeout=min(settings.model_timeout, 25),
                max_retries=0,
            )

        results = []
        for summary in candidates:
            doc = store.document(workspace, summary["id"])
            base_meta = classify_document(doc["name"], doc["role"], doc["blocks"])
            doc_type = base_meta["doc_type"]
            data_types = base_meta["data_types"]
            doc_summary = base_meta["summary"]

            if llm is not None:
                sample_text = "\n".join(b["text"] for b in doc["blocks"] if b["text"].strip())[
                    :1600
                ]
                prompt = (
                    "请对以下文档进行智能分类与数据类型识别，仅返回 JSON 对象，"
                    '格式为 {"doc_type":"简短中文类别(4-8字)","data_types":["类型1","类型2"],'
                    '"summary":"一句话结构与主题摘要(30字以内)"}。\n'
                    f"文件名：{doc['name']}\n角色：{doc['role']}\n内容摘录：\n{sample_text}"
                )
                try:
                    resp = llm.invoke(prompt)
                    raw = str(resp.content).strip()
                    start = raw.find("{")
                    end = raw.rfind("}")
                    if start != -1 and end > start:
                        parsed_json = json.loads(raw[start : end + 1])
                        if (
                            isinstance(parsed_json.get("doc_type"), str)
                            and parsed_json["doc_type"].strip()
                        ):
                            doc_type = parsed_json["doc_type"].strip()[:20]
                        if isinstance(parsed_json.get("data_types"), list):
                            merged_types = [
                                str(x).strip()[:16]
                                for x in parsed_json["data_types"]
                                if str(x).strip()
                            ]
                            if merged_types:
                                data_types = list(dict.fromkeys(merged_types + data_types))[:6]
                        if (
                            isinstance(parsed_json.get("summary"), str)
                            and parsed_json["summary"].strip()
                        ):
                            doc_summary = parsed_json["summary"].strip()[:80]
                except Exception:
                    logger.debug("LLM classification fallback for %s", doc["id"])

            store.update_document_classification(
                workspace, doc["id"], doc_type, data_types, doc_summary
            )
            results.append(
                {
                    "document_id": doc["id"],
                    "name": doc["name"],
                    "role": doc["role"],
                    "doc_type": doc_type,
                    "data_types": data_types,
                    "summary": doc_summary,
                }
            )
        store.set_classification(job_id, "completed", items=results)
    except Exception:
        logger.exception("Classification job %s failed", job_id)
        store.set_classification(job_id, "failed", error="文档分类识别失败，请稍后重试")
