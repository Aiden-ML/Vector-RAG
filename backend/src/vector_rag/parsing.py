"""解析大小受限的原件，清除个人信息时保留原文定位。"""

import io
import json
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from importlib import import_module
from pathlib import PurePosixPath

from cocoindex.ops.text import RecursiveSplitter
from haystack import Document as VectorDocument
from haystack.components.preprocessors import RecursiveDocumentSplitter
from markdown_it import MarkdownIt
from pypdf import PdfReader
from tree_sitter import Language, Parser

# 损坏 PDF 的诊断可能包含原件内容，因此改用清洗报告。
logging.getLogger("pypdf").addHandler(logging.NullHandler())
logging.getLogger("pypdf").propagate = False

CODE_LANGUAGES = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".go": "go",
    ".java": "java",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
}
FILE_EXTENSIONS = {".md", ".markdown", ".txt", ".pdf"}
SYMBOLS = {
    "decorated_definition",
    "function_definition",
    "function_declaration",
    "method_declaration",
    "class_definition",
    "class_declaration",
    "class_specifier",
    "interface_declaration",
    "interface_definition",
    "struct_item",
    "impl_item",
    "function_item",
    "type_declaration",
    "export_statement",
}
REDACTIONS = {
    "api_key": re.compile(
        r"""(?i)(?:\b(?:api[_ -]?key|access[_ -]?token|client[_ -]?secret)\b['"]?[ \t]*[:=][ \t]*|(?<=Bearer )[ \t]*)(?:"[^"\n]*"|'[^'\n]*'|[^\s,;}\]]+)|\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{12,}|AKIA[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{20,})\b"""
    ),
    "password": re.compile(
        r"""(?i)\b(?:password|passwd|pwd)\b['"]?[ \t]*[:=][ \t]*(?:"[^"\n]*"|'[^'\n]*'|[^\s,;}\]]+)"""
    ),
    "email": re.compile(r"(?i)[\w.!#$%&'*+/=?^_{}|~-]+@[\w.-]+\.[a-z]{2,}"),
    "phone": re.compile(
        r"(?<!\w)(?:\+?86[ -]?)?1[3-9]\d{9}(?!\w)|(?<!\w)(?:\+1[ -]?)?(?:\(\d{3}\)|\d{3})[ -]\d{3}[ -]\d{4}(?!\w)"
    ),
}
PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN (?P<label>(?:[A-Z0-9]+ )*PRIVATE KEY)-----"
    r".*?(?:-----END (?P=label)-----|\Z)",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class Locator:
    file_path: str
    heading: str | None = None
    page_number: int | None = None
    line_start: int = 1
    line_end: int = 1
    row_key: str | None = None

    def as_payload(self) -> dict:
        payload = asdict(self)
        if self.row_key is None:
            del payload["row_key"]
        return payload


@dataclass(frozen=True)
class Block:
    text: str
    locator: Locator
    fences: tuple[tuple[int, int], ...] = ()


@dataclass
class Parsed:
    parents: list[tuple[Block, list[Block]]]
    report: dict


class QualityError(Exception):
    """解析被永久拒绝，附带已脱敏的报告。"""

    def __init__(self, code: str, report: dict):
        super().__init__(code)
        self.code = code
        self.report = {**report, "gate": "rejected", "reason": code}


def redact(text: str, hits: Counter | None = None) -> str:
    """替换敏感值并保持原有行号偏移。"""
    text = unicodedata.normalize("NFKC", text)
    for rule, pattern in REDACTIONS.items():
        text, count = pattern.subn(f"[REDACTED_{rule.upper()}]", text)
        if hits is not None and count:
            hits[rule] += count
    return text


def _redact_private_keys(text: str, hits: Counter) -> str:
    # 保留行号偏移。密钥结束标记缺失时，一直遮盖到原文末尾。
    clean, count = PRIVATE_KEY_BLOCK.subn(
        lambda match: "[REDACTED_PRIVATE_KEY]" + "\n" * match[0].count("\n"), text
    )
    if count:
        hits["private_key"] += count
    return clean


