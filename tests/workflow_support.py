import io
import json
import time

from docx import Document
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI
from openpyxl import Workbook


class ScriptedModel(ChatOpenAI):
    """Exercise the real harness and tool dispatcher without a paid model request."""

    responses: list[AIMessage] = []
    offered_tools: set[str] = set()
    calls: int = 0
    inputs: list[list[str]] = []
    system_inputs: list[list[str]] = []
    tools_per_call: list[set[str]] = []
    tool_results: list[list[tuple[str, str, str]]] = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.offered_tools.update(t["function"]["name"] for t in kwargs.get("tools", []))
        self.inputs.append([str(m.content) for m in messages if m.type == "human"])
        self.system_inputs.append([str(m.content) for m in messages if m.type == "system"])
        self.tool_results.append(
            [(m.name, m.status, str(m.content)) for m in messages if m.type == "tool"]
        )
        self.tools_per_call.append({t["function"]["name"] for t in kwargs.get("tools", [])})
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        result = self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        msg = result.generations[0].message
        tool_call_chunks = [
            {
                "name": tc["name"],
                "args": json.dumps(tc.get("args", {}), ensure_ascii=False),
                "id": tc.get("id", ""),
                "index": idx,
            }
            for idx, tc in enumerate(getattr(msg, "tool_calls", None) or ())
        ]
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content=msg.content,
                additional_kwargs=dict(getattr(msg, "additional_kwargs", None) or {}),
                response_metadata=dict(getattr(msg, "response_metadata", None) or {}),
                usage_metadata=getattr(msg, "usage_metadata", None),
                tool_call_chunks=tool_call_chunks,
                **({"id": msg.id} if getattr(msg, "id", None) else {}),
            )
        )


def call(name, args, number):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": str(number)}])


def wait_task(client, base, task_id, *, approve_files=True):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        task = client.get(base + "/tasks/" + task_id).json()
        if approve_files and (pending := task.get("file_confirmation")):
            reply = client.post(f"{base}/tasks/{task_id}/file-confirmation", json={
                "id": pending["id"], "approved": True,
            })
            assert reply.status_code in {202, 409}, reply.text
        if task["status"] in {"completed", "failed", "cancelled", "interrupted", "recovery_failed"}:
            return task
        time.sleep(0.02)
    raise AssertionError("任务超时")


def template(suffix):
    output = io.BytesIO()
    if suffix == ".xlsx":
        book = Workbook()
        sheet = book.active
        sheet.title = "登记表"
        sheet["A1"] = "姓名"
        sheet.merge_cells("B1:C1")
        sheet["B1"] = "{{姓名}}"
        sheet["B1"].number_format = "@"
        sheet["A2"] = "总计"
        sheet["B2"] = "=1+1"
        book.save(output)
    else:
        doc = Document()
        doc.add_paragraph("员工登记表")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "姓名"
        run = table.cell(0, 1).paragraphs[0].add_run("{{姓名}}")
        run.bold = True
        doc.save(output)
    return output.getvalue()
