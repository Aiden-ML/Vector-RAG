"""Publish immutable source bytes without exposing filesystem paths to clients."""

import os
import re
from base64 import b32encode
from hashlib import sha256
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import Protocol

from .core.auth import is_owner_id
from .core.errors import VectorError


class ObjectStore(Protocol):
    """Store immutable bytes scoped by owner and SHA256."""

    def put(self, user_id: str, content: bytes) -> str:
        """Return the digest after making all bytes available to readers."""
        ...

    def read(self, user_id: str, digest: str) -> bytes:
        """Read a user-owned object by digest or raise an I/O error."""
        ...


class LocalObjectStore:
    """Use atomic hard-link creation on the originals filesystem."""

    def __init__(self, root: Path):
        self._root = root.resolve()

    def _path(self, user_id: str, digest: str) -> Path:
        if not is_owner_id(user_id) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid object identity")
        # Reserve a prefix outside the owner alphabet for mixed-case NTFS identities.
        physical_owner = user_id
        if os.name == "nt" and user_id != user_id.lower():
            physical_owner = "~" + b32encode(user_id.encode()).decode().rstrip("=").lower()
        return self._root / physical_owner / digest

    def put(self, user_id: str, content: bytes) -> str:
        """Persist source bytes once, even with concurrent writers."""
        digest = sha256(content).hexdigest()
        target = self._path(user_id, digest)
        if target.is_file():
            return digest
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
            scratch = Path(temporary.name)
            try:
                temporary.write(content)
                temporary.flush()
                os.fsync(temporary.fileno())
                temporary.close()
                try:
                    os.link(scratch, target)
                except FileExistsError:
                    pass
            finally:
                temporary.close()
                scratch.unlink(missing_ok=True)
        return digest

    def read(self, user_id: str, digest: str) -> bytes:
        """Verify the stored object's content hash before parsing."""
        content = self._path(user_id, digest).read_bytes()
        if sha256(content).hexdigest() != digest:
            raise VectorError(
                "original_corrupt", "The stored original failed integrity verification", 422
            )
        return content


def logical_path(path: str) -> str:
    """Return a stable relative path or reject invalid client path components."""
    path = path.replace("\\", "/")
    if len(path) > 500 or any(ord(char) < 32 for char in path) or ":" in path:
        raise VectorError("invalid_path", "A valid relative file path is required", 422)
    if any(part in {"", ".", ".."} for part in path.split("/")):
        raise VectorError("invalid_path", "A valid relative file path is required", 422)
    return str(PurePosixPath(path))
