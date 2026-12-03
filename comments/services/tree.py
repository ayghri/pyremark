"""Comment tree builder, sorting, and pagination matching Remark42.

Exact port of remark42/backend/app/store/service/tree.go and engine.LessComments.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


def compute_reachable_active_ids(
    rows: Iterable[tuple[int, int | None, bool, bool]],
) -> tuple[set[int], set[int]]:
    """Compute reachable and countable comment IDs via iterative BFS from valid roots.

    Each row is `(comment_id, parent_id, is_traversable, is_countable)`:
    - Root comments have `parent_id in (None, 0, comment_id)`.
    - Only nodes with `is_traversable=True` can anchor descendants.
    - Unapproved parents (`is_traversable=False`), missing/orphan parents, and cycles
      are never traversed, so approved descendants beneath them are excluded.

    Returns:
      `(reachable_ids, active_ids)` where `active_ids <= reachable_ids`.
    """
    children_by_parent: dict[int | None, list[int]] = {}
    countable: set[int] = set()

    for cid, pid, is_traversable, is_countable in rows:
        if not is_traversable:
            continue
        norm_pid = None if (not pid or pid == cid) else pid
        children_by_parent.setdefault(norm_pid, []).append(cid)
        if is_countable:
            countable.add(cid)

    reachable: set[int] = set()
    active: set[int] = set()
    queue: deque[int] = deque(children_by_parent.get(None, ()))
    while queue:
        cid = queue.popleft()
        if cid in reachable:
            continue
        reachable.add(cid)
        if cid in countable:
            active.add(cid)
        for child_id in children_by_parent.get(cid, ()):
            if child_id not in reachable:
                queue.append(child_id)

    return reachable, active


def public_active_ids_by_page(page_ids: Iterable[int]) -> dict[int, set[int]]:
    """Return `{page_id: set_of_publicly_reachable_active_comment_ids}` in one query.

    Only approved (`is_public=True`), non-deleted, non-removed comments whose entire
    ancestor chain up to a root comment on the same page has `is_public=True` are included.
    """
    ids = {pid for pid in page_ids if pid is not None}
    if not ids:
        return {}

    from comments.models import PyRemark42Comment

    rows_by_page: dict[int, list[tuple[int, int | None, bool, bool]]] = {pid: [] for pid in ids}
    for (
        page_id,
        cid,
        parent_id,
        is_public,
        is_deleted,
        is_removed,
    ) in PyRemark42Comment.objects.filter(page_id__in=ids).values_list(
        "page_id", "id", "parent_id", "is_public", "is_deleted", "is_removed"
    ):
        rows_by_page[page_id].append(
            (cid, parent_id, bool(is_public), bool(is_public and not is_deleted and not is_removed))
        )

    result: dict[int, set[int]] = {}
    for page_id, rows in rows_by_page.items():
        _, active = compute_reachable_active_ids(rows)
        result[page_id] = active
    return result


def filter_publicly_reachable_comments(comments: list) -> list:
    """Filter a list of PyRemark42Comment objects to those publicly reachable on their pages."""
    if not comments:
        return []
    active_by_page = public_active_ids_by_page(c.page_id for c in comments if c.page_id)
    return [c for c in comments if c.page_id and c.id in active_by_page.get(c.page_id, ())]


def filter_reachable_envelopes(envelopes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only envelopes reachable from root comments (`_pid == ''`) in `envelopes`.

    Ensures plain-format responses never leak orphaned sub-comments whose parent was
    excluded (e.g., an unapproved parent hidden from public viewers) and is cycle-safe.
    """
    if not envelopes:
        return []
    children_by_pid: dict[str, list[str]] = {}
    for env in envelopes:
        children_by_pid.setdefault(env["_pid"], []).append(env["_id"])

    reachable: set[str] = set()
    queue: deque[str] = deque(children_by_pid.get("", ()))
    while queue:
        cid = queue.popleft()
        if cid in reachable:
            continue
        reachable.add(cid)
        for child_id in children_by_pid.get(cid, ()):
            if child_id not in reachable:
                queue.append(child_id)

    return [env for env in envelopes if env["_id"] in reachable]


@dataclass
class TreeNode:
    comment_data: dict[str, Any]
    comment_id: str
    timestamp: datetime
    score: int
    controversy: float
    deleted: bool
    replies: list[TreeNode] = field(default_factory=list)
    ts_modified: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"comment": self.comment_data}
        if self.replies:
            result["replies"] = [r.to_dict() for r in self.replies]
        return result


def _sort_key_comment(item: dict[str, Any], sort_type: str):
    """Build a deterministic sort key matching engine.LessComments."""
    ts: datetime = item["_ts"]
    ts_sec = ts.timestamp()
    score: int = item["_score"]
    controversy: float = item["_controversy"]

    if sort_type in ("-time", "-active"):
        return (-ts_sec,)
    if sort_type in ("+time", "time", "+active", "active"):
        return (ts_sec,)
    if sort_type == "-score":
        return (-score, ts_sec)
    if sort_type in ("+score", "score"):
        return (score, ts_sec)
    if sort_type == "-controversy":
        return (-controversy, ts_sec)
    if sort_type in ("+controversy", "controversy"):
        return (controversy, ts_sec)
    # Default: oldest first
    return (ts_sec,)


