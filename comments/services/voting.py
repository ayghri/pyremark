"""Voting engine matching Remark42 DataStore.Vote semantics.

Mirrors remark42/backend/app/store/service/service.go (Vote, voterNetwork, controversy).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
import re

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from comments.models import CommentVote, PyRemark42Comment
from comments.services import errors


class VoteError(Exception):
    """Error raised when a vote is rejected, carrying Remark42 error code & HTTP status."""

    def __init__(self, message: str, code: int, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def voter_network(ip: str) -> str:
    """Normalize voter IP for same-IP deduplication: IPv4 exact, IPv6 masked to /64."""
    if not ip:
        return ""
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv4Address):
        return str(addr)
    network = ipaddress.ip_network(f"{addr}/64", strict=False)
    return str(network)


_SHA1_HEX_RE = re.compile(r"^[0-9a-f]{40}$")


def hash_value(val: str, secret: str | None = None) -> str:
    """HMAC-SHA1 hex digest matching Remark42 store.HashValue (idempotent on SHA-1 hex)."""
    if not val:
        return ""
    if _SHA1_HEX_RE.match(val):
        return val
    key = (secret if secret is not None else settings.SECRET_KEY).encode("utf-8")
    return hmac.new(key, val.encode("utf-8"), hashlib.sha1).hexdigest()


def calculate_controversy(ups: int, downs: int) -> float:
    """Calculate Reddit-style controversy score matching Remark42 DataStore.controversy."""
    if ups <= 0 or downs <= 0:
        return 0.0
    magnitude = ups + downs
    balance = (downs / ups) if ups > downs else (ups / downs)
    return math.pow(magnitude, balance)


def cast_vote(
    comment: PyRemark42Comment,
    voter_id: str,
    vote_up: bool,
    voter_ip: str = "",
) -> PyRemark42Comment:
    """Cast an upvote (vote_up=True) or downvote (vote_up=False) on comment.

    Remark42 rules:
    - Cannot vote on own comment (except 'dev' user) -> ErrVoteSelf (13)
    - Voting the same direction twice -> ErrVoteDbl (14)
    - Voting the opposite direction cancels the existing vote (returns to 0)
    - max_votes >= 0 caps total active votes -> ErrVoteMax (15)
    - positive_score prevents score dropping below 0 -> ErrVoteMinScore (16)
    - restrict_same_ip_votes blocks same IP/64 within duration -> ErrActionRejected (17)
    """
    site = comment.page.site if comment.page else None
    vote_val = 1 if vote_up else -1

    if comment.effective_author_id == voter_id and voter_id != "dev":
        raise VoteError(
            f"user {voter_id} can not vote for his own comment {comment.id}",
            errors.ERR_VOTE_SELF,
        )

    ip_hash = hash_value(voter_network(voter_ip)) if voter_ip else ""

    with transaction.atomic():
        comment = PyRemark42Comment.objects.select_for_update().get(pk=comment.pk)
        existing = CommentVote.objects.filter(comment=comment, voter_id=voter_id).first()

        if existing is not None and existing.vote == vote_val:
            raise VoteError(
                f"user {voter_id} already voted for {comment.id}",
                errors.ERR_VOTE_DBL,
            )

        # Same-IP vote restriction check (only for another user, not taking back own vote)
        if site and site.restrict_same_ip_votes and ip_hash and existing is None:
            same_ip_qs = CommentVote.objects.filter(comment=comment, ip_hash=ip_hash).exclude(
                voter_id=voter_id
            )
            if site.same_ip_vote_duration > 0:
                cutoff = timezone.now() - timezone.timedelta(seconds=site.same_ip_vote_duration)
                same_ip_qs = same_ip_qs.filter(updated_at__gt=cutoff)
            if same_ip_qs.exists():
                raise VoteError(
                    f"the same ip already voted for {comment.id}",
                    errors.ERR_ACTION_REJECTED,
                )

        # Max votes check (only when adding a new vote)
        max_votes = site.max_votes if site else -1
        if max_votes >= 0 and existing is None:
            current_votes = CommentVote.objects.filter(comment=comment).count()
            if current_votes >= max_votes:
                raise VoteError(
                    f"maximum number of votes exceeded for comment {comment.id}",
                    errors.ERR_VOTE_MAX,
                )

        # Positive score check
        if site and site.positive_score and comment.score <= 0 and not vote_up:
            raise VoteError(
                f"minimal score reached for comment {comment.id}",
                errors.ERR_VOTE_MIN_SCORE,
            )

        if existing is not None and existing.vote != vote_val:
            # Opposite vote cancels previous vote (Remark42 "+ - -" / "- + +" behavior)
            existing.delete()
        else:
            CommentVote.objects.create(
                comment=comment,
                voter_id=voter_id,
                ip_hash=ip_hash,
                vote=vote_val,
            )

        # Recompute denormalized vote counts, score, and controversy accurately
        ups = CommentVote.objects.filter(comment=comment, vote=1).count()
        downs = CommentVote.objects.filter(comment=comment, vote=-1).count()
        comment.like_count = ups
        comment.dislike_count = downs
        comment.score = ups - downs
        comment.controversy = calculate_controversy(ups, downs)
        comment.save(update_fields=["like_count", "dislike_count", "score", "controversy"])

    return comment
