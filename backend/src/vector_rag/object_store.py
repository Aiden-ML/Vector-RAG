"""保存不可变的原件，避免向客户端暴露文件系统路径。"""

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
    """按所有者和 SHA256 保存不可变文件内容。"""

    def put(self, user_id: str, content: bytes) -> str:
        """待全部内容可读取后返回摘要。"""
        ...

    def read(self, user_id: str, digest: str) -> bytes:
        """按摘要读取当前账户的原件，读取失败时抛出 I/O 错误。"""
        ...


class LocalObjectStore:
    """在原件所在的文件系统内用硬链接原子发布文件。"""

    def __init__(self, root: Path):
        self._root = root.resolve()

    def _path(self, user_id: str, digest: str) -> Path:
        if not is_owner_id(user_id) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid object identity")
        # 预留账户标识字符集之外的前缀，区分 NTFS 上的大小写混合账户。
        physical_owner = user_id
        if os.name == "nt" and user_id != user_id.lower():
            physical_owner = "~" + b32encode(user_id.encode()).decode().rstrip("=").lower()
        return self._root / physical_owner / digest

    def put(self, user_id: str, content: bytes) -> str:
        """保存原件内容。并发写入同一内容时只保留一份。"""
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
        """解析前重新检查原件的内容摘要。"""
        content = self._path(user_id, digest).read_bytes()
        if sha256(content).hexdigest() != digest:
            raise VectorError(
                "original_corrupt", "The stored original failed integrity verification", 422
            )
        return content


def logical_path(path: str) -> str:
    """返回稳定的相对路径，拒绝无效的客户端路径片段。"""
    path = path.replace("\\", "/")
    if len(path) > 500 or any(ord(char) < 32 for char in path) or ":" in path:
        raise VectorError("invalid_path", "A valid relative file path is required", 422)
    if any(part in {"", ".", ".."} for part in path.split("/")):
        raise VectorError("invalid_path", "A valid relative file path is required", 422)
    return str(PurePosixPath(path))