def sort_plain_comments(items: list[dict[str, Any]], sort_type: str) -> list[dict[str, Any]]:
    """Sort a flat list of serialized comment envelopes according to Remark42 sort rules."""
    return sorted(items, key=lambda item: _sort_key_comment(item, sort_type))


def _sort_key_node(node: TreeNode, sort_type: str):
    ts_sec = node.timestamp.timestamp()
    if sort_type == "-active":
        mod = (node.ts_modified or node.timestamp).timestamp()
        return (-mod,)
    if sort_type in ("+active", "active"):
        mod = (node.ts_modified or node.timestamp).timestamp()
        return (mod,)
    if sort_type == "-time":
        return (-ts_sec,)
    if sort_type in ("+time", "time"):
        return (ts_sec,)
    if sort_type == "-score":
        return (-node.score, ts_sec)
    if sort_type in ("+score", "score"):
        return (node.score, ts_sec)
    if sort_type == "-controversy":
        return (-node.controversy, ts_sec)
    if sort_type in ("+controversy", "controversy"):
        return (node.controversy, ts_sec)
    return (ts_sec,)


def _count_replies(node: TreeNode) -> int:
    total = 0
    for r in node.replies:
        total += 1 + _count_replies(r)
    return total


def build_tree(
    items: list[dict[str, Any]],
    sort_type: str = "-time",
    limit: int = 0,
    offset_id: str = "",
) -> tuple[list[dict[str, Any]], int, str, list[dict[str, Any]]]:
    """Build Remark42 comment tree from flat comment items.

    Each element of `items` must contain:
      - "data": Remark42 comment dict
      - "_id": str
      - "_pid": str ("" for top-level)
      - "_ts": datetime
      - "_score": int
      - "_controversy": float
      - "_deleted": bool
      - "_pin": bool

    Returns:
      (nodes_dicts, count_left, last_comment_id, pinned_dicts_if_paginated)
    """
    if not items:
        return [], 0, "", []

    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        pid = item["_pid"]
        children_by_parent.setdefault(pid, []).append(item)

    visited: set[str] = set()

    def _build_subtree(item: dict[str, Any]) -> tuple[TreeNode, bool, datetime]:
        visited.add(item["_id"])
        node = TreeNode(
            comment_data=item["data"],
            comment_id=item["_id"],
            timestamp=item["_ts"],
            score=item["_score"],
            controversy=item["_controversy"],
            deleted=item["_deleted"],
        )
        latest_ts = item["_ts"]
        has_visible = not item["_deleted"]

        child_items = children_by_parent.get(item["_id"], [])
        # Replies are always sorted chronologically (oldest first)
        child_items = sorted(child_items, key=lambda c: c["_ts"])

        for child in child_items:
            if child["_id"] in visited:
                continue
            child_node, child_visible, child_latest = _build_subtree(child)
            if not child_visible:
                # Prune all-deleted subtrees
                continue
            has_visible = True
            if child_latest > latest_ts:
                latest_ts = child_latest
            node.replies.append(child_node)

        node.ts_modified = latest_ts
        return node, has_visible, latest_ts

    root_nodes: list[TreeNode] = []
    for top in children_by_parent.get("", []):
        if top["_id"] in visited:
            continue
        node, visible, _ = _build_subtree(top)
        if not visible:
            continue
        root_nodes.append(node)

    root_nodes.sort(key=lambda n: _sort_key_node(n, sort_type))

    # Apply offset_id and limit on top-level subtrees (Remark42 Tree.limit semantics)
    start = 0
    if offset_id:
        for idx, n in enumerate(root_nodes):
            if n.comment_id == offset_id:
                start = idx + 1
                break
    if start >= len(root_nodes):
        return [], 0, "", []

    sliced = root_nodes[start:]
    count_left = 0
    last_comment_id = ""

    if limit > 0:
        limited: list[TreeNode] = []
        comments_count = 0
        for node in sliced:
            subtree_count = _count_replies(node) + 1
            if comments_count >= limit:
                count_left += subtree_count
                continue
            if comments_count + subtree_count > limit and len(limited) > 0:
                count_left += subtree_count
                comments_count = limit
                continue
            limited.append(node)
            comments_count += subtree_count

        if limited:
            last_comment_id = limited[-1].comment_id
        sliced = limited

    pinned: list[dict[str, Any]] = []
    if limit > 0 and not offset_id and count_left > 0:
        pinned_items = [i for i in items if i["_pin"] and not i["_deleted"]]
        pinned_items.sort(key=lambda i: i["_ts"])
        pinned = [i["data"] for i in pinned_items]

    return [n.to_dict() for n in sliced], count_left, last_comment_id, pinned


def limit_plain_comments(
    items: list[dict[str, Any]],
    limit: int = 0,
    offset_id: str = "",
) -> tuple[list[dict[str, Any]], int, str]:
    """Apply offset_id and limit to plain comments list (Remark42 limitComments semantics)."""
    res = items
    if offset_id:
        for idx, item in enumerate(res):
            if item["_id"] == offset_id:
                res = res[idx + 1 :]
                break

    count_left = 0
    if limit > 0 and len(res) > limit:
        count_left = len(res) - limit
        res = res[:limit]

    last_id = res[-1]["_id"] if (limit > 0 and res) else ""
    return res, count_left, last_id
