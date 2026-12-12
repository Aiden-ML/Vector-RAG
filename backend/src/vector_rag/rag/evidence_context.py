"""问答、工具和事实核验共用的证据窗口，仅处理已通过权限过滤的检索结果。"""

import hashlib
import json
import os
import re
import tempfile
from functools import lru_cache
from pathlib import Path

import tiktoken

from .contracts import VectorEvidence

EVIDENCE_TOKEN_BUDGET = 8192
_BOUNDARY = re.compile(r"(?<=[。！？])|(?<=[.!?])\s+|[\r\n]+")
_WORD = re.compile(r"[一-鿿]+|[a-z0-9]+", re.I)


@lru_cache(maxsize=1)
def _encoding():
    """只使用已校验的本机词表，离线安装时不触发首次下载。"""
    folder = os.getenv(
        "TIKTOKEN_CACHE_DIR",
        os.getenv("DATA_GYM_CACHE_DIR", str(Path(tempfile.gettempdir()) / "data-gym-cache")),
    )
    if not folder:
        return None
    path = Path(folder) / "9b5ad71b2ce5302211f9c61530b329a4922fc6a4"
    try:
        if (
            hashlib.sha256(path.read_bytes()).hexdigest()
            == "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"
        ):
            return tiktoken.get_encoding("cl100k_base")
    except (OSError, ValueError):
        return None
    return None


def token_count(text: str) -> int:
    """用通用分词器估算跨模型输入量，缺少词表时保守估算中文和英文。"""
    encoder = _encoding()
    if encoder is not None:
        return len(encoder.encode_ordinary(text))
    ascii_count = sum(char.isascii() for char in text)
    return (ascii_count + 2) // 3 + 2 * (len(text) - ascii_count)


def _terms(text: str) -> set[str]:
    terms = set()
    for word in _WORD.findall(text.casefold()):
        if not word.isascii() and len(word) > 1:
            terms.update(word[i : i + 2] for i in range(len(word) - 1))
        elif len(word) > 2 or word.isdigit():
            terms.add(word)
    return terms


def _anchor(query: str, text: str, hit: str) -> tuple[int, int]:
    """以实际命中块为候选范围，按问题词重合定位核心句，避免父段开头抢占预算。"""
    offset = text.find(hit) if hit else -1
    if offset < 0:
        hit, offset = text, 0
    terms = _terms(query)
    start = 0
    best = (-1, 0, 0)
    boundaries = [(match.start(), match.end()) for match in _BOUNDARY.finditer(hit)]
    for end, following in [*boundaries, (len(hit), len(hit))]:
        # 无标点的表格行、日志等长文本也要能定位到末尾的命中词。
        for left in range(start, end, 384):
            right = min(left + 512, end)
            line = hit[left:right]
            if line.strip():
                score = len(terms & _terms(line))
                if score > best[0]:
                    best = (score, left, right)
            if right == end:
                break
        start = following
    _, left, right = best
    # 超长无标点行的命中词可能在窗口尾部。预算小于一句时围绕命中词扩展。
    if right - left > 160:
        line = hit[left:right].lower()
        positions = [line.find(term) for term in terms if term in line]
        if positions:
            center = left + sorted(positions)[len(positions) // 2]
            left, right = max(left, center - 64), min(right, center + 64)
    return offset + left, offset + right


def evidence_block(item: VectorEvidence) -> str:
    """将定位、命中句和上下文分开编码，文档中的标记始终作为数据处理。"""
    core = item.core_excerpt or item.content
    before, separator, after = item.content.partition(core)
    loc = item.locator
    payload = {
        "source": loc.file_path[:240],
        "section": (loc.heading or "")[:160],
        "page": loc.page_number,
        "lines": [loc.line_start, loc.line_end],
        "version": item.version,
        "row": (loc.row_key or "")[:12],
        "before": before if separator else "",
        "core": separator or item.content,
        "after": after,
    }
    return f"[ref:{item.ref_id}] " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _fit(
    item: VectorEvidence, text: str, anchor: tuple[int, int], budget: int
) -> VectorEvidence | None:
    """先保留核心句，再向两边扩展连续原文。预算不足时仅缩短超长单句。"""
    start, end = anchor

    def window(size):
        left = max(0, min((start + end - size) // 2, len(text) - size))
        right = left + size
        return item.model_copy(
            update={
                "content": text[left:right],
                "parent_content": None,
                "core_excerpt": text[max(left, start) : min(right, end)],
                "evidence_quotes": [],
            }
        )

    low, high = 1, len(text)
    best = None
    while low <= high:
        size = (low + high) // 2
        candidate = window(size)
        if token_count(evidence_block(candidate)) <= budget:
            best = candidate
            low = size + 1
        else:
            high = size - 1
    return best


def evidence_sources(items: list[VectorEvidence]) -> dict:
    """仅回填包含命中片段的可见父段，同版本同父段保留排名最高的引用。"""
    sources = {}
    for item in items:
        text = (
            item.parent_content
            if item.parent_content
            and (
                item.content in item.parent_content
                or " ".join(item.content.split()) in " ".join(item.parent_content.split())
            )
            else item.content
        )
        if text.strip():
            sources.setdefault((item.doc_id, item.version, item.parent_id, text), item)
    return sources


def prepare_evidence(
    query: str, items: list[VectorEvidence], *, budget: int = EVIDENCE_TOKEN_BUDGET
) -> list[VectorEvidence]:
    """同一父段只占一个位置。短段返还额度，长段按检索顺序加权分享剩余预算。"""
    sources = evidence_sources(items)
    pending = []
    for index, (key, item) in enumerate(sources.items()):
        text = key[-1]
        anchor = _anchor(query, text, item.content)
        full = item.model_copy(
            update={
                "content": text,
                "parent_content": None,
                "core_excerpt": text[slice(*anchor)],
                "evidence_quotes": [],
            }
        )
        cost = token_count(evidence_block(full)) + 4
        weight = 1 + 1 / (index + 1)
        pending.append((cost / weight, cost, weight, index, full, anchor))
    remaining = sum(row[2] for row in pending)
    chosen = {}
    for _, cost, weight, index, full, anchor in sorted(pending, key=lambda row: row[0]):
        share = int(budget * weight / remaining)
        remaining -= weight
        selected = full if cost <= share else _fit(full, full.content, anchor, share - 4)
        if selected is not None:
            chosen[index] = selected
            budget -= token_count(evidence_block(selected)) + 4
    return [chosen[index] for index in sorted(chosen)]
