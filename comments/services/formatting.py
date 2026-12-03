"""Markdown rendering, HTML sanitization, link shortening, and comment validation.

Mirrors remark42/backend/app/store/formatter.go, comment.go, and service.go.
"""

from __future__ import annotations

import html
import re
import secrets
from html.parser import HTMLParser
from urllib.parse import urlparse

import markdown
import nh3
from latex2mathml.converter import convert as latex_to_mathml

SHORT_URL_LEN = 48
DEFAULT_MAX_COMMENT_SIZE = 2048

# Allowed HTML tags matching bluemonday.UGCPolicy() + Remark42 extensions
ALLOWED_TAGS: set[str] = {
    "a",
    "abbr",
    "acronym",
    "article",
    "aside",
    "b",
    "bdi",
    "bdo",
    "blockquote",
    "br",
    "caption",
    "cite",
    "code",
    "col",
    "colgroup",
    "dd",
    "del",
    "details",
    "dfn",
    "div",
    "dl",
    "dt",
    "em",
    "figcaption",
    "figure",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "i",
    "img",
    "ins",
    "kbd",
    "li",
    "mark",
    "ol",
    "p",
    "pre",
    "q",
    "rp",
    "rt",
    "ruby",
    "s",
    "samp",
    "section",
    "small",
    "span",
    "strike",
    "strong",
    "sub",
    "summary",
    "sup",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "time",
    "tr",
    "tt",
    "u",
    "ul",
    "var",
    "wbr",
}

ALLOWED_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title"},
    "abbr": {"title"},
    "acronym": {"title"},
    "blockquote": {"cite", "class"},
    "code": {"class"},
    "col": {"span"},
    "colgroup": {"span"},
    "details": {"open"},
    "div": {"class"},
    "img": {"src", "alt", "title", "width", "height", "loading", "class"},
    "ol": {"start", "type"},
    "pre": {"class"},
    "q": {"cite"},
    "span": {"class"},
    "td": {"colspan", "rowspan", "align"},
    "th": {"colspan", "rowspan", "scope", "align"},
    "time": {"datetime"},
}

ALLOWED_URL_SCHEMES: set[str] = {"http", "https", "mailto"}

