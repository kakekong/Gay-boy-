"""Finding parts by what someone typed, without one wrong word emptying the list.

Every word typed must appear in the part's name or code, in any order — so
each word narrows the list. But a word that matches nothing used to empty it:
"gigi 60" found nothing when no part is called "gigi", although "60" alone
finds the part. People here write part names in Indonesian, English and shop
jargon, so a word the catalogue does not use is the ordinary case, not a typo.

So the search *defers*: when the words together find nothing, it drops a word
and tries again —

1. first a word no part contains at all (it can only ever empty the list);
2. then the first word, then the next, the way you would retype it yourself;

— until something matches or one word is left. The words it dropped are
returned, so the screen can say "No part has 'gigi' — showing results for
'60'" instead of quietly answering a different question.
"""
from __future__ import annotations

from sqlalchemy import func, select

from app.models.inventory import InventoryItem

MAX_WORDS = 8


def _hay():
    return func.concat(InventoryItem.name, " ", InventoryItem.sku)


def _with(stmt, words):
    for w in words:
        stmt = stmt.where(_hay().ilike(f"%{w}%"))
    return stmt


async def _count(db, stmt) -> int:
    return await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0


async def narrow(db, stmt, q: str | None):
    """`stmt` filtered by the words of `q`, deferring past words that leave
    nothing. Returns (stmt, words used, words dropped)."""
    words = [w for w in (q or "").strip().split() if w][:MAX_WORDS]
    if not words:
        return stmt, [], []
    used, dropped = list(words), []
    while used:
        if await _count(db, _with(stmt, used)):
            return _with(stmt, used), used, dropped
        if len(used) == 1:
            break
        # A word nothing contains, within what is being searched.
        dead = None
        for w in used:
            if not await _count(db, _with(stmt, [w])):
                dead = w
                break
        w = dead if dead is not None else used[0]
        used.remove(w)
        dropped.append(w)
    # Nothing matches even the last word on its own: an honest empty list.
    return _with(stmt, words), words, []
