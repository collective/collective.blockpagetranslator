"""A site's monthly budget for translators that cost: at most
`monthly_characters` (the site's registry; empty, no cap) characters sent in
a calendar month (UTC; Google bills by Pacific time, so the turn can be a few
hours off). The count is kept in the site, and taken before each send, in a
transaction of its own (page_translation), so the cap is never passed. What a
call that then failed never sent is given back (refund); a call still running
at its page's deadline keeps its count, as it may yet be billed.

A translator marked `free` (the stub) is neither counted nor capped; any
other is, whatever it is.
"""

from datetime import datetime
from datetime import timezone
from persistent.mapping import PersistentMapping
from plone.registry.interfaces import IRegistry
from zope.annotation.interfaces import IAnnotations
from zope.component import queryUtility


SETTING = "collective.blockpagetranslator.monthly_characters"
COUNT = "collective.blockpagetranslator.budget"


def month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def is_free(translate_text) -> bool:
    return bool(getattr(translate_text, "free", False))


def cap() -> int | None:
    """The site's monthly cap, or None for none. Read in the site."""
    registry = queryUtility(IRegistry)
    value = registry.get(SETTING) if registry is not None else None
    return value or None


def used(site) -> int:
    """The characters counted this month."""
    count = IAnnotations(site).get(COUNT)
    if count is None or count["month"] != month():
        return 0
    return count["characters"]


def left(site) -> int | None:
    """What the cap leaves this month, or None with no cap."""
    limit = cap()
    return None if limit is None else max(0, limit - used(site))


def spend(site, characters: int) -> bool:
    """Count `characters` about to be sent; False, with nothing counted, if
    they would pass the cap. Commits with the caller's transaction."""
    limit = cap()
    total = used(site) + characters
    if limit is not None and total > limit:
        return False
    IAnnotations(site)[COUNT] = PersistentMapping(month=month(), characters=total)
    return True


def refund(site, characters: int, counted_in: str) -> None:
    """Take back `characters` counted in the month `counted_in` and never
    sent. Nothing, once the month has turned: the new month's count is its
    own. Never below 0: the count can have been reset by hand meanwhile.
    Commits with the caller's transaction."""
    if counted_in != month():
        return
    IAnnotations(site)[COUNT] = PersistentMapping(
        month=counted_in, characters=max(0, used(site) - characters)
    )
