"""Import, export, backup, and URL remapping compatible with Remark42 migrator.

Supports:
- Native Remark42 NDJSON backup format (export & import, plain or gzip)
- Disqus XML import
- WordPress WXR XML import
- Commento JSON import
- URL remapping rules (exact + longest-prefix '*' wildcards)
"""

from __future__ import annotations

import datetime
import gzip
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Any
from urllib.parse import urljoin

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from authentication.tokens import encode_id
from comments.models import CommentVote, PyRemark42Comment, SiteUserStatus
from comments.services.formatting import (
    format_comment_text,
    sanitize_html,
    sanitize_text,
    sanitize_url,
)
from comments.services.voting import calculate_controversy
from pages.models import Page
from sites_app.models import CommentSite

NATIVE_VERSION = 1


class MigratorError(ValueError):
    """Base error for migration/import/export failures."""


class SiteMismatchError(MigratorError):
    """Raised when a native backup belongs to a different site."""


def _maybe_gunzip(raw: bytes) -> bytes:
    if raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    return raw


def _parse_iso(ts_str: str | None) -> datetime.datetime:
    if not ts_str:
        return timezone.now()
    dt = parse_datetime(ts_str)
    if dt is None:
        try:
            dt = datetime.datetime.strptime(ts_str.strip(), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return timezone.now()
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, datetime.timezone.utc)
    return dt


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _child_text(elem: ET.Element, local_name: str) -> str:
    for child in elem:
        if _local_tag(child.tag) == local_name:
            return (child.text or "").strip()
    return ""


def _child_elem(elem: ET.Element, local_name: str) -> ET.Element | None:
    for child in elem:
        if _local_tag(child.tag) == local_name:
            return child
    return None


def _attr_by_local(elem: ET.Element, local_name: str) -> str:
    for k, v in elem.attrib.items():
        if _local_tag(k) == local_name:
            return v
    return ""


# =============================================================================
# URL Mapper
# =============================================================================


class URLMapper:
    """Exact port of remark42/backend/app/migrator/mapper.go."""

    def __init__(self, rules_text: str) -> None:
        self.rules: dict[str, str] = {}
        cleaned = (rules_text or "").strip()
        if not cleaned:
            raise MigratorError("empty remap rules")
        for line in cleaned.splitlines():
            row = line.strip()
            if not row:
                continue
            parts = row.split(" ")
            if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
                raise MigratorError(f"bad row {row}")
            self.rules[parts[0].strip()] = parts[1].strip()
        if not self.rules:
            raise MigratorError("empty remap rules")

    def map_url(self, url: str) -> str:
        if url in self.rules:
            return self.rules[url]
        best_prefix = ""
        mapped = url
        matched = False
        for old_rule, new_rule in self.rules.items():
            if not old_rule.endswith("*"):
                continue
            prefix = old_rule[:-1]
            if matched and len(prefix) <= len(best_prefix):
                continue
            if url.startswith(prefix):
                matched = True
                best_prefix = prefix
                new_prefix = new_rule[:-1] if new_rule.endswith("*") else new_rule
                mapped = new_prefix + url[len(prefix) :]
        return mapped


def remap_site_urls(site: CommentSite, rules_text: str) -> int:
    """Apply URL remap rules to all pages (and their comments) on `site`."""
    mapper = URLMapper(rules_text)
    remapped_count = 0

    with transaction.atomic():
        pages = list(Page.objects.filter(site=site).order_by("id"))
        for page in pages:
            new_url = mapper.map_url(page.url)
            if new_url == page.url:
                continue
            new_hash = hashlib.sha256(new_url.encode()).hexdigest()
            existing = Page.objects.filter(site=site, url_hash=new_hash).exclude(pk=page.pk).first()
            if existing is not None:
                # Merge comments into the destination page
                PyRemark42Comment.objects.filter(page=page).update(
                    page=existing, object_pk=str(existing.pk)
                )
                if page.read_only and not existing.read_only:
                    existing.read_only = True
                    existing.save(update_fields=["read_only"])
                page.delete()
                existing.update_comment_count()
            else:
                page.url = new_url
                page.url_hash = new_hash
                page.save(update_fields=["url", "url_hash"])
            remapped_count += 1

    return remapped_count


