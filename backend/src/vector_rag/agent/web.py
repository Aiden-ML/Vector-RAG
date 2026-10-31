"""SSRF-guarded external webpage/link reader for Vector Agent."""

import re
import socket
from html.parser import HTMLParser
from ipaddress import ip_address, ip_network
from typing import Any
from urllib.parse import urljoin, urlsplit

from ..core.config import Settings
from ..core.errors import VectorError
from ..platform import Platform

MAX_WEB_BYTES = 512 * 1024
MAX_REDIRECTS = 3
DEFAULT_MAX_CHARS = 6000


class _ReadableHTMLParser(HTMLParser):
    """Lightweight HTML-to-text extractor skipping script/style tags."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.chunks: list[str] = []
        self.links: list[dict[str, str]] = []
        self._active_href: str | None = None
        self._active_link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if lower == "title":
            self._in_title = True
        elif lower in {"h1", "h2", "h3", "h4"}:
            self.chunks.append(f"\n{'#' * int(lower[1])} ")
        elif lower in {"p", "div", "li", "br", "tr", "pre", "blockquote"}:
            self.chunks.append("\n")
        elif lower == "a":
            attr_map = dict(attrs)
            href = (attr_map.get("href") or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:")):
                self._active_href = href
                self._active_link_text = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript", "svg"} and self._skip_depth:
            self._skip_depth -= 1
            return
        if lower == "title":
            self._in_title = False
        elif lower == "a" and self._active_href:
            label = " ".join("".join(self._active_link_text).split())[:120]
            if len(self.links) < 20:
                self.links.append({"text": label or self._active_href, "href": self._active_href})
            self._active_href = None
            self._active_link_text = []
        elif lower in {"h1", "h2", "h3", "h4", "p", "li", "pre"}:
            self.chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self.title_parts.append(data)
        if self._active_href is not None:
            self._active_link_text.append(data)
        self.chunks.append(data)

    def extract(self, base_url: str) -> tuple[str, str, list[dict[str, str]]]:
        title = " ".join("".join(self.title_parts).split()).strip()
        raw = "".join(self.chunks)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(line for line in lines if line)).strip()
        resolved_links = [
            {"text": item["text"], "url": urljoin(base_url, item["href"])} for item in self.links
        ]
        return title, text, resolved_links


def validate_web_url(url: str, settings: Settings) -> tuple[str, str]:
    """Validate URL syntax and enforce SSRF IP/CIDR filtering."""
    parsed = urlsplit(url.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise VectorError(
            "invalid_url", "Only clean http(s) URLs without credentials are allowed", 422
        )

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    allowed = [
        ip_network(item.strip()) for item in settings.web_allowed_cidrs.split(",") if item.strip()
    ]
    try:
        addresses = {
            ip_address(res[4][0])
            for res in socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        }
    except (OSError, UnicodeError, ValueError):
        raise VectorError("web_unreachable", "Target hostname could not be resolved", 502) from None

    usable = sorted(
        str(addr)
        for addr in addresses
        if not addr.is_multicast
        and not addr.is_unspecified
        and (addr.is_global or any(addr in net for net in allowed))
    )
    if not usable:
        raise VectorError(
            "web_host_denied",
            "Target IP address is private or outside allowed web networks",
            422,
        )
    return parsed.geturl(), usable[0]


async def fetch_webpage(
    platform: Platform,
    url: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> dict[str, Any]:
    """Safely fetch and extract readable Markdown/text from an external URL."""
    if not platform.settings.web_fetch_enabled:
        raise VectorError("web_disabled", "External webpage fetching is disabled", 403)

    current_url = url.strip()
    response = None
    for _ in range(MAX_REDIRECTS + 1):
        safe_url, _ = validate_web_url(current_url, platform.settings)
        response = await platform.http.get(
            safe_url,
            follow_redirects=False,
            timeout=15.0,
            headers={"User-Agent": "VectorAgent/1.0 (+https://vector.local)"},
        )
        if response.status_code in {301, 302, 303, 307, 308} and response.headers.get("location"):
            current_url = urljoin(safe_url, response.headers["location"])
            continue
        break

    if response is None:
        raise VectorError("web_fetch_failed", "Failed to fetch external URL", 502)
    if response.status_code >= 400:
        raise VectorError(
            "web_http_error", f"Remote site returned HTTP {response.status_code}", 502
        )

    raw_bytes = response.content[:MAX_WEB_BYTES]
    ctype = (response.headers.get("content-type") or "").lower()
    decoded = raw_bytes.decode("utf-8", errors="replace")

    title = ""
    links: list[dict[str, str]] = []
    if "html" in ctype or "<html" in decoded[:512].lower():
        parser = _ReadableHTMLParser()
        parser.feed(decoded)
        title, text, links = parser.extract(str(response.url))
    else:
        text = decoded.strip()

    safe_limit = max(500, min(int(max_chars), 16_000))
    truncated = len(text) > safe_limit or len(response.content) > MAX_WEB_BYTES
    if len(text) > safe_limit:
        text = text[:safe_limit] + "\n...[truncated]"

    return {
        "url": str(response.url),
        "status_code": response.status_code,
        "title": title,
        "content": text,
        "links": links[:12],
        "truncated": truncated,
    }
