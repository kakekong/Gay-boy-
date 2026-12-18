"""How alike two part names are, for suggesting "this may be the same part".

The catalogue's own rule for "same part" (stock_sync.loose_key) is strict: the
names must be identical once case, spacing and punctuation are ignored. That
is right for matching automatically, and wrong for the case it cannot see —
one part written in two vocabularies, "RANTAI 415S" in one file and "ROLLER
CHAIN 415S" in the catalogue. This scores the likeness so a person can be
*shown* the near ones and decide. Nothing here links anything by itself.

The score (0–1) weighs, in order of what decides a part:

* the numbers in the name — sizes, pitches, drawing numbers. Two names whose
  numbers have nothing in common are different parts however alike the words
  are (a 120-1 chain is not a 140-1 chain), so their score is capped low;
* the words, after mapping the common Indonesian and English terms to one
  (rantai → chain, pen → pin, baut → bolt) and dropping filler (U/ for, made
  in China, the brand);
* the spelling overall, for words written slightly differently.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

# One word for each thing, whichever language or habit wrote it.
SYNONYMS = {
    "RANTAI": "CHAIN", "CHAINS": "CHAIN",
    "PEN": "PIN", "PINS": "PIN", "COTTER": "SPLITPIN", "SPLIT": "SPLITPIN",
    "BAUT": "BOLT", "BOLTS": "BOLT", "MUR": "NUT", "NUTS": "NUT",
    "RING": "WASHER", "WASHERS": "WASHER", "CINCIN": "WASHER",
    "GIGI": "SPROCKET", "GIR": "SPROCKET", "SPROKET": "SPROCKET", "SPROCKETS": "SPROCKET",
    "BUSHING": "BUSH", "BUSHINGS": "BUSH", "BOS": "BUSH",
    "PLAT": "PLATE", "PLATES": "PLATE",
    "RODA": "WHEEL", "WHEELS": "WHEEL",
    "SAMBUNGAN": "LINK", "LINKS": "LINK", "LNK": "LINK", "LIK": "LINK",
    "CL": "CONNECTINGLINK", "OL": "OFFSETLINK",
    "ROLLERS": "ROLLER", "ROL": "ROLLER",
    "LAMPIRAN": "ATTACHMENT", "ATT": "ATTACHMENT", "ATTACHMENTS": "ATTACHMENT", "ATTACMENT": "ATTACHMENT",
    "BAJA": "STEEL", "STAINLESS": "SUS", "SS": "SUS",
    "MTR": "M", "METER": "M", "MM": "MM",
}
# Words that say who it is for, where it is made, or nothing at all.
FILLER = {
    "U", "UNTUK", "FOR", "WITH", "W", "AND", "DAN", "THE", "OF", "TO", "NO", "PN", "P",
    "PT", "CV", "MADE", "IN", "CHINA", "MERK", "BRAND", "VOLER", "TYPE", "SIZE",
    "SPARE", "PART", "EVERY", "REFF", "REF", "DWG", "DRAWING", "MATERIAL", "SET", "PCS",
}


# Terms of two words that name one thing, read as one word first.
PHRASES = [
    (r"\bCONNECTING\s+LINKS?\b|\bCONN\.?\s*LINK\b", " CONNECTINGLINK "),
    (r"\bOFFSET\s+LINKS?\b", " OFFSETLINK "),
    (r"\b(?:SPLIT|COTTER)\s+PINS?\b|\bPIN\s+(?:SPLIT|COTTER)\b", " SPLITPIN "),
    (r"\bROLLER\s+CHAINS?\b|\bRANTAI\s+ROL\b", " ROLLERCHAIN "),
    (r"\bOUT\s*BOARD\b", " OUTBOARD "),
]


def tokens(name: str | None) -> list[str]:
    """The name as a list of meaningful words and numbers. Letters and digits
    stuck together are split ("8X80" → 8, X, 80), so a size written either
    way reads the same."""
    s = (name or "").upper()
    for pat, rep in PHRASES:
        s = re.sub(pat, rep, s)
    s = re.sub(r"(?<=[A-Z])(?=\d)|(?<=\d)(?=[A-Z])", " ", s)
    out = []
    for w in re.split(r"[^A-Z0-9]+", s):
        if not w or w in FILLER or (len(w) == 1 and w.isalpha() and w != "X"):
            continue
        w = SYNONYMS.get(w, w)
        out.append(w.lstrip("0") or "0" if w.isdigit() else w)
    return [w for w in out if w != "X"]


_SIZE = re.compile(r"\d+(?:[.,]\d+)?(?:\s*[-X×/*]\s*\d+(?:[.,]\d+)?)*")


def sizes(name: str | None) -> set[str]:
    """The numbers in a name read whole: "120-1", "8 x 80" → "8X80", "SUS316"
    → "316". A size is one value, so 120-1 and 140-1 share nothing."""
    out = set()
    for m in _SIZE.findall((name or "").upper()):
        v = re.sub(r"\s+", "", m).replace("×", "X").replace("*", "X").replace(",", ".")
        out.add(re.sub(r"(?<![\d.])0+(?=\d)", "", v))
    return out


def score(a: str | None, b: str | None) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    # How much the names share, and how much of the shorter one the longer
    # covers: a supplier's long description of a part ("Split pin 8x80 P/N 17,
    # spare part for Hitachi outboard chain, drawing …") still holds the
    # catalogue's short name for it.
    both = len(sa & sb)
    words = 0.5 * both / len(sa | sb) + 0.5 * both / min(len(sa), len(sb))
    na, nb = sizes(a), sizes(b)
    if na and nb:
        n = len(na & nb)
        nums = 0.5 * n / len(na | nb) + 0.5 * n / min(len(na), len(nb))
    else:
        nums = words
    spell = SequenceMatcher(None, " ".join(sorted(sa)), " ".join(sorted(sb))).ratio()
    s = 0.40 * words + 0.35 * nums + 0.25 * spell
    if na and nb and not (na & nb):
        s = min(s, 0.30)          # different sizes: a different part
    elif na and nb and not (na <= nb or nb <= na):
        s = min(s, 0.55)          # some sizes differ: shown, but below real matches
    return round(s, 3)


def similar(name: str, items, *, limit: int = 3, floor: float = 0.40) -> list[tuple[float, object]]:
    """The `limit` items whose names are most like `name`, best first, scoring
    at least `floor`. Only items sharing a word or number are scored at all."""
    mine = set(tokens(name))
    if not mine:
        return []
    found = []
    for it in items:
        if not mine & set(tokens(it.name)):
            continue
        s = score(name, it.name)
        if s >= floor:
            found.append((s, it))
    found.sort(key=lambda x: (-x[0], x[1].name or ""))
    return found[:limit]