# =============================================================================
# Native Remark42 Export & Import
# =============================================================================


def export_native_lines(site: CommentSite) -> Iterator[bytes]:
    """Yield Remark42 native NDJSON backup lines (header meta line + comment lines)."""
    users_meta = []
    for st in SiteUserStatus.objects.filter(site=site).order_by("user_id"):
        entry: dict[str, Any] = {
            "id": st.user_id,
            "blocked": {
                "status": st.is_blocked,
                "until": (
                    st.blocked_until.isoformat().replace("+00:00", "Z")
                    if st.blocked_until
                    else "0001-01-01T00:00:00Z"
                ),
            },
            "verified": st.is_verified,
            "details": {"email": st.email_subscription} if st.email_subscription else {},
        }
        users_meta.append(entry)

    posts_meta = [
        {"url": p.url, "read_only": p.read_only}
        for p in Page.objects.filter(site=site).order_by("id")
        if p.read_only
    ]

    header = {
        "version": NATIVE_VERSION,
        "site": site.effective_site_id,
        "users": users_meta,
        "posts": posts_meta,
    }
    yield (json.dumps(header, ensure_ascii=False) + "\n").encode("utf-8")

    comments = (
        PyRemark42Comment.objects.select_related("page", "user")
        .prefetch_related("comment_votes")
        .filter(page__site=site)
        .order_by("submit_date", "id")
    )
    for c in comments:
        votes_map = {v.voter_id: (v.vote == 1) for v in c.comment_votes.all()}
        record: dict[str, Any] = {
            "id": c.external_id or str(c.id),
            "pid": c.remark_parent_id,
            "text": "" if c.is_deleted else c.comment,
            "user": {
                "name": c.commenter_display_name,
                "id": c.effective_author_id,
                "picture": c.author_picture,
                "admin": bool(c.user and (c.user.is_staff or c.user.is_superuser)),
            },
            "locator": {
                "site": site.effective_site_id,
                "url": c.page.url if c.page else "",
            },
            "score": 0 if c.is_deleted else c.score,
            "votes": {} if c.is_deleted else votes_map,
            "time": c.submit_date.isoformat().replace("+00:00", "Z"),
        }
        if not c.is_deleted:
            if c.orig:
                record["orig"] = c.orig
            if c.controversy:
                record["controversy"] = c.controversy
            if c.is_pinned:
                record["pin"] = True
            if c.last_edited_at:
                record["edit"] = {
                    "time": c.last_edited_at.isoformat().replace("+00:00", "Z"),
                    "summary": c.edit_summary,
                }
            title = c.post_title or (c.page.title if c.page else "")
            if title:
                record["title"] = title
        else:
            record["delete"] = True
        if c.imported:
            record["imported"] = True
        yield (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")


def export_native_bytes(site: CommentSite, *, compress: bool = False) -> bytes:
    raw = b"".join(export_native_lines(site))
    return gzip.compress(raw) if compress else raw


def _replace_site_comments(
    site: CommentSite,
    records: list[dict[str, Any]],
    *,
    users_meta: list[dict[str, Any]] | None = None,
    posts_meta: list[dict[str, Any]] | None = None,
) -> int:
    """Atomically replace a site's comments/pages with imported comment records."""
    page_ct = ContentType.objects.get_for_model(Page)
    with transaction.atomic():
        PyRemark42Comment.objects.filter(page__site=site).delete()
        Page.objects.filter(site=site).delete()

        page_cache: dict[str, Page] = {}
        ext_to_comment: dict[str, PyRemark42Comment] = {}
        pending_parents: list[tuple[PyRemark42Comment, str]] = []

        for rec in records:
            url = sanitize_url(rec.get("url", "")) or rec.get("url", "").strip()
            if not url:
                continue
            page = page_cache.get(url)
            if page is None:
                page = Page.get_or_create_for_url(site, url, title=rec.get("title", "")[:500])
                page_cache[url] = page

            is_deleted = bool(rec.get("delete", False))
            raw_text = "" if is_deleted else rec.get("text", "")
            raw_orig = "" if is_deleted else rec.get("orig", "")
            user_name = sanitize_text(rec.get("user_name", "")) or "Anonymous"
            author_id = rec.get("user_id", "") or f"imported_{encode_id(user_name)}"

            comment = PyRemark42Comment(
                page=page,
                external_id=str(rec.get("id", ""))[:128],
                imported=True,
                comment=raw_text,
                orig=raw_orig,
                post_title="" if is_deleted else sanitize_text(rec.get("title", ""))[:500],
                parent_id=0,
                level=0,
                author_id=author_id[:128],
                author_picture=sanitize_url(rec.get("picture", ""))[:500],
                user_name=user_name[:50],
                anonymous_name=user_name[:100],
                is_public=True,
                is_deleted=is_deleted,
                is_pinned=bool(rec.get("pin", False)) and not is_deleted,
                score=0 if is_deleted else int(rec.get("score", 0)),
                controversy=0.0 if is_deleted else float(rec.get("controversy", 0.0)),
                last_edited_at=rec.get("edit_time"),
                edit_summary=sanitize_text(rec.get("edit_summary", ""))[:500],
                edit_count=1 if rec.get("edit_time") else 0,
                submit_date=rec.get("time") or timezone.now(),
                content_type=page_ct,
                object_pk=str(page.pk),
                site_id=1,
            )
            comment.save()

            # Restore votes if provided
            votes = rec.get("votes") or {}
            if not is_deleted and isinstance(votes, dict) and votes:
                ups = 0
                downs = 0
                vote_objs = []
                for vid, val in votes.items():
                    v_int = 1 if val else -1
                    if v_int == 1:
                        ups += 1
                    else:
                        downs += 1
                    vote_objs.append(
                        CommentVote(comment=comment, voter_id=str(vid)[:128], vote=v_int)
                    )
                CommentVote.objects.bulk_create(vote_objs, ignore_conflicts=True)
                comment.like_count = ups
                comment.dislike_count = downs
                comment.score = ups - downs
                comment.controversy = calculate_controversy(ups, downs)
                comment.save(update_fields=["like_count", "dislike_count", "score", "controversy"])

            if comment.external_id:
                ext_to_comment[comment.external_id] = comment
            pid = str(rec.get("pid", "") or "")
            if pid and pid != "0":
                pending_parents.append((comment, pid))

        # Re-link parent_id and nesting levels using external_id mapping
        for comment, pid in pending_parents:
            parent = ext_to_comment.get(pid)
            if parent is not None and parent.page_id == comment.page_id:
                comment.parent_id = parent.id
                comment.save(update_fields=["parent_id"])

        # Compute accurate levels after parent linking
        id_map = {c.id: c for c in ext_to_comment.values()}
        for comment in id_map.values():
            depth = 0
            curr = comment
            seen = {curr.id}
            while curr.parent_id and curr.parent_id != curr.id and curr.parent_id in id_map:
                nxt = id_map[curr.parent_id]
                if nxt.id in seen:
                    break
                seen.add(nxt.id)
                depth += 1
                curr = nxt
            if depth != comment.level:
                comment.level = depth
                comment.save(update_fields=["level"])

        # Restore post read-only metadata
        for pm in posts_meta or []:
            p_url = pm.get("url", "")
            if p_url:
                page = page_cache.get(p_url) or Page.get_or_create_for_url(site, p_url)
                page.read_only = bool(pm.get("read_only", False))
                page.comments_enabled = not page.read_only
                page.save(update_fields=["read_only", "comments_enabled"])

        # Restore user metadata
        for um in users_meta or []:
            uid = um.get("id", "")
            if not uid:
                continue
            blk = um.get("blocked") or {}
            until_raw = blk.get("until", "")
            blocked_until = None
            if until_raw and not until_raw.startswith("0001-01-01"):
                blocked_until = _parse_iso(until_raw)
            details = um.get("details") or {}
            SiteUserStatus.objects.update_or_create(
                site=site,
                user_id=uid,
                defaults={
                    "is_verified": bool(um.get("verified", False)),
                    "is_blocked": bool(blk.get("status", False)),
                    "blocked_until": blocked_until,
                    "email_subscription": details.get("email", ""),
                },
            )

        for page in page_cache.values():
            page.update_comment_count()

    return len(records)


def import_native(site: CommentSite, raw_bytes: bytes) -> int:
    """Import a Remark42 native NDJSON backup (plain or gzipped)."""
    text = _maybe_gunzip(raw_bytes).decode("utf-8")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise MigratorError("empty native backup")

    try:
        header = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        raise MigratorError(f"invalid backup header: {exc}") from exc

    version = header.get("version", 0)
    if version not in (0, NATIVE_VERSION):
        raise MigratorError(f"unexpected import file version {version}")

    allowed_sites = {site.effective_site_id, site.api_key}
    backup_site = header.get("site", "")
    if backup_site and backup_site not in allowed_sites:
        raise SiteMismatchError(
            f"site mismatch: backup is of site {backup_site!r}, not {site.effective_site_id!r}"
        )

    records: list[dict[str, Any]] = []
    for idx, line in enumerate(lines[1:], start=2):
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise MigratorError(f"invalid JSON on line {idx}: {exc}") from exc
        loc = obj.get("locator") or {}
        if idx == 2 and not backup_site:
            first_site = loc.get("site", "")
            if not first_site:
                raise SiteMismatchError("neither header nor first comment names a site")
            if first_site not in allowed_sites:
                raise SiteMismatchError(
                    f"site mismatch: backup is of site {first_site!r}, "
                    f"not {site.effective_site_id!r}"
                )

        user_obj = obj.get("user") or {}
        edit_obj = obj.get("edit") or {}
        records.append(
            {
                "id": obj.get("id", ""),
                "pid": obj.get("pid", ""),
                "url": loc.get("url", ""),
                "title": obj.get("title", ""),
                "text": sanitize_html(obj.get("text", "")),
                "orig": obj.get("orig", ""),
                "user_id": user_obj.get("id", ""),
                "user_name": user_obj.get("name", ""),
                "picture": user_obj.get("picture", ""),
                "score": obj.get("score", 0),
                "votes": obj.get("votes") or {},
                "controversy": obj.get("controversy", 0.0),
                "pin": obj.get("pin", False),
                "delete": obj.get("delete", False),
                "time": _parse_iso(obj.get("time")),
                "edit_time": _parse_iso(edit_obj.get("time")) if edit_obj.get("time") else None,
                "edit_summary": edit_obj.get("summary", ""),
            }
        )

    return _replace_site_comments(
        site,
        records,
        users_meta=header.get("users") or [],
        posts_meta=header.get("posts") or [],
    )


# =============================================================================
# Disqus, WordPress WXR, and Commento Importers
# =============================================================================


def _strip_xml_preamble(data: bytes) -> bytes:
    """Strip UTF-8 BOM or stray leading characters before the first '<' (Go xml.Decoder parity)."""
    idx = data.find(b"<")
    return data[idx:] if idx > 0 else data


def import_disqus(site: CommentSite, raw_bytes: bytes) -> int:
    """Import comments from a Disqus XML export."""
    data = _strip_xml_preamble(_maybe_gunzip(raw_bytes))
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise MigratorError(f"can't read disqus export: {exc}") from exc

    if _local_tag(root.tag) != "disqus":
        raise MigratorError(f"not a disqus export, root element is <{_local_tag(root.tag)}>")

    threads: dict[str, tuple[str, str]] = {}
    for elem in root:
        if _local_tag(elem.tag) == "thread":
            if _child_text(elem, "isDeleted").lower() == "true":
                continue
            tid = _attr_by_local(elem, "id")
            link = _child_text(elem, "link")
            title = _child_text(elem, "title")
            if tid and link:
                threads[tid] = (link, title)

    records: list[dict[str, Any]] = []
    for elem in root:
        if _local_tag(elem.tag) != "post":
            continue
        thread_el = _child_elem(elem, "thread")
        tid = _attr_by_local(thread_el, "id") if thread_el is not None else ""
        if tid not in threads:
            continue
        link, title = threads[tid]

        parent_el = _child_elem(elem, "parent")
        pid = _attr_by_local(parent_el, "id") if parent_el is not None else ""
        author_el = _child_elem(elem, "author")
        author_name = _child_text(author_el, "name") if author_el is not None else "Anonymous"
        author_username = _child_text(author_el, "username") if author_el is not None else ""

        is_deleted = _child_text(elem, "isDeleted").lower() == "true"
        is_spam = _child_text(elem, "isSpam").lower() == "true"
        msg = _child_text(elem, "message").replace("\n", "").replace("\t", "")

        post_id = _attr_by_local(elem, "id") or _child_text(elem, "id")
        if not post_id:
            continue
        created_raw = _child_text(elem, "createdAt")
        try:
            created_dt = datetime.datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
            if timezone.is_naive(created_dt):
                created_dt = timezone.make_aware(created_dt, datetime.timezone.utc)
        except ValueError:
            continue

        uid_seed = author_username or author_name or "anonymous"
        records.append(
            {
                "id": post_id,
                "pid": pid,
                "url": link,
                "title": title,
                "text": "" if (is_deleted or is_spam) else sanitize_html(msg),
                "orig": "",
                "user_id": "deleted"
                if (is_deleted or is_spam)
                else f"disqus_{encode_id(uid_seed)}",
                "user_name": "deleted" if (is_deleted or is_spam) else author_name,
                "delete": is_deleted or is_spam,
                "time": created_dt,
            }
        )

    return _replace_site_comments(site, records)


_WP_URL_RE = re.compile(r"(?P<url>https?://[^\s<>\"']+)")
_WP_BLOCK_SPLIT_RE = re.compile(
    r"(<pre\b[^>]*>[\s\S]*?</pre>|<code\b[^>]*>[\s\S]*?</code>|<a\b[^>]*>[\s\S]*?</a>)",
    re.IGNORECASE,
)


def _wp_comment_html(raw: str) -> str:
    """Convert WordPress comment text to sanitized HTML without interpreting Markdown.

    Matches WordPress's comment_text behavior (Remark42 migrator/wordpress.go):
    - Keeps Markdown syntax (*em*, `code`, # heading) literal
    - Wraps blank-line-separated paragraphs in <p> and single newlines in <br/>
    - Auto-links bare http(s):// URLs (up to 2000 chars) outside <a>/<code>/<pre>
    - Sanitizes HTML with rel="nofollow ugc"
    """
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""

    # Auto-link bare URLs outside existing <a>, <code>, <pre>
    def _link_url(m: re.Match[str]) -> str:
        url = m.group("url")
        if len(url) > 2000:
            return url
        # Strip trailing sentence punctuation
        trail = ""
        while (
            url and url[-1] in ".,;:!?" or (url.endswith(")") and url.count(")") > url.count("("))
        ):
            trail = url[-1] + trail
            url = url[:-1]
        return f'<a href="{url}">{url}</a>{trail}'

    parts = _WP_BLOCK_SPLIT_RE.split(text)
    for i in range(0, len(parts), 2):
        parts[i] = _WP_URL_RE.sub(_link_url, parts[i])
    linked = "".join(parts)

    # Wrap non-block paragraphs in <p> with <br/> for single line breaks
    paragraphs = re.split(r"\n{2,}", linked)
    out: list[str] = []
    for para in paragraphs:
        p = para.strip()
        if not p:
            continue
        if re.match(r"^<(?:pre|blockquote|p|ul|ol|div)\b", p, re.IGNORECASE):
            out.append(p)
        else:
            out.append("<p>" + p.replace("\n", "<br/>\n") + "</p>")
    return sanitize_html("\n".join(out) + ("\n" if out else ""))


def import_wordpress(site: CommentSite, raw_bytes: bytes) -> int:
    """Import approved reader comments from a WordPress WXR XML export."""
    data = _strip_xml_preamble(_maybe_gunzip(raw_bytes))
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise MigratorError(f"can't read wordpress export: {exc}") from exc

    if _local_tag(root.tag) != "rss":
        raise MigratorError(f"not a wordpress export, root element is <{_local_tag(root.tag)}>")

    channel = _child_elem(root, "channel")
    if channel is None or _child_elem(channel, "wxr_version") is None:
        raise MigratorError("not a wordpress export, missing <wp:wxr_version>")

    records: list[dict[str, Any]] = []
    for elem in channel:
        if _local_tag(elem.tag) != "item":
            continue
        link = _child_text(elem, "link")
        title = _child_text(elem, "title")
        for child in elem:
            if _local_tag(child.tag) != "comment":
                continue
            if _child_text(child, "comment_approved") != "1":
                continue
            ctype = _child_text(child, "comment_type")
            if ctype not in ("", "comment", "review"):
                continue
            author = _child_text(child, "comment_author") or "Anonymous"
            content = _child_text(child, "comment_content")
            pid = _child_text(child, "comment_parent")
            if pid == "0":
                pid = ""
            records.append(
                {
                    "id": _child_text(child, "comment_id"),
                    "pid": pid,
                    "url": link,
                    "title": title,
                    "text": _wp_comment_html(content),
                    "orig": "",
                    "user_id": f"wordpress_{encode_id(author)}",
                    "user_name": author,
                    "time": _parse_iso(_child_text(child, "comment_date_gmt")),
                }
            )

    return _replace_site_comments(site, records)


def import_commento(site: CommentSite, raw_bytes: bytes) -> int:
    """Import approved comments from a Commento JSON export."""
    data = _maybe_gunzip(raw_bytes)
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MigratorError(f"can't read commento export: {exc}") from exc

    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("comments"), list)
        or not isinstance(payload.get("commenters"), list)
    ):
        raise MigratorError("not a commento export, missing comments/commenters lists")

    users: dict[str, tuple[str, str]] = {
        "anonymous": (f"commento_{encode_id('anonymous')}", "Anonymous"),
    }
    for cm in payload["commenters"]:
        che = cm.get("commenterHex", "")
        if che:
            users[che] = (f"commento_{encode_id(che)}", cm.get("name") or "Anonymous")

    records: list[dict[str, Any]] = []
    for c in payload["comments"]:
        che = c.get("commenterHex", "")
        if che not in users:
            continue
        state = c.get("state", "")
        if state not in ("", "approved"):
            continue

        md = c.get("markdown", "")
        is_deleted = bool(c.get("deleted")) or (md == "[deleted]" and che == "anonymous")
        pid = c.get("parentHex", "")
        if pid == "root":
            pid = ""

        domain = c.get("domain", "")
        path = c.get("url", "")
        comment_url = urljoin(f"https://{domain}/", path.lstrip("/")) if domain else path
        uid, uname = users[che]
        records.append(
            {
                "id": c.get("commentHex", ""),
                "pid": pid,
                "url": comment_url,
                "title": "",
                "text": (
                    ""
                    if is_deleted
                    else format_comment_text(md, disable_fancy=site.disable_fancy_text_formatting)
                ),
                "orig": "" if is_deleted else md,
                "user_id": "deleted" if is_deleted else uid,
                "user_name": "deleted" if is_deleted else uname,
                "delete": is_deleted,
                "time": _parse_iso(c.get("creationDate")),
            }
        )

    return _replace_site_comments(site, records)


def import_by_provider(site: CommentSite, provider: str, raw_bytes: bytes) -> int:
    """Dispatch import by Remark42 provider name."""
    p = (provider or "native").lower()
    if p in ("", "native", "remark"):
        return import_native(site, raw_bytes)
    if p == "disqus":
        return import_disqus(site, raw_bytes)
    if p == "wordpress":
        return import_wordpress(site, raw_bytes)
    if p == "commento":
        return import_commento(site, raw_bytes)
    raise MigratorError(f"unknown import provider {provider!r}")
