"""提取评测看板静态文件，校验版本和发布包内容。"""

import hashlib
import io
import sys
import zipfile
from pathlib import Path
from urllib.request import urlopen

WHEEL_BASE = "https://files.pythonhosted.org/packages/bb/f4/"
WHEEL_PATH = "c33f7cb326d1675feb2042109d005454ae367b13d2e9d685f52f62d1bbbf/"
WHEEL_NAME = "arize_phoenix-23.0.0-py3-none-any.whl"
SHA256 = "4a378cec76368bad98ca2a6f0d976ab5395e3addf89d501a06307d05123e8447"
STATIC_PREFIX = Path("phoenix/server/static")


def fetch_dashboard(destination: Path) -> None:
    """下载固定的发布包并提取看板。校验失败时中止构建。"""
    with urlopen(WHEEL_BASE + WHEEL_PATH + WHEEL_NAME, timeout=60) as response:
        wheel = response.read()
    if hashlib.sha256(wheel).hexdigest() != SHA256:
        raise ValueError("评测看板发布包的 SHA-256 不匹配")

    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        files = [
            member
            for member in archive.infolist()
            if not member.is_dir() and Path(member.filename).is_relative_to(STATIC_PREFIX)
        ]
        if not files:
            raise ValueError("评测看板发布包缺少静态文件")
        for member in files:
            relative_path = Path(member.filename).relative_to(STATIC_PREFIX)
            if ".." in relative_path.parts:
                raise ValueError("评测看板发布包包含越界路径")
            target = destination / relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(member))


if __name__ == "__main__":
    fetch_dashboard(Path(sys.argv[1]))