# Strikethrough ~~text~~ (avoiding code spans/blocks)
_STRIKETHROUGH_RE = re.compile(r"(?<!~)~~(?!\s)(.+?)(?<!\s)~~(?!~)")
# Bare autolinks http(s)://... outside of existing markdown links or HTML tags
_AUTOLINK_RE = re.compile(r'(?<!["\'=(<])(?P<url>https?://[^\s<>\[\]()"\']+)')
# Markdown link / image destination extraction: [text](dest) or ![alt](dest) or <dest>
_MD_LINK_DEST_RE = re.compile(r"!?\[[^\]]*\]\(\s*(?:<([^>]+)>|([^\s)]+))[^)]*\)")
_MD_REF_LINK_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(?:<([^>]+)>|(\S+))", re.MULTILINE)
_FENCED_CODE_RE = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`)")
_MATH_FENCE_RE = re.compile(r"^```math\s*\n([\s\S]*?)\n?```$", re.IGNORECASE)
# Block math: $$...$$ or \[...\]
_BLOCK_MATH_RE = re.compile(r"(?<!\\)(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])")
# Inline math: $...$ (non-space edges, single line, not currency like "$5 and $10") or \(...\)
_INLINE_MATH_RE = re.compile(
    r"(?<!\\)(?:\\\((.+?)\\\)|(?<!\$)\$(?!\s)((?:[^$\n\\]|\\.)+?)(?<!\s)\$(?!\$))"
)

# Regex to find <a ... href="HREF"...>TEXT</a> for auto-link shortening
_ANCHOR_RE = re.compile(
    r'(<a\b[^>]*\bhref="([^"]+)"[^>]*>)([^<]*)(</a>)',
    re.IGNORECASE,
)
# Regex to add loading="lazy" to <img> tags if absent
_IMG_TAG_RE = re.compile(r"<img\b([^>]*)>", re.IGNORECASE)


class CommentValidationError(ValueError):
    """Raised when comment input fails Remark42 validation rules."""


def _strip_code_segments(md_text: str) -> str:
    """Replace fenced and inline code segments with empty strings for link inspection."""
    return _FENCED_CODE_RE.sub("", md_text)


def _extract_math_and_preprocess(
    text: str,
) -> tuple[str, list[tuple[str, str, str, str]]]:
    """Extract LaTeX math into safe placeholders and apply Markdown extensions outside code.

    Returns (preprocessed_markdown, math_entries) where each entry is
    (placeholder, latex_source, display_mode, raw_fallback).
    """
    nonce = secrets.token_hex(8)
    math_entries: list[tuple[str, str, str, str]] = []

    def _stash(latex_src: str, display: str, raw: str) -> str:
        placeholder = f"PYREMARKMATH{nonce}X{len(math_entries)}END"
        math_entries.append((placeholder, latex_src.strip(), display, raw))
        return placeholder

    parts = _FENCED_CODE_RE.split(text)
    for i, segment in enumerate(parts):
        if i % 2 == 1:
            # Support ```math ... ``` fenced blocks as display math
            m_fence = _MATH_FENCE_RE.match(segment.strip())
            if m_fence:
                parts[i] = _stash(m_fence.group(1), "block", segment)
            continue

        # 1. Extract block math ($$...$$ and \[...\]) before Markdown sees underscores/backslashes
        segment = _BLOCK_MATH_RE.sub(
            lambda m: _stash(
                m.group(1) if m.group(1) is not None else m.group(2), "block", m.group(0)
            ),
            segment,
        )

        # 2. Extract inline math ($...$ and \(...\)), skipping plain currency like "$5 and $10"
        def _inline_repl(m: re.Match[str]) -> str:
            if m.group(1) is not None:
                return _stash(m.group(1), "inline", m.group(0))
            inner = m.group(2)
            # Avoid treating "$5 and $10" or "$5, $10" as math when digits start and end with space
            if re.match(r"^\d[\d,.\s]*(?:and|or|to|-)\s", inner, re.IGNORECASE):
                return m.group(0)
            return _stash(inner, "inline", m.group(0))

        segment = _INLINE_MATH_RE.sub(_inline_repl, segment)
        segment = _STRIKETHROUGH_RE.sub(r"<del>\1</del>", segment)
        # Convert bare URLs to autolink syntax <url>
        segment = _AUTOLINK_RE.sub(lambda m: f"<{m.group('url')}>", segment)
        parts[i] = segment
    return "".join(parts), math_entries


def _restore_math_placeholders(
    rendered_html: str, math_entries: list[tuple[str, str, str, str]]
) -> str:
    """Replace stashed math placeholders with safe MathML generated by latex2mathml."""
    if not math_entries:
        return rendered_html
    for placeholder, latex_src, display, raw_fallback in math_entries:
        if not latex_src:
            replacement = html.escape(raw_fallback)
        else:
            try:
                replacement = latex_to_mathml(latex_src, display=display)
            except Exception:
                replacement = html.escape(raw_fallback)
        rendered_html = rendered_html.replace(placeholder, replacement)
    return rendered_html


def shorten_auto_links(comment_html: str, maximum: int = SHORT_URL_LEN) -> str:
    """Shorten auto-links whose visible text equals their href and exceeds maximum+3 chars."""
    if maximum < 3:
        return comment_html

    def _replace(match: re.Match[str]) -> str:
        open_tag, href_raw, inner_text, close_tag = match.groups()
        href = html.unescape(href_raw)
        visible = html.unescape(inner_text)
        if href != visible or len(href) < maximum + 3:
            return match.group(0)
        parsed = urlparse(href)
        if not parsed.scheme or not parsed.netloc:
            return match.group(0)
        host = f"{parsed.scheme}://{parsed.netloc}"
        short = href[: maximum - 3]
        if len(short) < len(host):
            short = host
        return f"{open_tag}{html.escape(short + '...')}{close_tag}"

    return _ANCHOR_RE.sub(_replace, comment_html)


def add_lazy_images(comment_html: str) -> str:
    """Ensure every <img> element carries loading='lazy'."""

    def _add_lazy(match: re.Match[str]) -> str:
        attrs = match.group(1)
        if re.search(r"\bloading\s*=", attrs, re.IGNORECASE):
            return match.group(0)
        attrs_clean = attrs.rstrip(" /")
        return f'<img{attrs_clean} loading="lazy">'

    return _IMG_TAG_RE.sub(_add_lazy, comment_html)


def sanitize_html(comment_html: str) -> str:
    """Sanitize rendered HTML using nh3 with Remark42's UGC policy + rel='nofollow ugc'."""
    return nh3.clean(
        comment_html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes=ALLOWED_URL_SCHEMES,
        link_rel="nofollow ugc",
    )


def sanitize_text(inp: str) -> str:
    """Strip all HTML tags and return trimmed plain text."""
    stripped = nh3.clean(inp or "", tags=set())
    # Preserve ordinary &, ", ' just like Remark42's escapeHTMLWithSome
    return html.unescape(stripped).strip()


def sanitize_url(inp: str) -> str:
    """Sanitize a URL, allowing only http://, https://, and mailto: schemes."""
    if not inp:
        return ""
    candidate = inp.strip()
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate):
        return ""
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in ("http", "https", "mailto"):
        return ""
    if parsed.scheme.lower() in ("http", "https") and not parsed.netloc:
        return ""
    # Pass through nh3 inside an <a href> to catch malformed encodings
    cleaned = nh3.clean(
        f'<a href="{html.escape(candidate, quote=True)}">x</a>',
        tags={"a"},
        attributes={"a": {"href"}},
        url_schemes=ALLOWED_URL_SCHEMES,
    )
    m = re.search(r'href="([^"]*)"', cleaned)
    if not m:
        return ""
    result = html.unescape(m.group(1)).strip()
    if result.startswith("//"):
        return ""
    return result


def format_comment_text(raw_markdown: str, disable_fancy: bool = False) -> str:
    """Render Markdown to sanitized HTML with highlighting, MathML, short links & lazy images."""
    preprocessed, math_entries = _extract_math_and_preprocess(raw_markdown)

    extensions: list[str] = [
        "fenced_code",
        "codehilite",
        "tables",
        "nl2br",
        "sane_lists",
    ]
    extension_configs: dict[str, dict] = {
        "codehilite": {
            "css_class": "chroma",
            "guess_lang": False,
            "noclasses": False,
        }
    }
    if not disable_fancy:
        extensions.append("smarty")

    try:
        rendered = markdown.markdown(
            preprocessed,
            extensions=extensions,
            extension_configs=extension_configs,
        )
    except Exception:
        escaped = html.escape(raw_markdown).replace("\n", "<br/>\n")
        rendered = f"<p>{escaped}</p>\n"
        math_entries = []

    rendered = rendered.replace("&amp;mdash;", "—")
    rendered = shorten_auto_links(rendered, SHORT_URL_LEN)
    rendered = sanitize_html(rendered)
    rendered = add_lazy_images(rendered)
    rendered = _restore_math_placeholders(rendered, math_entries)
    return rendered


class _HrefCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("a", "img"):
            for k, v in attrs:
                if k in ("href", "src") and v:
                    self.hrefs.append(v)


def validate_comment_text(
    orig: str,
    min_size: int = 0,
    max_size: int = DEFAULT_MAX_COMMENT_SIZE,
) -> None:
    """Validate raw comment Markdown according to Remark42 DataStore.ValidateComment rules.

    - Non-empty
    - Respects min_comment_size and max_comment_size (rune/character count)
    - Rejects relative links (every link destination must start with http://, https://, or mailto:)
    """
    if max_size <= 0:
        max_size = DEFAULT_MAX_COMMENT_SIZE

    if not orig or not orig.strip():
        raise CommentValidationError("empty comment text")

    length = len(orig)
    if length > max_size:
        raise CommentValidationError(
            f"comment text exceeded max allowed size {max_size} ({length})"
        )
    if min_size > 0 and length < min_size:
        raise CommentValidationError(
            f"comment text is smaller than min allowed size {min_size} ({length})"
        )

    # Check all Markdown link/image destinations outside code spans/blocks
    non_code = _strip_code_segments(orig)
    destinations: list[str] = []
    for m in _MD_LINK_DEST_RE.finditer(non_code):
        dest = (m.group(1) or m.group(2) or "").strip()
        if dest:
            destinations.append(dest)
    for m in _MD_REF_LINK_RE.finditer(non_code):
        dest = (m.group(1) or m.group(2) or "").strip()
        if dest:
            destinations.append(dest)

    for dest in destinations:
        lower = dest.lower()
        if not (
            lower.startswith("http://")
            or lower.startswith("https://")
            or lower.startswith("mailto:")
        ):
            raise CommentValidationError("links should start with mailto:, http:// or https://")
