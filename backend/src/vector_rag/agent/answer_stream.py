"""区分可直接显示的回答增量和需要终稿替换的临时草稿。"""

import re

from agno.run.agent import RunEvent

from .contracts import VectorAgentChatRequest
from .tools import VectorTurnLedger

# 引用可能跨多个模型分片。普通 Markdown 链接和数组不应阻塞后续文本。
_REFERENCE = re.compile(r"\[(?:ref:|sql:|E\d)", re.IGNORECASE)
_PARTIAL_REFERENCE = re.compile(r"\[(?:r|re|ref|s|sq|sql|E)?$", re.IGNORECASE)


class AnswerStream:
    """按顺序接收模型分片，核验结束后仅补发尚未发布的后缀。"""

    def __init__(self, request: VectorAgentChatRequest, ledger: VectorTurnLedger):
        self._ledger = ledger
        self._strict = request.strict_citations
        self._preview = request.stream_draft and self._strict
        self._buffered = self._strict and not (request.stream_plain_text and request.mode == "auto")
        self._pending = ""
        self._sent = 0
        self._thinking = False

    def starts_thinking(self, event) -> bool:
        """每次工具调用后只报告一次思考状态，不转发模型内部推理文本。"""
        name = getattr(event, "event", None)
        if name in {RunEvent.tool_call_completed.value, RunEvent.tool_call_error.value}:
            self._thinking = False
        if self._thinking:
            return False
        self._thinking = name in {
            RunEvent.reasoning_started.value,
            RunEvent.reasoning_content_delta.value,
        } or (
            name == RunEvent.run_content.value and bool(getattr(event, "reasoning_content", None))
        )
        return self._thinking

    @property
    def previewing(self) -> bool:
        """仅对显式支持草稿替换的客户端发送待核验事件。"""
        return self._preview and self._buffered

    def draft_piece(self, piece: str) -> str:
        """切到草稿时补回上一分片末尾暂存的引用前缀。"""
        prefix, self._pending = self._pending, ""
        return prefix + piece

    def push(self, piece: str) -> str:
        """返回可立即显示的文本，遇到检索或引用后等待最终核验。"""
        if self._buffered:
            return ""
        if not self._strict:
            return piece
        text = self._pending + piece
        ledger = self._ledger
        if (
            ledger.evidences
            or ledger.sql_receipts
            or ledger.fact_checked
            or any(step.tool_name == "vector_search_knowledge" for step in ledger.steps)
            or _REFERENCE.search(text)
        ):
            self._buffered = True
            return ""
        partial = _PARTIAL_REFERENCE.search(text)
        self._pending = partial.group() if partial else ""
        visible = text[: partial.start()] if partial else text
        self._sent += len(visible)
        return visible

    def finish(self, draft: str, answer: str) -> str:
        """若核验改写了已显示的前缀，由 final 事件替换整条消息，避免增量拼接错位。"""
        if not self.previewing and self._strict and answer.startswith(draft[: self._sent]):
            return answer[self._sent :]
        return ""
