"""Which of a customer's teams a contact sits in.

The people we deal with at a customer fall into four teams, and the contacts
card groups them that way: procurement / purchasing (who buys), planner /
engineering (who specifies), maintenance / user (who uses the parts), and
everyone else. A contact's team is set on the contact; left empty, it is
worked out from their position, so contacts already on file land in a group
without anybody re-entering them.
"""
from __future__ import annotations

import re

GROUPS = ("procurement", "engineering", "maintenance", "others")

# Checked in this order; the first that matches wins. English and Indonesian,
# matched from the start of a word ("purchas" finds Purchasing, Purchaser).
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("procurement", (r"purchas", r"procure", r"pengadaan", r"pembelian", r"buyer", r"sourcing",
                     r"supply chain", r"scm\b")),
    ("engineering", (r"planner", r"planning", r"plan\b", r"ppic", r"engineer", r"teknik",
                     r"technical", r"design", r"drafter", r"perencana")),
    ("maintenance", (r"mainten", r"perawatan", r"pemeliharaan", r"mechanic", r"mekanik", r"workshop",
                     r"user\b", r"produksi", r"production", r"operation", r"operasional", r"operator",
                     r"plant", r"foreman", r"jetty", r"site\b", r"lapangan", r"electric", r"listrik")),
)


def infer(position: str | None) -> str:
    """The team a position points to; "others" when nothing does."""
    text = (position or "").lower()
    for group, patterns in _RULES:
        if any(re.search(r"\b" + pat, text) for pat in patterns):
            return group
    return "others"


def clean(value: str | None) -> str | None:
    """A group as set by hand: one of GROUPS, or None for "work it out"."""
    v = (value or "").strip().lower()
    return v if v in GROUPS else None
