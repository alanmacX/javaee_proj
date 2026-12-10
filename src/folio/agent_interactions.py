"""Pause before a batch of edits, based on actual tool targets rather than model prose."""

from pathlib import Path

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import interrupt

from folio.errors import NotFoundError

_FILE_TOOLS = {
    "fill_template": ("template_id", {".docx", ".xlsx"}),
    "edit_document": ("document_id", {".docx", ".md", ".txt"}),
}


class FileWriteConfirmation(AgentMiddleware):
    def __init__(self, tools):
        self.ops = tools

    def _target(self, call):
        if spec := _FILE_TOOLS.get(call["name"]):
            target = call["args"].get(spec[0])
            if not isinstance(target, str) or not target:
                return None
            try:
                doc = self.ops.store.document(self.ops.workspace, target, with_blocks=False)
            except NotFoundError:
                return None
            if doc["role"] != "archived" and Path(doc["path"]).suffix.lower() in spec[1]:
                return {"id": target, "name": doc["name"]}
        return None

    def after_model(self, state, runtime):
        last = state["messages"][-1]
        if not isinstance(last, AIMessage) or not any(
            call["name"] in _FILE_TOOLS for call in last.tool_calls
        ):
            return None
        approved, rejected = self.ops.store.file_decisions(self.ops.workspace, self.ops.task)
        files = {
            target["id"]: target
            for call in last.tool_calls
            if (target := self._target(call))
        }
        pending = [file for key, file in files.items() if key not in approved | rejected]
        # On resume, the decision was already stored by the API; there is no new prompt.
        if pending:
            interrupt({"files": pending})
        return None

    def wrap_tool_call(self, request, handler):
        call = request.tool_call
        if target := self._target(call):
            approved, _ = self.ops.store.file_decisions(self.ops.workspace, self.ops.task)
            if target["id"] not in approved:
                return ToolMessage(
                    "用户未允许更改此文件。本轮不要再次尝试写入此文件。",
                    tool_call_id=call["id"], name=call["name"], status="error",
                )
        return handler(request)
