"""Submit a local directory through the same authenticated file-ingestion API."""

import argparse
import os
import sys
from pathlib import Path

import httpx

from .parsing import supported


def main() -> None:
    """Upload allowed files with relative paths and report a per-run summary."""
    parser = argparse.ArgumentParser(description="Import a local directory into a Vector source")
    parser.add_argument("directory", type=Path)
    parser.add_argument("source_id")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--debug-user")
    args = parser.parse_args()
    token = os.getenv("VRAG_IMPORT_TOKEN")
    headers = (
        {"Authorization": f"Bearer {token}"} if token else {"X-User-ID": args.debug_user or ""}
    )
    root = args.directory.resolve(strict=True)
    if not root.is_dir():
        parser.error("directory is required")
    uploaded = failed = 0
    with httpx.Client(base_url=args.url, headers=headers, timeout=30, trust_env=False) as client:
        source = client.get(f"/v1/data/sources/{args.source_id}")
        if not source.is_success:
            parser.exit(1, f"Cannot read source: HTTP {source.status_code}\n")
        kind = source.json()["kind"]
        if kind not in {"file", "code"}:
            parser.error("directory import requires a file or code source")
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            if (
                any(
                    part.startswith(".") or part in {"node_modules", "__pycache__"}
                    for part in relative.parts
                )
                or not path.is_file()
                or path.is_symlink()
                or not path.resolve().is_relative_to(root)
                or not supported(relative.as_posix(), kind)
            ):
                continue
            with path.open("rb") as source:
                response = client.post(
                    f"/v1/data/sources/{args.source_id}/documents",
                    files={"file": (path.name, source)},
                    data={"path": relative.as_posix()},
                )
            if response.is_success:
                uploaded += 1
            else:
                failed += 1
                print(f"{relative}: HTTP {response.status_code}", file=sys.stderr)
    print(f"Submitted: {uploaded}. Failed: {failed}.")
    if failed:
        sys.exit(1)
