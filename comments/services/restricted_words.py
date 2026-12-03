"""Restricted words matcher with wildcard (*) trie.

Exact port of remark42/backend/app/store/service/restricted_words.go.
"""

from __future__ import annotations

import html
import re
import unicodedata
from urllib.parse import unquote

import nh3

_PERCENT_ESCAPES_RE = re.compile(r"(?:%[0-9A-Fa-f]{2})+")


def _percent_decoded(text: str) -> str:
    return _PERCENT_ESCAPES_RE.sub(lambda m: unquote(m.group(0)), text)


def _is_invisible_format_char(ch: str) -> bool:
    """Return True for invisible joiners/soft-hyphens/variation selectors (not visible signs)."""
    cp = ord(ch)
    if cp in (0x00AD, 0x034F, 0xFEFF):
        return True
    if 0x200B <= cp <= 0x200F or 0x202A <= cp <= 0x202E or 0x2060 <= cp <= 0x206F:
        return True
    if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
        return True
    return False


def _visible_text(comment_html: str) -> str:
    """Strip HTML tags, unescape entities, and drop invisible format/variation characters."""
    stripped = html.unescape(nh3.clean(comment_html, tags=set()))
    return "".join(ch for ch in stripped if not _is_invisible_format_char(ch))


def _tokenize(text: str) -> list[str]:
    """Extract contiguous alphanumeric (letter/number) lowercase tokens."""
    tokens: list[str] = []
    buf: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N"):
            buf.append(ch.lower())
        elif buf:
            tokens.append("".join(buf))
            buf.clear()
    if buf:
        tokens.append("".join(buf))
    return tokens


class _WildcardTrie:
    def __init__(self) -> None:
        self.terminal: bool = False
        self.children: dict[str, _WildcardTrie] = {}

    def add_pattern(self, pattern: str) -> None:
        cleaned = pattern.strip().lower()
        if not (1 <= len(cleaned) <= 64):
            return
        node = self
        for ch in cleaned:
            if ch not in node.children:
                node.children[ch] = _WildcardTrie()
            node = node.children[ch]
        node.terminal = True

    def check(self, token: str) -> bool:
        if token == "":
            if self.terminal:
                return True
            star = self.children.get("*")
            return bool(star and star.terminal)

        ch = token[0]
        rest = token[1:]

        child = self.children.get(ch)
        if child is not None and child.check(rest):
            return True

        star = self.children.get("*")
        if star is not None:
            if star.terminal:
                return True
            if star._check_all_suffixes(token):
                return True

        return False

    def _check_all_suffixes(self, token: str) -> bool:
        for i in range(len(token)):
            if self.check(token[i:]):
                return True
        return False


def matches_restricted_words(patterns: list[str] | None, comment_html: str) -> bool:
    """Return True if comment_html matches any restricted word pattern (supports * wildcards)."""
    if not patterns:
        return False

    trie = _WildcardTrie()
    has_valid = False
    for p in patterns:
        if isinstance(p, str) and 1 <= len(p.strip()) <= 64:
            trie.add_pattern(p)
            has_valid = True
    if not has_valid:
        return False

    tokens = (
        _tokenize(comment_html)
        + _tokenize(_visible_text(comment_html))
        + _tokenize(_percent_decoded(comment_html))
    )
    return any(trie.check(tok) for tok in tokens)
