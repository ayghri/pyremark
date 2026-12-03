"""Remark42-compatible HTTP error codes and response helpers.

Matches remark42/backend/app/rest/httperrors.go exactly.
"""

from rest_framework.response import Response

ERR_INTERNAL = 0  # any internal error
ERR_COMMENT_NOT_FOUND = 1  # can't find comment
ERR_DECODE = 2  # failed to unmarshal incoming request
ERR_NO_ACCESS = 3  # rejected by auth
ERR_COMMENT_VALIDATION = 4  # validation failed
ERR_POST_NOT_FOUND = 5  # can't find post
ERR_SITE_NOT_FOUND = 6  # can't find site
ERR_USER_BLOCKED = 7  # user blocked
ERR_READ_ONLY = 8  # write failed on read only
ERR_COMMENT_REJECTED = 9  # general error on rejected comment change
ERR_COMMENT_EDIT_EXPIRED = 10  # too late for edit
ERR_COMMENT_EDIT_CHANGED = 11  # parent comment with reply cannot be changed
ERR_VOTE_REJECTED = 12  # general error on vote rejected
ERR_VOTE_SELF = 13  # vote for own comment
ERR_VOTE_DBL = 14  # already voted for the comment
ERR_VOTE_MAX = 15  # too many votes for the comment
ERR_VOTE_MIN_SCORE = 16  # min score reached for the comment
ERR_ACTION_REJECTED = 17  # general error for rejected actions
ERR_ASSET_NOT_FOUND = 18  # requested file not found
ERR_COMMENT_RESTRICT_WORDS = 19  # restricted words in a comment
ERR_IMG_NOT_FOUND = 20  # posted image not found in the storage


def error_response(
    http_status: int,
    error: str,
    details: str,
    code: int = ERR_INTERNAL,
) -> Response:
    """Return a JSON error response matching Remark42's {error, details, code} shape."""
    return Response(
        {
            "error": str(error),
            "details": details,
            "code": code,
        },
        status=http_status,
    )
