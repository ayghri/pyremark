"""Safe HTML <title> extractor using stdlib html.parser + Django cache.

Mirrors remark42/backend/app/store/service/title.go.
"""

from __future__ import annotations

import fnmatch
import ipaddress
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests
from django.core.cache import cache

from comments.services.images import is_public_host

TITLE_CACHE_TTL = 15 * 60  # 15 minutes
TITLE_CACHE_PREFIX = "pyremark42:page_title:"
MAX_PAGE_BYTES = 1024 * 1024  # 1 MB
MAX_TITLE_LEN = 512
MAX_REDIRECTS = 10


class _TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_title = False
        self._found = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() == "title" and not self._found:
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title" and self._in_title:
            self._in_title = False
            self._found = True

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._parts.append(data)

    @property
    def title(self) -> str:
        raw = "".join(self._parts).replace("\n", "").strip()
        return raw[:MAX_TITLE_LEN].strip()


def extract_html_title(html_text: str) -> str:
    """Parse and return the first non-empty <title> element from HTML text."""
    parser = _TitleParser()
    parser.feed(html_text)
    parser.close()
    return parser.title


def _ascii_lower(val: str) -> str:
    """Lowercase ASCII letters only (avoids Unicode case-folding Kelvin/dotted-I bypasses)."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in val)


def is_url_domain_allowed(page_url: str, allowed_domains: list[str]) -> bool:
    """Check whether page_url's host matches any allowed domain (exact, subdomain, or glob)."""
    parsed = urlparse(page_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    # urlparse.hostname already lowercases via Python .lower(), which folds Kelvin sign;
    # extract the raw host from netloc to preserve non-ASCII characters accurately.
    netloc = parsed.netloc
    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[1]
    if netloc.startswith("["):
        end_bracket = netloc.find("]")
        raw_host = netloc[1:end_bracket] if end_bracket != -1 else netloc
    else:
        raw_host = netloc.split(":", 1)[0]
    host = _ascii_lower(raw_host)

    # IP addresses (including IPv6 with zone IDs) only match exact entries (no subdomain suffix)
    if "%" in host:
        return False
    try:
        ipaddress.ip_address(host)
        return any(host == _ascii_lower(d.strip()) for d in allowed_domains)
    except ValueError:
        pass

    for domain in allowed_domains:
        d = _ascii_lower(domain.strip())
        if not d:
            continue
        if host == d or fnmatch.fnmatch(host, d):
            return True
        if not d.startswith("*") and host.endswith("." + d):
            return True
    return False


def fetch_page_title(
    page_url: str,
    allowed_domains: list[str],
    *,
    timeout: float = 5.0,
    allow_private: bool = False,
) -> str:
    """Fetch and cache the <title> of page_url if its domain (and any redirects) are allowed."""
    if not is_url_domain_allowed(page_url, allowed_domains):
        raise ValueError(f"domain of {page_url!r} is not allowed")

    cache_key = f"{TITLE_CACHE_PREFIX}{page_url}"
    cached = cache.get(cache_key)
    if cached is not None:
        if cached == "":
            raise ValueError(f"no title cached for {page_url}")
        return cached

    current_url = page_url
    try:
        for _ in range(MAX_REDIRECTS + 1):
            parsed_cur = urlparse(current_url)
            if not allow_private and not is_public_host(parsed_cur.hostname or ""):
                raise ValueError(
                    f"access to private address is not allowed for {parsed_cur.hostname!r}"
                )
            resp = requests.get(
                current_url,
                timeout=timeout,
                stream=True,
                allow_redirects=False,
            )
            try:
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                    next_url = urljoin(current_url, resp.headers["Location"])
                    if not is_url_domain_allowed(next_url, allowed_domains):
                        raise ValueError(f"redirect domain of {next_url!r} is not allowed")
                    current_url = next_url
                    continue
                if resp.status_code != 200:
                    raise ValueError(f"can't load page {current_url}, status {resp.status_code}")

                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_content(chunk_size=16384):
                    remaining = MAX_PAGE_BYTES - total
                    if remaining <= 0:
                        break
                    chunks.append(chunk[:remaining])
                    total += len(chunks[-1])
                raw_bytes = b"".join(chunks)
                encoding = resp.encoding or "utf-8"
                title = extract_html_title(raw_bytes.decode(encoding, errors="replace"))
                if not title:
                    raise ValueError(f"no <title> found in {current_url}")
                cache.set(cache_key, title, timeout=TITLE_CACHE_TTL)
                return title
            finally:
                resp.close()
        raise ValueError(f"too many redirects for {page_url}")
    except Exception:
        cache.set(cache_key, "", timeout=TITLE_CACHE_TTL)
        raise
