"""Explicit @mention (subagent / database / knowledge base) and /command (skill / MCP) parsing."""

import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

SUBAGENT_MENTION_SPECS: list[dict[str, Any]] = [
    {
        "id": "knowledge_researcher",
        "kind": "subagent",
        "trigger": "@",
        "syntax": "@knowledge_researcher",
        "label": "知识库研究员",
        "label_en": "Knowledge Researcher",
        "description": "专注向量与关键词混合检索、引用核验与跨文档证据归纳。",
    },
    {
        "id": "data_analyst",
        "kind": "subagent",
        "trigger": "@",
        "syntax": "@data_analyst",
        "label": "SQL 数据分析师",
        "label_en": "SQL Data Analyst",
        "description": "专注外部数据库表结构探测、安全只读 SQL 查询与指标统计。",
    },
    {
        "id": "report_writer",
        "kind": "subagent",
        "trigger": "@",
        "syntax": "@report_writer",
        "label": "报告撰写员",
        "label_en": "Report Writer",
        "description": "专注整理结构化 Markdown 报告并保存到工作区 artifacts/。",
    },
]

SUBAGENT_ROLE_SET = {spec["id"] for spec in SUBAGENT_MENTION_SPECS}

_TOKEN_PATTERN = re.compile(
    r"(?<!\S)(?:@(?P<mention>(?:subagent|db|kb):[A-Za-z0-9_.-]+|knowledge_researcher|data_analyst|report_writer)|/(?P<cmd>(?:skill|mcp):[A-Za-z0-9_.-]+|[A-Za-z0-9][A-Za-z0-9_-]{1,63}))(?=\s|$)"
)


@dataclass
class ParsedInlineInvocations:
    cleaned_message: str
    target_subagent: str | None = None
    selected_db_connection_ids: list[UUID] = field(default_factory=list)
    selected_source_ids: list[UUID] = field(default_factory=list)
    selected_skills: list[str] = field(default_factory=list)
    selected_mcp_servers: list[str] = field(default_factory=list)


def parse_inline_invocations(
    message: str,
    *,
    known_skills: set[str],
    known_mcp_servers: set[str],
) -> ParsedInlineInvocations:
    """Parse explicit @subagent/@db/@kb and /skill|/mcp tokens from a user message."""
    result = ParsedInlineInvocations(cleaned_message=message.strip())
    spans_to_strip: list[tuple[int, int]] = []

    for match in _TOKEN_PATTERN.finditer(message):
        mention = match.group("mention")
        cmd = match.group("cmd")
        matched = False

        if mention:
            if mention in SUBAGENT_ROLE_SET:
                result.target_subagent = mention
                matched = True
            elif mention.startswith("subagent:"):
                role = mention.split(":", 1)[1].strip()
                if role in SUBAGENT_ROLE_SET:
                    result.target_subagent = role
                    matched = True
            elif mention.startswith("db:"):
                raw_id = mention.split(":", 1)[1].strip()
                try:
                    uid = UUID(raw_id)
                except ValueError:
                    uid = None
                if uid is not None:
                    if uid not in result.selected_db_connection_ids:
                        result.selected_db_connection_ids.append(uid)
                    matched = True
            elif mention.startswith("kb:"):
                raw_id = mention.split(":", 1)[1].strip()
                try:
                    uid = UUID(raw_id)
                except ValueError:
                    uid = None
                if uid is not None:
                    if uid not in result.selected_source_ids:
                        result.selected_source_ids.append(uid)
                    matched = True

        elif cmd:
            if cmd.startswith("skill:"):
                name = cmd.split(":", 1)[1].strip()
                if name:
                    if name not in result.selected_skills:
                        result.selected_skills.append(name)
                    matched = True
            elif cmd.startswith("mcp:"):
                name = cmd.split(":", 1)[1].strip()
                if name:
                    if name not in result.selected_mcp_servers:
                        result.selected_mcp_servers.append(name)
                    matched = True
            else:
                # Bare /<name>: match known skill first, then known MCP server
                if cmd in known_skills:
                    if cmd not in result.selected_skills:
                        result.selected_skills.append(cmd)
                    matched = True
                elif cmd in known_mcp_servers:
                    if cmd not in result.selected_mcp_servers:
                        result.selected_mcp_servers.append(cmd)
                    matched = True

        if matched:
            spans_to_strip.append((match.start(), match.end()))

    if spans_to_strip:
        parts: list[str] = []
        last = 0
        for start, end in spans_to_strip:
            # Trim at most one adjacent horizontal space so newlines and Markdown indentation stay intact
            seg_end = start
            next_start = end
            if next_start < len(message) and message[next_start] in {" ", "\t"}:
                next_start += 1
            elif seg_end > last and message[seg_end - 1] in {" ", "\t"}:
                seg_end -= 1
            parts.append(message[last:seg_end])
            last = next_start
        parts.append(message[last:])
        cleaned = "".join(parts).strip("\r\n")
        if cleaned.strip():
            result.cleaned_message = cleaned

    return result
