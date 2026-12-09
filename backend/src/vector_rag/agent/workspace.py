"""Owner-isolated workspace tree preview and safe file read/write for Vector Agent."""

import hashlib
import mimetypes
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select

from ..core.errors import VectorError, not_found
from ..models import Document, DocVersion, ParentChunk, Source
from ..platform import Platform

WorkspaceScope = Literal["knowledge", "artifacts"]
MAX_ARTIFACT_BYTES = 512 * 1024
MAX_PREVIEW_CHARS = 32_000


def _user_artifact_root(platform: Platform, user_id: str) -> Path:
    digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:32]
    root = (platform.settings.originals_path / "_workspaces" / digest).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize_rel_path(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned or "\x00" in cleaned or ":" in cleaned:
        raise VectorError("invalid_path", "Invalid relative workspace path", 422)
    posix = PurePosixPath(cleaned)
    if posix.is_absolute() or any(part in {"", ".", ".."} for part in posix.parts):
        raise VectorError("invalid_path", "Workspace path must be relative without '..'", 422)
    return "/".join(posix.parts)


def _resolve_artifact_path(platform: Platform, user_id: str, rel_path: str) -> tuple[Path, str]:
    normalized = _sanitize_rel_path(rel_path)
    root = _user_artifact_root(platform, user_id)
    target = (root / normalized).resolve()
    if not target.is_relative_to(root) or target == root:
        raise VectorError("invalid_path", "Workspace path escapes user sandbox", 422)
    return target, normalized


def _insert_tree_file(
    root_children: dict[tuple[str, str], Any],
    *,
    rel_path: str,
    scope: WorkspaceScope,
    meta: dict[str, Any],
) -> None:
    parts = rel_path.split("/")
    cursor = root_children
    prefix_parts: list[str] = []
    for part in parts[:-1]:
        prefix_parts.append(part)
        dir_path = "/".join(prefix_parts)
        dir_key = ("dir", part)
        node = cursor.get(dir_key)
        if node is None:
            node = {
                "name": part,
                "path": dir_path,
                "type": "dir",
                "scope": scope,
                "_children": {},
            }
            cursor[dir_key] = node
        cursor = node["_children"]
    leaf = parts[-1]
    cursor[("file", leaf)] = {
        "name": leaf,
        "path": rel_path,
        "type": "file",
        "scope": scope,
        **meta,
    }


def _finalize_tree(mapping: dict[tuple[str, str], Any]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for key in sorted(mapping.keys(), key=lambda k: (k[0] != "dir", k[1].lower())):
        item = dict(mapping[key])
        if item["type"] == "dir":
            raw_children = item.pop("_children")
            item["children"] = _finalize_tree(raw_children)
        nodes.append(item)
    return nodes


def _language_hint(path: str) -> str:
    ext = Path(path).suffix.lower()
    mapping = {
        ".py": "python",
        ".md": "markdown",
        ".sql": "sql",
        ".json": "json",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".toml": "toml",
        ".ts": "typescript",
        ".tsx": "tsx",
        ".js": "javascript",
        ".jsx": "jsx",
        ".go": "go",
        ".rs": "rust",
        ".java": "java",
        ".txt": "text",
        ".csv": "csv",
        ".html": "html",
        ".css": "css",
    }
    return mapping.get(ext, mimetypes.guess_type(path)[0] or "text")


async def build_workspace_tree(
    platform: Platform,
    user_id: str,
    *,
    scope: Literal["all", "knowledge", "artifacts"] = "all",
    prefix: str = "",
) -> dict[str, Any]:
    """Return nested folder tree for the user's knowledge documents and sandbox artifacts."""
    norm_prefix = _sanitize_rel_path(prefix) if prefix.strip() else ""
    sections: list[dict[str, Any]] = []
    total_files = 0

    if scope in {"all", "knowledge"}:
        knowledge_map: dict[str, Any] = {}
        async with platform.sessions() as session:
            doc_rows = (
                await session.execute(
                    select(Document, Source.name)
                    .outerjoin(
                        Source,
                        (Source.id == Document.source_id) & (Source.user_id == Document.user_id),
                    )
                    .where(
                        Document.user_id == user_id,
                        Document.deleted_at.is_(None),
                        Document.active_version.is_not(None),
                    )
                    .order_by(Document.file_path.asc(), Document.source_id.asc(), Document.id.asc())
                    .limit(1000)
                )
            ).all()
        normalized_rows: list[tuple[Document, str, str]] = []
        path_counts: Counter[str] = Counter()
        for doc, source_name in doc_rows:
            fp = doc.file_path.strip().replace("\\", "/").lstrip("/")
            if not fp:
                continue
            normalized_rows.append((doc, str(source_name or ""), fp))
            path_counts[fp] += 1

        for doc, source_name, fp in normalized_rows:
            tree_rel_path = f"@source/{doc.source_id}/{fp}" if path_counts[fp] > 1 else fp
            if norm_prefix and not (
                tree_rel_path == norm_prefix
                or tree_rel_path.startswith(norm_prefix + "/")
                or fp == norm_prefix
                or fp.startswith(norm_prefix + "/")
            ):
                continue
            _insert_tree_file(
                knowledge_map,
                rel_path=tree_rel_path,
                scope="knowledge",
                meta={
                    "doc_id": str(doc.id),
                    "source_id": str(doc.source_id),
                    "source_name": source_name,
                    "file_path": fp,
                    "version": doc.active_version,
                    "language": _language_hint(fp),
                },
            )
            total_files += 1
        sections.append(
            {
                "name": "knowledge",
                "path": "",
                "type": "dir",
                "scope": "knowledge",
                "children": _finalize_tree(knowledge_map),
            }
        )

    if scope in {"all", "artifacts"}:
        artifact_map: dict[str, Any] = {}
        root = _user_artifact_root(platform, user_id)
        for item in sorted(root.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(root).as_posix()
            if norm_prefix and not (rel == norm_prefix or rel.startswith(norm_prefix + "/")):
                continue
            _insert_tree_file(
                artifact_map,
                rel_path=rel,
                scope="artifacts",
                meta={
                    "size_bytes": item.stat().st_size,
                    "language": _language_hint(rel),
                },
            )
            total_files += 1
        sections.append(
            {
                "name": "artifacts",
                "path": "",
                "type": "dir",
                "scope": "artifacts",
                "children": _finalize_tree(artifact_map),
            }
        )

    return {"scope": scope, "total_files": total_files, "roots": sections}


def _parse_source_qualified_path(norm_path: str) -> tuple[UUID, str] | None:
    parts = norm_path.split("/", 2)
    if len(parts) == 3 and parts[0] in {"@source", "sources"} and parts[2]:
        try:
            return UUID(parts[1]), parts[2]
        except ValueError:
            return None
    return None


async def read_workspace_file(
    platform: Platform,
    user_id: str,
    *,
    scope: WorkspaceScope,
    path: str,
    doc_id: UUID | None = None,
    start_line: int = 1,
    end_line: int = 200,
) -> dict[str, Any]:
    """Read a bounded line range from an owned knowledge document or sandbox artifact."""
    norm = _sanitize_rel_path(path)
    safe_start = max(1, int(start_line))
    safe_end = max(safe_start, min(int(end_line), safe_start + 500))

    raw_text: str
    meta: dict[str, Any] = {}

    if scope == "artifacts":
        target, norm = _resolve_artifact_path(platform, user_id, norm)
        if not target.is_file():
            raise not_found()
        raw_bytes = target.read_bytes()
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        meta["size_bytes"] = len(raw_bytes)
    else:
        source_qualified = _parse_source_qualified_path(norm)
        async with platform.sessions() as session:
            base = select(Document).where(
                Document.user_id == user_id,
                Document.deleted_at.is_(None),
                Document.active_version.is_not(None),
            )
            if doc_id is not None:
                doc = await session.scalar(base.where(Document.id == doc_id))
            elif norm.startswith("@source/") and source_qualified is not None:
                src_uuid, inner_path = source_qualified
                doc = await session.scalar(
                    base.where(Document.source_id == src_uuid, Document.file_path == inner_path)
                )
            else:
                doc = await session.scalar(
                    base.where(Document.file_path == norm).order_by(
                        Document.source_id.asc(), Document.id.asc()
                    )
                )
                if doc is None and source_qualified is not None:
                    src_uuid, inner_path = source_qualified
                    doc = await session.scalar(
                        base.where(
                            Document.source_id == src_uuid,
                            Document.file_path == inner_path,
                        )
                    )
            if doc is None or doc.active_version is None:
                raise not_found()
            ver = await session.get(DocVersion, (user_id, doc.id, doc.active_version))
            parents = (
                await session.scalars(
                    select(ParentChunk)
                    .where(
                        ParentChunk.user_id == user_id,
                        ParentChunk.doc_id == doc.id,
                        ParentChunk.version == doc.active_version,
                    )
                    .order_by(ParentChunk.id)
                )
            ).all()
        meta["doc_id"] = str(doc.id)
        meta["source_id"] = str(doc.source_id)
        meta["file_path"] = doc.file_path
        meta["version"] = doc.active_version
        raw_text = ""
        if ver is not None:
            try:
                raw_bytes = platform.objects.read(user_id, ver.raw_sha256)
                raw_text = raw_bytes.decode("utf-8", errors="replace")
                meta["size_bytes"] = len(raw_bytes)
            except Exception:
                raw_text = ""
        if not raw_text:
            raw_text = "\n\n".join(p.content for p in parents)
            meta["size_bytes"] = len(raw_text.encode("utf-8"))

    lines = raw_text.splitlines()
    total_lines = len(lines)
    sliced = lines[safe_start - 1 : safe_end]
    joined = "\n".join(sliced)
    truncated = len(joined) > MAX_PREVIEW_CHARS or safe_end < total_lines
    if len(joined) > MAX_PREVIEW_CHARS:
        joined = joined[:MAX_PREVIEW_CHARS] + "\n...[truncated]"

    return {
        "scope": scope,
        "path": norm,
        "language": _language_hint(norm),
        "start_line": safe_start,
        "end_line": min(safe_end, total_lines) if total_lines else 0,
        "total_lines": total_lines,
        "truncated": truncated,
        "content": joined,
        **meta,
    }


def write_workspace_artifact(
    platform: Platform,
    user_id: str,
    *,
    path: str,
    content: str,
) -> dict[str, Any]:
    """Write a UTF-8 file strictly inside the authenticated user's artifact sandbox."""
    target, norm = _resolve_artifact_path(platform, user_id, path)
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_ARTIFACT_BYTES:
        raise VectorError(
            "artifact_too_large",
            f"Artifact exceeds maximum size of {MAX_ARTIFACT_BYTES} bytes",
            413,
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encoded)
    return {
        "scope": "artifacts",
        "path": norm,
        "language": _language_hint(norm),
        "size_bytes": len(encoded),
        "line_count": len(content.splitlines()),
        "status": "written",
    }


def delete_workspace_artifact(
    platform: Platform,
    user_id: str,
    *,
    path: str,
) -> dict[str, Any]:
    """Delete an owned file from the user's artifact sandbox."""
    target, norm = _resolve_artifact_path(platform, user_id, path)
    if not target.is_file():
        raise not_found()
    target.unlink()
    return {"scope": "artifacts", "path": norm, "status": "deleted"}
