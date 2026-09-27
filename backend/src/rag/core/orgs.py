"""Organization slug and lookup helpers.

Shared by the registration endpoint and the CLI seeding/eval scripts. The scripts
have no request context and therefore no user to read a tenant from, so they name
the organization they are populating.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rag.models import Organization

SLUG_MAX = 64


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:SLUG_MAX] or "org"


async def allocate_slug(session: AsyncSession, name: str) -> str:
    """Return a slug for `name`, suffixing on collision with existing orgs."""
    base = slugify(name)
    slug = base
    suffix = 1
    while True:
        taken = await session.execute(select(Organization.id).where(Organization.slug == slug))
        if taken.scalar_one_or_none() is None:
            return slug
        suffix += 1
        slug = f"{base[: SLUG_MAX - len(str(suffix)) - 1]}-{suffix}"


async def ensure_org(session: AsyncSession, name: str) -> Organization:
    """Return the organization whose slug matches `name`, creating it if absent.

    Idempotent, so re-running a seed script keeps targeting the same tenant.
    """
    existing = await session.execute(select(Organization).where(Organization.slug == slugify(name)))
    org = existing.scalar_one_or_none()
    if org is not None:
        return org

    org = Organization(name=name, slug=await allocate_slug(session, name))
    session.add(org)
    await session.flush()
    return org