def _normalize_layout(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", " ").replace("\v", " ")


def supported(path: str, kind: str) -> bool:
    """判断对应数据源的解析器是否支持文件扩展名。"""
    extension = PurePosixPath(path).suffix.lower()
    return extension in {
        "code": CODE_LANGUAGES,
        "file": FILE_EXTENSIONS | CODE_LANGUAGES.keys(),
        "database": {".json", ".jsonl"},
    }.get(kind, ())


def _lines(text: str) -> list[str]:
    return text.removesuffix("\n").split("\n")


def _range(lines: list[str], location: Locator, start: int, end: int) -> Block:
    return Block(
        "\n".join(lines[start:end]),
        replace(
            location, line_start=location.line_start + start, line_end=location.line_start + end - 1
        ),
    )


def _markdown(text: str, path: str) -> list[Block]:
    lines = _lines(text)
    tokens = MarkdownIt("commonmark").parse(text)
    fences = iter(
        (token.map[0], token.map[1]) for token in tokens if token.type in {"fence", "code_block"}
    )
    fence = next(fences, None)
    headings = [
        (token.map[0], int(token.tag[1:]), tokens[index + 1].content)
        for index, token in enumerate(tokens)
        if token.type == "heading_open"
    ]
    boundaries = headings + [(len(lines), 0, "")]
    stack = []
    start = 0
    heading = None
    blocks = []
    for end, level, title in boundaries:
        if start < end:
            block = _range(lines, Locator(path, heading), start, end)
            spans = []
            while fence and fence[0] < end:
                spans.append((fence[0] - start, fence[1] - start))
                fence = next(fences, None)
            blocks.append(replace(block, fences=tuple(spans)))
        stack = [(depth, name) for depth, name in stack if depth < level]
        stack.append((level, redact(title)))
        heading = " / ".join(name for _, name in stack)[:500]
        start = end
    return blocks


@lru_cache
def _language(language: str) -> Language:
    module = import_module(f"tree_sitter_{'typescript' if language == 'tsx' else language}")
    factory = f"language_{language}" if language in {"tsx", "typescript"} else "language"
    return Language(getattr(module, factory)())


def _code(text: str, path: str, language: str) -> list[Block]:
    lines = _lines(text)
    encoded = text.encode()
    tree = Parser(_language(language)).parse(encoded)
    nodes = list(reversed(tree.root_node.named_children))
    spans = []
    while nodes:
        node = nodes.pop()
        if node.type in SYMBOLS:
            end = node.end_point.row + bool(node.end_point.column)
            spans.append((node.start_point.row, end))
        else:
            nodes.extend(reversed(node.named_children))
    blocks = []
    start = 0
    for left, right in spans:
        if left < start:
            continue
        if start < left:
            blocks.append(_range(lines, Locator(path), start, left))
        blocks.append(_range(lines, Locator(path), left, right))
        start = right
    if start < len(lines):
        blocks.append(_range(lines, Locator(path), start, len(lines)))
    return blocks


def _pdf(content: bytes, path: str, max_pages: int, max_chars: int, hits: Counter) -> list[Block]:
    reader = PdfReader(io.BytesIO(content), strict=True)
    if reader.is_encrypted:
        raise ValueError("encrypted PDF")
    if len(reader.pages) > max_pages:
        raise QualityError("page_limit", {})
    pages = []
    chars = 0
    for page in reader.pages:
        text = page.extract_text() or ""
        chars += len(text)
        if chars > max_chars:
            raise QualityError("text_limit", {})
        pages.append(_normalize_layout(text))
    redacted_lines = _redact_private_keys("\n".join(pages), hits).split("\n")
    blocks = []
    offset = 0
    for number, page_text in enumerate(pages, 1):
        next_offset = offset + page_text.count("\n") + 1
        text = "\n".join(redacted_lines[offset:next_offset])
        lines = _lines(text)
        blocks.append(_range(lines, Locator(path, page_number=number), 0, len(lines)))
        offset = next_offset
    return blocks


def _split_children(
    block: Block,
    extension: str,
    splitter: RecursiveSplitter,
    text_splitter: RecursiveDocumentSplitter,
    *,
    chunk_size: int = 1400,
    min_chunk_size: int = 240,
    chunk_overlap: int = 100,
) -> list[Block]:
    children = []
    start = 0
    lines = block.text.split("\n")
    pieces = [*block.fences, (len(lines), len(lines))]
    for left, right in pieces:
        if start < left:
            segment = _range(lines, block.locator, start, left)
            if extension not in CODE_LANGUAGES:
                result = text_splitter.run(documents=[VectorDocument(content=segment.text)])
                for chunk in result["documents"]:
                    text = chunk.content or ""
                    if sum(char.isalnum() for char in text) < 4:
                        continue
                    offset = chunk.meta["split_idx_start"]
                    line_start = segment.locator.line_start + segment.text.count("\n", 0, offset)
                    line_end = line_start + text.rstrip("\n").count("\n")
                    children.append(
                        Block(
                            text,
                            replace(segment.locator, line_start=line_start, line_end=line_end),
                        )
                    )
            else:
                for chunk in splitter.split(
                    segment.text,
                    chunk_size,
                    min_chunk_size=min_chunk_size,
                    chunk_overlap=chunk_overlap,
                    language=extension,
                ):
                    location = replace(
                        segment.locator,
                        line_start=segment.locator.line_start + chunk.start.line - 1,
                        line_end=segment.locator.line_start
                        + chunk.end.line
                        - 1
                        - (chunk.end.column == 1 and chunk.end.line > chunk.start.line),
                    )
                    if sum(char.isalnum() for char in chunk.text) >= 4:
                        children.append(Block(chunk.text, location))
        if left < right:
            fence = _range(lines, block.locator, left, right)
            if len(fence.text.encode()) > 12_000:
                raise QualityError("code_fence_limit", {})
            children.append(fence)
        start = right
    return children


def _database_rows(text: str, path: str, hits: Counter) -> list[Block]:
    """每个源记录生成一个父块，用稳定的主键摘要关联来源。"""
    blocks = []
    for number, line in enumerate(_lines(text), 1):
        record = json.loads(line)
        row_key = record["row_key"]
        if not re.fullmatch(r"[0-9a-f]{64}", row_key):
            raise ValueError("Invalid row key")
        data = json.dumps(record["data"], ensure_ascii=False, sort_keys=True)
        clean = _redact_private_keys(data, hits)
        blocks.append(
            Block(clean, Locator(path, line_start=number, line_end=number, row_key=row_key))
        )
    return blocks


def parse_original(
    content: bytes,
    path: str,
    max_chars: int,
    max_pages: int,
    *,
    chunk_size: int = 1400,
    min_chunk_size: int = 240,
    chunk_overlap: int = 100,
) -> Parsed:
    """返回清洗后的父子块，或返回包含规则计数的拒绝结果。"""
    report = {"redactions": {}, "input_bytes": len(content), "filtered_blocks": 0}
    if not content:
        raise QualityError("empty_original", report)
    extension = PurePosixPath(path).suffix.lower()
    hits = Counter()
    try:
        if extension == ".pdf":
            blocks = _pdf(content, path, max_pages, max_chars, hits)
        else:
            text = _normalize_layout(content.decode("utf-8-sig"))
            if len(text) > max_chars:
                raise QualityError("text_limit", report)
            if extension == ".jsonl":
                blocks = _database_rows(text, path, hits)
            elif extension in CODE_LANGUAGES:
                text = _redact_private_keys(text, hits)
                blocks = _code(text, path, CODE_LANGUAGES[extension])
            elif extension in {".md", ".markdown"}:
                text = _redact_private_keys(text, hits)
                blocks = _markdown(text, path)
            else:
                text = _redact_private_keys(text, hits)
                lines = _lines(text)
                blocks = [_range(lines, Locator(path), 0, len(lines))]
    except QualityError as error:
        raise QualityError(error.code, {**report, **error.report}) from None
    except Exception:
        raise QualityError("invalid_original", report) from None

    report["redactions"] = dict(hits)
    if len(blocks) > 3000:
        raise QualityError("chunk_limit", report)
    character_count = sum(len(block.text) for block in blocks)
    useful = sum(char.isalnum() for block in blocks for char in block.text)
    controls = sum(
        unicodedata.category(char) == "Cc" and char not in "\n\t\r"
        for block in blocks
        for char in block.text
    )
    if useful < 4 or useful / max(1, character_count) < 0.06 or controls:
        raise QualityError("low_quality_text", report)

    parents = []
    splitter = RecursiveSplitter()
    text_splitter = RecursiveDocumentSplitter(
        split_length=chunk_size,
        split_overlap=chunk_overlap,
        split_unit="char",
        separators=[r"\n\n", r"\n", r"[。！？]", " "],
    )
    for raw in blocks:
        clean = redact("\n".join(line.rstrip() for line in raw.text.split("\n")), hits)
        parent = replace(raw, text=clean)
        try:
            children = _split_children(
                parent,
                extension,
                splitter,
                text_splitter,
                chunk_size=chunk_size,
                min_chunk_size=min_chunk_size,
                chunk_overlap=chunk_overlap,
            )
        except QualityError as error:
            raise QualityError(error.code, {**report, "redactions": dict(hits)}) from None
        if children:
            parents.append((parent, children))
        else:
            report["filtered_blocks"] += 1
    report["redactions"] = dict(hits)
    if not parents:
        raise QualityError("no_valid_chunks", report)
    child_count = sum(len(children) for _, children in parents)
    if child_count > 3000:
        raise QualityError("chunk_limit", report)
    report.update(gate="passed", parent_count=len(parents), child_count=child_count)
    return Parsed(parents, report)
