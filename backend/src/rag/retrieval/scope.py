"""Tenant and visibility scoping for retrieval.

Every retrieval query is constrained to a single organization and to the document
visibilities that the caller's role is allowed to see. Both predicates live inside
the SQL statement, ahead of ORDER BY/LIMIT: filtering in Python after the fact
would silently return short result sets and leak rank information about documents
the caller may not read.
"""

from __future__ import annotations

ADMIN_ROLE = "admin"
MEMBER_ROLE = "member"

# Mirrors ck_papers_visibility. Ordered least- to most-restrictive so that a role
# grant is always a prefix of ALL_VISIBILITIES.
NORMAL = "normal"
SENSITIVE = "sensitive"
ALL_VISIBILITIES: tuple[str, ...] = (NORMAL, SENSITIVE)
MEMBER_VISIBILITIES: tuple[str, ...] = (NORMAL,)


def visible_to(role: str) -> tuple[str, ...]:
    """Return the document visibilities a user with `role` may retrieve.

    Scoping is always *within the caller's own organization*; this only decides
    how far inside that organization they may look. Admins reach both levels,
    members see `normal` documents only.
    """
    return ALL_VISIBILITIES if role == ADMIN_ROLE else MEMBER_VISIBILITIES
