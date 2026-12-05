"""Supplier price requests — what we ask a vendor to charge us.

The buy-side twin of `price_requests.py`. That one runs sell-side:

    sales lists goods → purchasing fills cost → director sets sell price

and the middle step was a black box. Purchasing asked two or three vendors on
WhatsApp, typed the best number into the cost field, and everything else — who
else was asked, what they said, how long each said delivery would take, how
long the price holds — stayed in a phone. When the director asked "why is this
one so expensive", the answer was a memory.

    purchasing asks N suppliers → each answers → one answer becomes the cost

One row per supplier asked, so three vendors on the same job are three rows
side by side. A request may point at the customer price request it serves, in
which case its quoted prices can be *applied* as the cost on that request —
which is the reason to write any of it down. It may also stand alone: keeping
a price list current, or checking a rate before a tender, has no deal behind
it.

**Sales never reaches this router.** Procurement cost is the one thing sales
must not see (`price_requests` hides it from them line by line), and a
document whose entire content is procurement cost cannot be an exception.
"""

from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record as audit_record
from app.core.db import get_db
from app.core.deps import get_current_user
from app.core.permissions import Role, require
from app.services.spr_money import is_mixed, line_money, total_in
from app.models.price_request import PriceRequest
from app.models.purchasing import Supplier, SupplierPriceRequest
from app.models.user import User
from app.services.numbering import next_supplier_price_request_number

# Purchasing and management only. Not sales, at any tier — see the module
# docstring — and not the tier-0 portal roles, which `require` excludes by
# listing membership explicitly.
#
# Admin is out for the same reason sales is: this document's entire content is
# what a vendor charges us, and admin work the customer side of a job. There is
# no version of it they may open.
router = APIRouter(dependencies=[Depends(require(
    Role.PURCHASING, Role.DIRECTOR, Role.MANAGER,
))])

_OPEN = ("draft", "sent")
# Pulling the customer request's lines across again is allowed for longer than
# editing them by hand is. A request that has been answered is exactly the one
# where the drift matters — the quantities the vendor priced are no longer the
# quantities we need — so purchasing can bring it up to date and go back to
# them. What is finished (closed, cancelled) stays as the record of what was
# actually asked and answered.
#
# Closed is refreshable too. A closed request is the vendor's answer on a job
# that is still live — the customer adds two items and the request we would
# price them against is the one we already closed. Refusing meant raising a
# second request to the same vendor for the same job, which splits one answer
# across two documents. Refreshing a closed one reopens it (see the endpoint),
# because it now holds lines the vendor has not priced. Cancelled stays out:
# that request was voided, not finished.
_REFRESHABLE = ("draft", "sent", "quoted", "closed")


# ─── payloads ────────────────────────────────────────────────────────────────

class ItemIn(BaseModel):
    line_no: int
    description: str
    qty: float = 0
    uom: str | None = None
    note: str | None = None


class LineRef(BaseModel):
    """One line of one customer price request."""
    price_request_id: UUID
    line_no: int


class Assignment(BaseModel):
    """Which supplier is being asked about which lines.

    This is the shape of "PT A does the chain, PT B does the sprockets": one
    job, split down the line list, each half sent to whoever can make it. An
    empty `lines` means "everything in scope", which is the ordinary
    ask-them-all case written the same way.
    """
    supplier_ids: list[UUID] = []
    supplier_id: UUID | None = None      # convenience for a single vendor
    lines: list[LineRef] = []

    def suppliers(self) -> list[UUID]:
        out = list(self.supplier_ids)
        if self.supplier_id and self.supplier_id not in out:
            out.append(self.supplier_id)
        return out


class CreateIn(BaseModel):
    # The simple path: these suppliers, everything in scope, one request each.
    supplier_ids: list[UUID] = []
    # The split path: this supplier gets these lines, that one gets those.
    # Scenario 1 — several suppliers needed to fill one order.
    assignments: list[Assignment] = []

    # What is in scope. One price request, or several combined into a single
    # ask — scenario 2, one vendor covering several jobs in one shipment.
    price_request_id: UUID | None = None
    price_request_ids: list[UUID] = []
    # A subset of the scope for the simple path. Empty = all of it.
    lines: list[LineRef] = []

    # Standalone: no price request behind it at all.
    items: list[ItemIn] = []

    notes: str | None = None
    # For the vendor, not for us — copied into the message that goes to them.
    supplier_notes: str | None = None
    valid_until: date | None = None
    currency: str = "IDR"


class UpdateIn(BaseModel):
    # The number is purchasing's own reference on the sheet they send out —
    # editable until it has gone, after which changing it means the vendor
    # is holding a document that no longer matches ours.
    number: str | None = None
    items: list[ItemIn] | None = None
    notes: str | None = None
    supplier_notes: str | None = None
    valid_until: date | None = None
    currency: str | None = None


class QuotedLine(BaseModel):
    line_no: int
    quoted_price: float
    # "unit" or "total" — purchasing is given whichever the supplier quoted in
    # and should not have to divide by hand. Stored per unit either way, the
    # same convention `price_requests` uses.
    basis: str = "unit"
    lead_days: int | None = None
    note: str | None = None
    # This line's own currency and rate, when it isn't the quote's — one
    # vendor quoting the chain in yuan and the shackles in rupiah. Left out,
    # the line follows the quote's currency.
    currency: str | None = None
    fx_rate: float | None = None


class QuoteIn(BaseModel):
    items: list[QuotedLine] = []
    quoted_lead_days: int | None = None
    valid_until: date | None = None
    notes: str | None = None
    # What the supplier answered in, and what a unit of it costs in rupiah.
    # Both are set here rather than at request time because the vendor is
    # free to answer in whatever they like — you ask a Jiangsu mill for a
    # price and get one in CNY whichever currency the sheet went out in.
    currency: str | None = None
    fx_rate: float | None = None


class CloseIn(BaseModel):
    reason: str | None = None


class CurrencyIn(BaseModel):
    currency: str
    fx_rate: float | None = None


def _to_unit(value: float, basis: str | None, qty: float) -> float:
    """Normalise a quoted figure to a per-unit price.

    Same rule as the sell-side form: a supplier who quotes "12 juta for the
    lot" and one who quotes "600rb each" have to end up comparable.
    """
    if (basis or "unit") == "total" and qty:
        return float(value) / float(qty)
    return float(value)


def _line_total(it: dict) -> float:
    return float(it.get("quoted_price") or 0) * float(it.get("qty") or 0)


def _out(spr: SupplierPriceRequest, supplier: Supplier | None,
         pr: PriceRequest | None = None,
         sources: list[dict] | None = None,
         drift: list[dict] | None = None) -> dict:
    items = [dict(i) for i in (spr.items or [])]
    quoted = [i for i in items if i.get("quoted_price") is not None]
    return {
        # What has moved on the customer request since these lines were
        # copied off it, and whether pulling it across is still allowed. The
        # screen shows the first and offers the second; neither happens on
        # its own.
        "source_drift": drift or [],
        "may_refresh": spr.status in _REFRESHABLE,
        "id": str(spr.id),
        "number": spr.number,
        "status": spr.status,
        "supplier_id": str(spr.supplier_id),
        "supplier_name": supplier.name if supplier else None,
        "price_request_id": str(spr.price_request_id) if spr.price_request_id else None,
        "price_request_number": pr.number if pr else None,
        # Where the lines came from. On a joint request `price_request_id` is
        # NULL and this is the real answer; on a single-source one it is a
        # list of one and says the same thing twice, on purpose, so a caller
        # never has to branch.
        "source_price_requests": sources or [],
        "is_joint": len(sources or []) > 1,
        "requested_by": str(spr.requested_by) if spr.requested_by else None,
        "items": items,
        "notes": spr.notes,
        "supplier_notes": spr.supplier_notes,
        "currency": spr.currency,
        "fx_rate": float(spr.fx_rate) if spr.fx_rate is not None else None,
        "valid_until": spr.valid_until,
        "quoted_lead_days": spr.quoted_lead_days,
        "sent_at": spr.sent_at,
        "quoted_at": spr.quoted_at,
        "applied_at": spr.applied_at,
        # What the whole basket comes to at the quoted prices — the number a
        # comparison is actually made on. Only meaningful once every line has
        # an answer, so it says so rather than quietly summing a partial quote.
        "quoted_total": total_in(spr, items) if quoted and len(quoted) == len(items) else (
            sum(_line_total(i) for i in items) if quoted and not is_mixed(spr, items) else None),
        # Lines priced in more than one currency: the total is turned into the
        # quote's currency (and rupiah) through each line's own rate.
        "mixed_currency": is_mixed(spr, items),
        "quoted_total_idr": total_in(spr, items, "IDR") if quoted and len(quoted) == len(items) else None,
        "lines_quoted": len(quoted),
        "lines_total": len(items),
        "created_at": spr.created_at,
    }


async def _load(spr_id: UUID, db: AsyncSession) -> SupplierPriceRequest:
    spr = await db.get(SupplierPriceRequest, spr_id)
    if not spr:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Supplier price request not found")
    return spr


async def _decorate(db: AsyncSession, rows: list[SupplierPriceRequest]) -> list[dict]:
    sup_ids = {r.supplier_id for r in rows}
    pr_ids: set[UUID] = {r.price_request_id for r in rows if r.price_request_id}
    for r in rows:
        for sid in (r.source_pr_ids or []):
            try:
                pr_ids.add(UUID(str(sid)))
            except (ValueError, TypeError):
                continue
    sups = {s.id: s for s in (await db.scalars(
        select(Supplier).where(Supplier.id.in_(sup_ids)))).all()} if sup_ids else {}
    prs = {p.id: p for p in (await db.scalars(
        select(PriceRequest).where(PriceRequest.id.in_(pr_ids)))).all()} if pr_ids else {}

    from app.services.stock_use import from_stock_for_prs
    stock = await from_stock_for_prs(db, prs.keys())
    out = []
    for r in rows:
        sources = []
        for sid in (r.source_pr_ids or []):
            try:
                pr = prs.get(UUID(str(sid)))
            except (ValueError, TypeError):
                continue
            if pr:
                lines = [i.get("line_no") for i in (r.items or [])
                         if str(i.get("source_pr_id")) == str(sid)]
                sources.append({"id": str(pr.id), "number": pr.number,
                                "status": pr.status, "lines": sorted(
                                    x for x in lines if x is not None)})
        out.append(_out(r, sups.get(r.supplier_id),
                        prs.get(r.price_request_id) if r.price_request_id else None,
                        sources, _source_drift(r, prs, await _is_whole(db, r, prs), stock)))
    return out


def _scope_prs(payload: "CreateIn") -> list[UUID]:
    """Which customer price requests this call is about, in the order given."""
    ids: list[UUID] = []
    if payload.price_request_id:
        ids.append(payload.price_request_id)
    for x in payload.price_request_ids:
        if x not in ids:
            ids.append(x)
    return ids


def _pr_line(pr: PriceRequest, line_no: int) -> dict | None:
    for it in (pr.items or []):
        if int(it.get("line_no") or 0) == int(line_no):
            return it
    return None


def _copy_line(pr: PriceRequest, it: dict, line_no: int) -> dict:
    """A customer PR line, as a line of something we send to an outside
    company: the goods and nothing about who wants them or what they pay."""
    return {
        "line_no": line_no,
        "description": it.get("description"),
        "qty": float(it.get("qty") or 0),
        "uom": it.get("uom"),
        "spec": it.get("spec") or {},
        # Where it came from. This is the whole trick: it survives being split
        # across suppliers and being combined with other jobs, so a quote can
        # be applied back to exactly the right line of the right request.
        "source_pr_id": str(pr.id),
        "source_pr_number": pr.number,
        "source_line_no": it.get("line_no"),
    }


def _norm(name) -> str:
    return " ".join(str(name or "").lower().split())


def _bind(spr: SupplierPriceRequest, prs: dict[UUID, PriceRequest]) -> tuple[list, set]:
    """Which customer line each of this request's lines stands for now.

    A line remembers the number its customer line had when it was copied
    (`source_line_no`). Numbers move — a line deleted off the customer request
    renumbers the rest, an order is rearranged — and a number alone then points
    at a different item: the deal check compared a sprocket with a connecting
    link, and a refresh would have overwritten one with the other. So a line is
    tied to its customer line by number *and* name, then by name alone, and by
    number alone only for a line that was reworded.

    An item the customer request carries on several lines (100 + 30 of the same
    link, split to suit the customer's own system) is one item to the supplier:
    the extra lines ride on the line already asking for it — `extras` — and
    their quantity counts with it.

    Returns, per line, `(pr, origin, extras)` or None, and every customer line
    accounted for."""
    rows = [it if isinstance(it, dict) else {} for it in (spr.items or [])]
    claimed: set[tuple[str, int]] = set()
    bound: list = [None] * len(rows)

    def src(it):
        sid, sno = it.get("source_pr_id"), it.get("source_line_no")
        if not sid or sno is None:
            return None, None
        try:
            return prs.get(UUID(str(sid))), int(sno)
        except (ValueError, TypeError):
            return None, None

    def take(i, pr, o):
        bound[i] = (pr, o)
        claimed.add((str(pr.id), int(o.get("line_no") or 0)))

    for i, it in enumerate(rows):                       # same number, same item
        pr, no = src(it)
        o = _pr_line(pr, no) if pr is not None else None
        if o is not None and _norm(o.get("description")) == _norm(it.get("description")):
            take(i, pr, o)
    for i, it in enumerate(rows):                       # the item, wherever it is now
        pr, no = src(it)
        if pr is None or bound[i] is not None:
            continue
        o = next((x for x in (pr.items or []) if isinstance(x, dict)
                  and _norm(x.get("description")) == _norm(it.get("description"))
                  and (str(pr.id), int(x.get("line_no") or 0)) not in claimed), None)
        if o is not None:
            take(i, pr, o)
    for i, it in enumerate(rows):                       # the same line, reworded
        pr, no = src(it)
        if pr is None or bound[i] is not None:
            continue
        o = _pr_line(pr, no)
        if o is not None and (str(pr.id), int(o.get("line_no") or 0)) not in claimed:
            take(i, pr, o)

    out: list = []
    first_of: dict[tuple[str, str], int] = {}
    for i, b in enumerate(bound):
        if b is None:
            out.append(None)
            continue
        pr, o = b
        first_of.setdefault((str(pr.id), _norm(o.get("description"))), i)
        out.append((pr, o, []))
    for pr in prs.values():                             # the same item, split
        for x in (pr.items or []):
            if not isinstance(x, dict):
                continue
            k = (str(pr.id), int(x.get("line_no") or 0))
            i = first_of.get((str(pr.id), _norm(x.get("description"))))
            if k in claimed or i is None:
                continue
            out[i][2].append(x)
            claimed.add(k)
    return out, claimed


def _wanted_qty(origin: dict, extras: list[dict], pr=None, stock: dict | None = None) -> float:
    """What a supplier is asked for: the customer line (and any split lines
    riding on it), less what purchasing takes from our own stock."""
    want = float(origin.get("qty") or 0) + sum(float(x.get("qty") or 0) for x in extras)
    if pr is not None and stock:
        for x in [origin, *extras]:
            if x.get("line_no") is not None:
                want -= float(stock.get((str(pr.id), int(x["line_no"])), 0.0))
    return round(max(want, 0.0), 4)


def _all_from_stock(pr, it: dict, stock: dict | None) -> bool:
    """Is this customer line wholly covered by our own stock?"""
    if not stock or it.get("line_no") is None:
        return False
    got = float(stock.get((str(pr.id), int(it["line_no"])), 0.0))
    return got > 0 and got + 1e-9 >= float(it.get("qty") or 0)


def _held(spr: SupplierPriceRequest) -> set[tuple[str, int]]:
    """(customer request id, its line number) for every line this holds."""
    return {(str(i.get("source_pr_id")), int(i.get("source_line_no")))
            for i in (spr.items or [])
            if isinstance(i, dict) and i.get("source_pr_id")
            and i.get("source_line_no") is not None}


def _source_ids(spr: SupplierPriceRequest) -> list[str]:
    ids = [str(x) for x in (spr.source_pr_ids or [])]
    if spr.price_request_id and str(spr.price_request_id) not in ids:
        ids.append(str(spr.price_request_id))
    return ids


async def _is_whole(db: AsyncSession, spr: SupplierPriceRequest,
                    prs: dict[UUID, PriceRequest]) -> bool:
    """Was this request the WHOLE of its customer request(s) — every line?

    That is what decides whether a line the customer adds later belongs on it.
    On "ask these suppliers about the job" it does: the vendor was asked about
    the job, and the job grew. On a split — this vendor lines 1–3, another
    vendor the rest — it does not; the new line is nobody's until somebody
    assigns it.

    Recorded when the request is made (`meta.scope`). Requests made before
    that was recorded are inferred, conservatively: it counts as whole only if
    it holds a contiguous run of its customer request's lines from the first,
    with nothing missing below the highest one it holds, AND no other supplier
    request on the same job holds a line this one lacks — which is exactly the
    shape a split leaves behind.
    """
    scope = (spr.meta or {}).get("scope")
    if scope == "whole":
        return True
    if scope in ("assigned", "picked", "standalone"):
        return False
    # ── inferred, for requests that predate the marker ──
    held = _held(spr)
    if not held or spr.price_request_id is None or len(prs) != 1:
        return False
    pr = prs.get(spr.price_request_id)
    if pr is None:
        return False
    top = max(n for _, n in held)
    below = {(str(pr.id), int(it.get("line_no") or 0))
             for it in (pr.items or [])
             if isinstance(it, dict) and 0 < int(it.get("line_no") or 0) <= top}
    if not below <= held:
        return False                      # a gap: some lines were left out
    siblings = (await db.scalars(
        select(SupplierPriceRequest).where(
            SupplierPriceRequest.id != spr.id,
            SupplierPriceRequest.status != "cancelled",
            or_(SupplierPriceRequest.price_request_id == pr.id,
                SupplierPriceRequest.source_pr_ids.contains([str(pr.id)])),
        )
    )).all()
    for sib in siblings:
        if _held(sib) - held:
            return False                  # another vendor has lines we lack
    return True


def _source_drift(spr: SupplierPriceRequest,
                  prs: dict[UUID, PriceRequest],
                  whole: bool = False,
                  stock: dict | None = None) -> list[dict]:
    """Where this request's lines no longer match the ones they were copied
    from. Read-only — it reports, it does not touch anything.

    The copy is taken when the request is built and never refreshed, which is
    right: a supplier has been sent a list and may have priced it, so quietly
    rewriting it under them would be a different question than the one they
    answered. But saying nothing is how the two screens in front of purchasing
    end up disagreeing about the same order with no clue which is current.
    Each line remembers `source_pr_id` + `source_line_no`, so this is a lookup,
    not a guess.
    """
    out: list[dict] = []
    binding, claimed = _bind(spr, prs)
    for it, b in zip(spr.items or [], binding):
        if not isinstance(it, dict):
            continue
        src_id, src_no = it.get("source_pr_id"), it.get("source_line_no")
        if not src_id or src_no is None:
            continue
        try:
            pr = prs.get(UUID(str(src_id)))
        except (ValueError, TypeError):
            continue
        if pr is None:
            continue
        if b is None:
            out.append({"line_no": it.get("line_no"), "change": "source_gone",
                        "description": it.get("description"),
                        "source_number": it.get("source_pr_number")})
            continue
        _pr, origin, extras = b
        fields = []
        for k in ("description", "qty", "uom"):
            if k == "qty":
                was, now = float(it.get(k) or 0), _wanted_qty(origin, extras, _pr, stock)
            else:
                was, now = (it.get(k) or ""), (origin.get(k) or "")
            if was != now:
                fields.append({"field": k, "on_request": was, "on_source": now})
        if fields:
            out.append({"line_no": it.get("line_no"), "change": "differs",
                        "description": it.get("description"),
                        "source_number": it.get("source_pr_number"),
                        "fields": fields})

    # Lines the customer request has gained since this was drawn up. Walking
    # only this request's own lines — which is all the above does — can never
    # see a line that isn't on it, so a customer adding two items produced no
    # warning at all and the two screens disagreed about the count in silence.
    #
    # Only when this request is the WHOLE of its customer request(s). On a
    # split — this vendor given some lines, another vendor the rest — a new
    # line is not this vendor's by default, and reporting it here would be
    # wrong. `whole` is decided by `_is_whole`, which the refresh asks too.
    if whole:
        # What each line really stands for, not the number it remembers: a
        # stale number could otherwise hide a line that is genuinely new.
        held = claimed
        for pr in prs.values():
            if str(pr.id) not in {str(x) for x in _source_ids(spr)}:
                continue
            for it in (pr.items or []):
                if not isinstance(it, dict):
                    continue
                if (str(pr.id), int(it.get("line_no") or 0)) in held:
                    continue
                if _all_from_stock(pr, it, stock):
                    continue            # nothing to buy: it comes from our stock
                out.append({"line_no": None, "change": "added",
                            "source_line_no": it.get("line_no"),
                            "description": it.get("description"),
                            "qty": it.get("qty"), "uom": it.get("uom"),
                            "source_number": pr.number})
    return out


async def _touching(db: AsyncSession, pr_id: UUID) -> list[SupplierPriceRequest]:
    """Every supplier request that draws a line from this price request.

    Matched on `source_pr_ids` rather than the header link, because a request
    covering three jobs has no single header link and a request covering half
    a job is still about this one.
    """
    return list((await db.scalars(
        select(SupplierPriceRequest)
        .where(or_(
            SupplierPriceRequest.price_request_id == pr_id,
            SupplierPriceRequest.source_pr_ids.contains([str(pr_id)]),
        ))
        .order_by(SupplierPriceRequest.created_at.asc())
    )).all())



async def supplier_requests_for_pr(db: AsyncSession, pr_id: UUID) -> list[dict]:
    """The supplier requests raised off one price request, for its own page.

    A price request is the customer's side of a job and these are the vendor
    side, and until now the only way from one to the other was to go and find
    the supplier request by number. This is the list the price request shows
    so the two are one click apart.

    Matched through `_touching`, so a joint request covering three jobs and a
    split one covering half of this job both count — and on a joint one only
    *this* request's lines are counted and priced, because the vendor's total
    for the whole basket says nothing about what this customer's items cost.
    """
    rows = await _touching(db, pr_id)
    if not rows:
        return []
    # Which quote the cost on this request actually came from: applying one
    # stamps its number on every line it priced.
    pr = await db.get(PriceRequest, pr_id)
    used_numbers = {str(i.get("cost_source")) for i in ((pr.items or []) if pr else [])
                    if isinstance(i, dict) and i.get("cost_source")}
    sups = {s.id: s for s in (await db.scalars(
        select(Supplier).where(Supplier.id.in_({r.supplier_id for r in rows}))
    )).all()}
    out = []
    for r in rows:
        items = [dict(i) for i in (r.items or []) if isinstance(i, dict)]
        mine = [i for i in items if str(i.get("source_pr_id") or "") == str(pr_id)]
        # Older requests predate the per-line pointer; if the header points
        # here, every line is this request's.
        if not mine and r.price_request_id == pr_id:
            mine = items
        quoted = [i for i in mine if i.get("quoted_price") is not None]
        sup = sups.get(r.supplier_id)
        out.append({
            "id": str(r.id),
            "number": r.number,
            "status": r.status,
            "supplier_id": str(r.supplier_id),
            "supplier_name": sup.name if sup else None,
            "currency": r.currency or "IDR",
            "fx_rate": float(r.fx_rate) if r.fx_rate is not None else None,
            "sent_at": r.sent_at,
            "quoted_at": r.quoted_at,
            "valid_until": r.valid_until,
            "quoted_lead_days": r.quoted_lead_days,
            "lines": len(mine),
            "lines_quoted": len(quoted),
            # Only this request's lines, and only once every one of them has
            # an answer — a partial sum reads as a cheap quote when it is an
            # incomplete one.
            "quoted_total": (total_in(r, mine)
                             if mine and len(quoted) == len(mine) else None),
            "quoted_total_idr": (total_in(r, mine, "IDR")
                                 if mine and len(quoted) == len(mine) else None),
            "mixed_currency": is_mixed(r, mine),
            "is_joint": len(r.source_pr_ids or []) > 1,
            "used_for_cost": r.number in used_numbers,
            # What purchasing wrote down about the quote — MOQ, what the
            # price leaves out, how long it holds. The director sets the
            # margin on this cost, so these are read at the moment of
            # deciding, not found later by opening each request.
            "notes": (r.notes or "").strip() or None,
            # What the vendor was asked for — CIF or ex-works, the grade, the
            # paperwork — which is what the quoted cost does or doesn't cover.
            "supplier_notes": (r.supplier_notes or "").strip() or None,
            "line_notes": [
                {"line_no": i.get("line_no"), "description": i.get("description"),
                 "note": str(i.get("note")).strip()}
                for i in mine if str(i.get("note") or "").strip()
            ],
        })
    return out


# ─── endpoints ───────────────────────────────────────────────────────────────

@router.post("", status_code=201)
async def create_requests(
    payload: CreateIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Ask suppliers what they charge — for everything, or line by line.

    Three shapes, one endpoint, because they are the same act with different
    line lists:

    * **Ask them all.** `supplier_ids` + a price request: one request each,
      every line. What most jobs are.
    * **Split the job.** `assignments`: this vendor gets these lines, that one
      gets those. Nobody makes the whole basket, so nobody is asked to quote
      for the parts they don't make.
    * **Combine the jobs.** `price_request_ids`: several customer requests in
      one ask, because one vendor is filling all of them in one shipment.

    Every line keeps a pointer home either way, so applying a quote later
    lands on the right line of the right request no matter how it was cut.
    """
    scope_ids = _scope_prs(payload)
    prs: dict[UUID, PriceRequest] = {}
    for pid in scope_ids:
        pr = await db.get(PriceRequest, pid)
        if not pr or pr.is_deleted:
            raise HTTPException(status.HTTP_404_NOT_FOUND,
                                f"Price request {pid} not found")
        prs[pid] = pr

    # "Everything in scope" means everything the customer ordered: a line
    # their PO left out isn't sent to suppliers unless it is picked by name.
    from app.services.ordered_lines import is_ordered, ordered_line_nos
    ordered = {pid: await ordered_line_nos(db, pid) for pid in scope_ids}
    # What purchasing takes from our own stock is not asked of a supplier: a
    # line wholly from stock is left off, one partly from stock asks for the
    # rest (services/stock_use).
    from app.services.stock_use import from_stock_for_prs
    stock = await from_stock_for_prs(db, scope_ids)

    def lines_for(refs: list[LineRef]) -> list[dict]:
        """Resolve line references into copied lines, renumbered 1..n."""
        chosen = refs or [
            LineRef(price_request_id=pid, line_no=int(it.get("line_no") or 0))
            for pid in scope_ids for it in (prs[pid].items or [])
            if is_ordered(it.get("line_no"), ordered[pid])
        ]
        out: list[dict] = []
        for ref in chosen:
            pr = prs.get(ref.price_request_id)
            if pr is None:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"Line {ref.line_no} names price request "
                    f"{ref.price_request_id}, which is not in this request.",
                )
            it = _pr_line(pr, ref.line_no)
            if it is None:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"{pr.number} has no line {ref.line_no}.",
                )
            if _all_from_stock(pr, it, stock):
                continue
            row = _copy_line(pr, it, len(out) + 1)
            row["qty"] = _wanted_qty(it, [], pr, stock)
            took = float(stock.get((str(pr.id), int(it.get("line_no") or 0)), 0.0))
            if took > 0:
                row["from_stock"] = took
            out.append(row)
        return out

    # Work out the (supplier, lines) pairs this call creates.
    plan: list[tuple[UUID, list[dict]]] = []
    if payload.assignments:
        for a in payload.assignments:
            sups = a.suppliers()
            if not sups:
                raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                    "An assignment needs a supplier")
            if not scope_ids:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    "Splitting lines between suppliers needs a price request "
                    "to split.")
            picked = lines_for(a.lines)
            if not picked:
                raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                    "An assignment needs at least one line"
                                    + (" that isn't coming from our stock" if a.lines else ""))
            for sid in sups:
                plan.append((sid, [dict(x) for x in picked]))
    elif payload.supplier_ids:
        if len(set(payload.supplier_ids)) != len(payload.supplier_ids):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "The same supplier is listed twice")
        if scope_ids:
            picked = lines_for(payload.lines)
            if not picked:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Those price requests have no lines to ask about"
                    + (" — everything comes from our stock" if stock else ""))
        else:
            if not payload.items:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    "Add at least one line, or pick a price request")
            picked = [{"line_no": i.line_no, "description": i.description,
                       "qty": float(i.qty or 0), "uom": i.uom, "note": i.note}
                      for i in payload.items]
        for sid in payload.supplier_ids:
            plan.append((sid, [dict(x) for x in picked]))
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Pick at least one supplier")

    # One supplier must not end up with two requests for the same lines from
    # one click — that is a mis-click, not an order.
    seen: set[tuple] = set()
    for sid, items in plan:
        key = (sid, tuple(sorted((i.get("source_pr_id"), i.get("source_line_no"))
                                 for i in items)))
        if key in seen:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "The same supplier is asked the same lines twice")
        seen.add(key)

    scope_kind = ("assigned" if payload.assignments
                  else "standalone" if not scope_ids
                  else "picked" if payload.lines
                  else "whole")
    created: list[SupplierPriceRequest] = []
    for sid, items in plan:
        supplier = await db.get(Supplier, sid)
        if not supplier:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Supplier {sid} not found")
        srcs = sorted({str(i["source_pr_id"]) for i in items if i.get("source_pr_id")})
        spr = SupplierPriceRequest(
            number=await next_supplier_price_request_number(db),
            supplier_id=sid,
            # The single-source shorthand, and NULL the moment it is joint —
            # a request covering three jobs does not belong to one of them.
            price_request_id=(UUID(srcs[0]) if len(srcs) == 1 else None),
            source_pr_ids=srcs,
            requested_by=user.id,
            status="draft",
            items=items,
            notes=payload.notes,
            supplier_notes=(payload.supplier_notes or "").strip() or None,
            currency=payload.currency or "IDR",
            valid_until=payload.valid_until,
            # What this request is the whole OF, recorded rather than guessed
            # later: "whole" means the vendor was asked about the job(s), so a
            # line the customer adds belongs here too; anything else means the
            # vendor was given particular lines and a new one is not theirs.
            meta={"scope": scope_kind},
        )
        db.add(spr)
        # Flushed inside the loop so the next number sees this one — without
        # it, asking three suppliers hands all three the same number and the
        # unique index refuses the second.
        await db.flush()
        created.append(spr)

    await audit_record(db, actor=user, action="create",
                       entity="supplier_price_request", entity_id=created[0].id,
                       after={"numbers": [s.number for s in created],
                              "price_requests": [prs[p].number for p in scope_ids]})
    return await _decorate(db, created)


@router.get("")
async def list_requests(
    status_filter: str | None = Query(None, alias="status"),
    supplier_id: UUID | None = None,
    price_request_id: UUID | None = None,
    open_only: bool = False,
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(get_current_user),
):
    q = select(SupplierPriceRequest).order_by(SupplierPriceRequest.created_at.desc())
    if status_filter:
        q = q.where(SupplierPriceRequest.status == status_filter)
    if supplier_id:
        q = q.where(SupplierPriceRequest.supplier_id == supplier_id)
    if price_request_id:
        # The header link alone misses a joint request, which has none; the
        # line pointers are what say a request is about this job.
        q = q.where(or_(
            SupplierPriceRequest.price_request_id == price_request_id,
            SupplierPriceRequest.source_pr_ids.contains([str(price_request_id)]),
        ))
    if open_only:
        q = q.where(SupplierPriceRequest.status.in_(_OPEN))
    return await _decorate(db, list((await db.scalars(q)).all()))


@router.get("/counts/pending")
async def pending_count(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(get_current_user),
):
    """How many are still out with a supplier — the sidebar badge's number."""
    rows = (await db.scalars(
        select(SupplierPriceRequest.id)
        .where(SupplierPriceRequest.status == "sent")
    )).all()
    return {"pending": len(rows)}


@router.get("/{spr_id}")
async def get_request(
    spr_id: UUID,
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(get_current_user),
):
    spr = await _load(spr_id, db)
    return (await _decorate(db, [spr]))[0]


@router.patch("/{spr_id}")
async def update_request(
    spr_id: UUID,
    payload: UpdateIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fix the list or the covering note, before the supplier has answered."""
    spr = await _load(spr_id, db)
    if spr.status not in _OPEN:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A '{spr.status}' request can't be edited — it already has an answer.",
        )
    data = payload.model_dump(exclude_unset=True)

    if "number" in data:
        new_num = (data["number"] or "").strip()
        if not new_num:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "The request number can't be empty")
        if spr.status != "draft":
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This has already gone to the supplier — renumbering it now "
                "would leave them holding a different document.",
            )
        if new_num != spr.number:
            clash = await db.scalar(
                select(SupplierPriceRequest).where(
                    SupplierPriceRequest.number == new_num,
                    SupplierPriceRequest.id != spr.id,
                )
            )
            if clash:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"'{new_num}' is already used by another request",
                )
            spr.number = new_num

    if "items" in data and data["items"] is not None:
        if not data["items"]:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "A request needs at least one line")
        # Once it has gone out, the vendor is quoting against the list they
        # were sent. Correcting the list underneath them would mean their
        # answer no longer says what it looks like it says.
        if spr.status != "draft":
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This has already gone to the supplier — they are quoting "
                "against the list they were sent.",
            )
        # A request that costs a customer's price request is measured against
        # it: the comparison across vendors, and the "which lines are covered"
        # accounting, both work off `line_no`. So the *wording* of a line is
        # purchasing's to fix — a typo, a missing UOM, a quantity the customer
        # revised — but the set of lines is not theirs to add to or drop from
        # here. That is what would compare two different things.
        old = {int(i.get("line_no")): dict(i) for i in (spr.items or [])}
        # A joint request has no `price_request_id` — the sources live per
        # line — so ask the lines themselves whether they came from anywhere.
        borrowed = bool(spr.price_request_id) or any(
            i.get("source_pr_id") for i in old.values())
        if borrowed:
            now_ = {int(i["line_no"]) for i in data["items"]}
            if set(old) != now_:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "The lines come from the price request this is costing — "
                    "reword them here, but adding or removing one would "
                    "compare two different things.",
                )
        # Merge rather than replace: a line also carries where it came from
        # and, on a draft priced off a vendor's list, what they charge. This
        # call is about the wording, and must not quietly drop the rest.
        items = []
        for i in data["items"]:
            row = old.get(int(i["line_no"]), {})
            row.update({
                "line_no": i["line_no"],
                "description": i["description"],
                "qty": float(i.get("qty") or 0),
                "uom": i.get("uom"),
                "note": i.get("note") if i.get("note") is not None else row.get("note"),
            })
            items.append(row)
        spr.items = items
    for field in ("notes", "valid_until", "currency"):
        if field in data:
            setattr(spr, field, data[field])
    # Editable until the vendor answers (the request is still open): adding
    # "please quote CIF Jakarta" after the list went out is a follow-up
    # message, not a different request.
    if "supplier_notes" in data:
        before = spr.supplier_notes
        spr.supplier_notes = (data["supplier_notes"] or "").strip() or None
        if spr.supplier_notes != before:
            await audit_record(db, actor=user, action="update",
                               entity="supplier_price_request", entity_id=spr.id,
                               before={"supplier_notes": before},
                               after={"supplier_notes": spr.supplier_notes})
    await audit_record(db, actor=user, action="update",
                       entity="supplier_price_request", entity_id=spr.id,
                       after={"number": spr.number, "fields": sorted(data)})
    await db.flush()
    return (await _decorate(db, [spr]))[0]


class RefreshIn(BaseModel):
    # Lines added to the customer request after this one was built. Left
    # unset, it decides for itself: a request holding every line of a single
    # source takes them, a split or joint one does not — somebody chose which
    # lines this vendor gets, and filling the gap back in would quietly undo
    # that choice.
    add_new_lines: bool | None = None


@router.post("/{spr_id}/refresh-from-source")
async def refresh_from_source(
    spr_id: UUID,
    payload: RefreshIn | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Pull the customer request's lines across again, by hand.

    The lines here were copied when this was built and never refreshed since,
    which is the right default: the supplier is holding this list, and
    rewriting it under them would make their answer say something they never
    agreed to. But the customer request does move — a quantity goes up, a line
    is reworded, the customer adds an item — and then two screens describe the
    same order differently with nothing to say which one is current.

    So the drift is reported on the request itself, and this is the button
    that acts on it. What the supplier said is kept: their price is per unit,
    so it still means what it meant when the quantity changes, and the line
    total simply follows. Only what we asked for moves.

    A line whose source has been deleted is left exactly as it is and named in
    the reply — it may be the one thing on this request the vendor priced, and
    throwing it away to tidy up would lose the quote with it.
    """
    spr = await _load(spr_id, db)
    if spr.status not in _REFRESHABLE:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"This request is '{spr.status}' — it was voided, so there is "
            "nothing to bring up to date. Raise a new one for the order.",
        )

    pr_ids: set[UUID] = set()
    if spr.price_request_id:
        pr_ids.add(spr.price_request_id)
    for sid in (spr.source_pr_ids or []):
        try:
            pr_ids.add(UUID(str(sid)))
        except (ValueError, TypeError):
            continue
    prs = {p.id: p for p in (await db.scalars(
        select(PriceRequest).where(PriceRequest.id.in_(pr_ids)))).all()} if pr_ids else {}
    if not prs:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This request wasn't built from a customer price request, so "
            "there is nothing to refresh it from.",
        )

    held = {(str(i.get("source_pr_id")), int(i.get("source_line_no")))
            for i in (spr.items or [])
            if i.get("source_pr_id") and i.get("source_line_no") is not None}
    # Was this request the whole job? Then a line the customer has added
    # belongs on it too. Same answer the drift banner gives, from one helper,
    # so the warning and the button never disagree about what will happen.
    covers_all = await _is_whole(db, spr, prs)
    want_new = (payload.add_new_lines if payload and payload.add_new_lines is not None
                else covers_all)

    from app.services.stock_use import from_stock_for_prs
    stock = await from_stock_for_prs(db, prs.keys())
    updated: list[dict] = []
    orphaned: list[dict] = []
    items: list[dict] = []
    binding, claimed = _bind(spr, prs)
    held = claimed
    for it, b in zip(spr.items or [], binding):
        row = dict(it)
        src_id, src_no = row.get("source_pr_id"), row.get("source_line_no")
        origin = extras = None
        if src_id and src_no is not None:
            try:
                pr = prs.get(UUID(str(src_id)))
            except (ValueError, TypeError):
                pr = None
            if pr is not None:
                if b is None:
                    orphaned.append({"line_no": row.get("line_no"),
                                     "description": row.get("description")})
                else:
                    _pr, origin, extras = b
        if origin is not None:
            fields = []
            for k in ("description", "qty", "uom"):
                if k == "qty":
                    was, now = float(row.get(k) or 0), _wanted_qty(origin, extras, _pr, stock)
                else:
                    was, now = (row.get(k) or ""), (origin.get(k) or "")
                if was != now:
                    fields.append({"field": k, "was": was, "now": now})
                row[k] = now
            row["spec"] = origin.get("spec") or {}
            # Tied to the line it really stands for, from now on.
            row["source_line_no"] = origin.get("line_no")
            if fields:
                updated.append({"line_no": row.get("line_no"),
                                "description": row.get("description"),
                                "fields": fields})
        items.append(row)

    added: list[dict] = []
    if want_new:
        from app.services.ordered_lines import is_ordered, ordered_line_nos
        next_no = max([int(i.get("line_no") or 0) for i in items] or [0]) + 1
        for pr in prs.values():
            ordered = await ordered_line_nos(db, pr.id)
            for it in (pr.items or []):
                key = (str(pr.id), int(it.get("line_no") or 0))
                if key in held:
                    continue
                # Not on the customer's PO: not added to a supplier's request.
                if not is_ordered(it.get("line_no"), ordered):
                    continue
                if _all_from_stock(pr, it, stock):
                    continue            # it comes from our stock
                row = _copy_line(pr, it, next_no)
                row["qty"] = _wanted_qty(it, [], pr, stock)
                items.append(row)
                added.append({"line_no": next_no,
                              "description": row.get("description"),
                              "source_number": pr.number})
                next_no += 1

    if not (updated or added):
        return {"ok": True, "changed": False,
                "detail": "Already matches the customer request.",
                "updated": [], "added": [], "orphaned": orphaned,
                "request": (await _decorate(db, [spr]))[0]}

    spr.items = items
    # A closed request that has just gained lines the vendor never saw cannot
    # stay closed: nothing could be quoted against it (a closed request
    # refuses a quote) and the new lines would sit unpriced for good. It
    # reopens as "quoted" when the vendor had already answered something —
    # their prices still stand, per unit — or as a draft ready to send when
    # they had not. A refresh that only reworded lines on a closed request
    # still reopens it, because what we are asking them has changed.
    reopened_from = None
    if spr.status == "closed":
        reopened_from = spr.status
        any_quoted = any(i.get("quoted_price") is not None for i in items)
        spr.status = "quoted" if any_quoted else "draft"
    note = ("[system] Refreshed from "
            + ", ".join(sorted({p.number for p in prs.values()}))
            + f" by {user.full_name}: {len(updated)} line(s) updated"
            + (f", {len(added)} added" if added else "")
            + (f", {len(orphaned)} with no source left" if orphaned else "") + "."
            + (f" Reopened from '{reopened_from}' — {len(added)} new line(s) "
               "need the supplier's price." if reopened_from and added
               else f" Reopened from '{reopened_from}'." if reopened_from else ""))
    spr.notes = f"{(spr.notes or '').rstrip()}\n{note}".strip()
    await db.flush()
    await audit_record(
        db, actor=user, action="refresh_from_source",
        entity="supplier_price_request", entity_id=spr.id,
        after={"updated": len(updated), "added": len(added),
               "orphaned": len(orphaned)},
    )
    return {"ok": True, "changed": True,
            "updated": updated, "added": added, "orphaned": orphaned,
            "reopened_from": reopened_from,
            "request": (await _decorate(db, [spr]))[0]}


@router.post("/{spr_id}/send")
async def mark_sent(
    spr_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Mark it as out with the supplier.

    The sending itself is still email or WhatsApp — this records that it went
    and when, so a request nobody has chased is visible as one.
    """
    spr = await _load(spr_id, db)
    if spr.status != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Already '{spr.status}'.")
    spr.status = "sent"
    spr.sent_at = datetime.now(UTC)
    await audit_record(db, actor=user, action="send",
                       entity="supplier_price_request", entity_id=spr.id,
                       after={"number": spr.number})
    await db.flush()
    return (await _decorate(db, [spr]))[0]


@router.post("/{spr_id}/quote")
async def record_quote(
    spr_id: UUID,
    payload: QuoteIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Write down what the supplier came back with.

    Callable more than once: a vendor who revises their price mid-negotiation
    is normal, and the last word is the one that counts. Callable on a draft
    too — a price read off a current price list never needed sending.
    """
    spr = await _load(spr_id, db)
    if spr.status in ("closed", "cancelled"):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"A '{spr.status}' request can't take a new quote.")
    quoted = {q.line_no: q for q in payload.items}
    items = [dict(it) for it in (spr.items or [])]
    for it in items:
        q = quoted.get(it.get("line_no"))
        if q is None:
            continue
        qty = float(it.get("qty") or 0)
        it["quoted_price"] = _to_unit(q.quoted_price, q.basis, qty)
        it["quoted_basis"] = q.basis or "unit"
        if q.lead_days is not None:
            it["lead_days"] = q.lead_days
        if q.note is not None:
            it["note"] = q.note
    spr.items = items
    if payload.currency:
        was = (spr.currency or "IDR").upper()
        spr.currency = payload.currency.strip().upper()[:8]
        # A rate belongs to the currency it was typed for. A quote revised
        # from rupiah to yuan without a new rate would otherwise keep the 1
        # that rupiah implies — and 1 is a rate `apply` accepts, so 1,800 CNY
        # would land as Rp 1,800 with nothing anywhere saying so. Dropping it
        # makes `apply` ask for the rate instead of inventing one.
        if spr.currency != was and payload.fx_rate is None:
            spr.fx_rate = None
    if payload.fx_rate is not None:
        rate = float(payload.fx_rate)
        if rate <= 0:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "A rate is how many rupiah one unit costs — a positive number.")
        spr.fx_rate = rate
    # Rupiah is its own rate, so nobody is asked to type 1.
    if (spr.currency or "IDR").upper() == "IDR":
        spr.fx_rate = 1
    # A line's own currency, now that the quote's is settled. The same as the
    # quote's and no rate of its own: it simply follows the quote.
    head = (spr.currency or "IDR").upper()
    for it in items:
        q = quoted.get(it.get("line_no"))
        if q is None or q.currency is None:
            continue
        cur = q.currency.strip().upper()[:8] or head
        if cur == head and q.fx_rate is None:
            it.pop("currency", None); it.pop("fx_rate", None)
            continue
        if q.fx_rate is not None and float(q.fx_rate) <= 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Line {it.get('line_no')}: a rate is how many rupiah one "
                                f"{cur} costs — a positive number.")
        it["currency"] = cur
        it["fx_rate"] = 1.0 if cur == "IDR" else (float(q.fx_rate) if q.fx_rate is not None else None)
    spr.items = items
    if payload.quoted_lead_days is not None:
        spr.quoted_lead_days = payload.quoted_lead_days
    if payload.valid_until is not None:
        spr.valid_until = payload.valid_until
    if payload.notes:
        spr.notes = ((spr.notes or "") + f"\n[quote] {payload.notes}").strip()
    spr.status = "quoted"
    spr.quoted_at = datetime.now(UTC)
    await audit_record(db, actor=user, action="quote",
                       entity="supplier_price_request", entity_id=spr.id,
                       after={"number": spr.number,
                              "lines": len(quoted)})
    await db.flush()
    return (await _decorate(db, [spr]))[0]


def _mark_cost_currency(it: dict, currency: str, rate: float | None, quoted) -> None:
    """A cost applied from a foreign quote keeps the quote's figure and rate
    beside its rupiah cost, so the price request reads — and is edited — in
    the vendor's money (¥10 × 2.250), not as a rupiah number to convert back
    by hand. A rupiah quote leaves a plain rupiah cost."""
    cur = (currency or "IDR").upper()
    if cur == "IDR" or quoted is None or not rate:
        for k in ("cost_currency", "cost_fx_rate", "cost_original"):
            it.pop(k, None)
        return
    it["cost_currency"] = cur
    it["cost_fx_rate"] = float(rate)
    it["cost_original"] = round(float(quoted), 6)


@router.post("/{spr_id}/apply")
async def apply_to_price_request(
    spr_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Make this supplier's quote the cost on the lines it was asked about.

    This is why the record exists. The cost that reaches the director now has
    a document behind it — this supplier, this price, this date — instead of
    being a number somebody remembered, and the quotes that lost are still on
    file next to it.

    It applies **per line**, which is what makes the two hard cases work. A
    request split between two vendors writes each vendor's half onto its own
    lines. A request covering three jobs writes onto all three. And a customer
    price request only goes to the director once *every* one of its lines has
    a cost — a half-costed job reaching a decision is how a margin gets set on
    a number nobody has.

    Applying again supersedes: a better price arriving late is good news.
    """
    spr = await _load(spr_id, db)
    if not spr.source_pr_ids and not spr.price_request_id:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This request isn't costing anything — it has no price request "
            "behind it.",
        )
    if spr.status != "quoted":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Record the supplier's quote first.")

    priced = [i for i in (spr.items or []) if i.get("quoted_price") is not None]
    if not priced:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "This quote has no prices on it yet.")

    # The price request is kept in rupiah, so a foreign quote is converted
    # on the way in — and refused if nobody has said at what rate. Applying
    # 1,800 CNY as Rp 1,800 is the kind of wrong that looks like a typo,
    # survives review, and sets a margin on a number that never existed.
    # Each line in its own currency, when it has one (`line_money`).
    no_rate = [(i.get("line_no"), line_money(spr, i)[0]) for i in priced
               if line_money(spr, i)[1] is None]
    if no_rate:
        curs = sorted({c for _, c in no_rate})
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{spr.number}: line {', '.join(str(n) for n, _ in no_rate)} is quoted in "
            f"{'/'.join(curs)} with no exchange rate. Say how many rupiah one "
            f"{curs[0]} costs, then apply it — otherwise the cost lands as "
            "though the supplier had quoted rupiah.")

    supplier = await db.get(Supplier, spr.supplier_id)
    results: list[dict] = []
    touched_total = 0

    # Group the priced lines by the request they came from, and write each
    # group home.
    by_pr: dict[str, list[dict]] = {}
    for i in priced:
        src = i.get("source_pr_id") or (str(spr.price_request_id)
                                        if spr.price_request_id else None)
        if src:
            by_pr.setdefault(str(src), []).append(i)
    if not by_pr:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "These lines don't point back at a price request.")

    for pr_id_str, lines in by_pr.items():
        pr = await db.get(PriceRequest, UUID(pr_id_str))
        if not pr or pr.is_deleted:
            results.append({"price_request_id": pr_id_str,
                            "skipped": "price request no longer exists"})
            continue
        key = lambda i: int(i.get("source_line_no") or i.get("line_no") or 0)
        money_by = {key(i): line_money(spr, i) for i in lines}
        want = {key(i): round(float(i["quoted_price"]) * money_by[key(i)][1], 2) for i in lines}
        # ...and the figure as quoted, so the line reads in the vendor's money.
        orig = {key(i): float(i["quoted_price"]) for i in lines}

        # A request the director has already settled does not take a new cost
        # quietly. The margin was approved against the old one, so moving it
        # underneath changes a decision without telling the person who made
        # it — and this used to be a silent skip, which is the same problem
        # from the other side: purchasing rings three vendors, presses Apply,
        # and nothing at all happens.
        #
        # So it goes where purchasing's own "propose a cost revision" button
        # already sends it: the director's queue, with the quote named on it.
        if pr.status not in ("pending_purchasing", "pending_director"):
            from app.api.v1.endpoints.price_requests import (
                _pending_revision, file_revision,
            )
            if pr.status in ("draft", "rejected"):
                results.append({"price_request_id": pr_id_str,
                                "price_request_number": pr.number,
                                "skipped": f"status is '{pr.status}'"})
                continue
            if _pending_revision(pr):
                results.append({
                    "price_request_id": pr_id_str,
                    "price_request_number": pr.number,
                    "skipped": "a revision is already waiting for the director",
                })
                continue
            proposed = [dict(it) for it in (pr.items or [])]
            touched = 0
            for it in proposed:
                price = want.get(int(it.get("line_no") or 0))
                if price is None:
                    continue
                it["cost_price"] = price
                it["cost_basis"] = "unit"
                it["cost_source"] = spr.number
                it.pop("cost_from_stock", None)
                _mark_cost_currency(it, *money_by[int(it.get("line_no") or 0)], orig.get(int(it.get("line_no") or 0)))
                it["cost_supplier"] = supplier.name if supplier else None
                touched += 1
            if not touched:
                results.append({"price_request_id": pr_id_str,
                                "price_request_number": pr.number,
                                "skipped": "no matching lines"})
                continue
            n, req_id = await file_revision(
                db, pr, kind="cost", proposed=proposed,
                reason=(f"Cost from {spr.number}"
                        + (f" ({supplier.name})" if supplier else "")),
                notes=None, actor=user,
            )
            touched_total += touched
            await audit_record(
                db, actor=user, action="apply_quote_queued",
                entity="price_request", entity_id=pr.id,
                after={"from": spr.number, "lines": touched, "revision": n,
                       "supplier": supplier.name if supplier else None,
                       "pr_status": pr.status},
            )
            results.append({
                "price_request_id": pr_id_str,
                "price_request_number": pr.number,
                "applied_lines": touched,
                "queued_revision": n,
                "approval_request_id": str(req_id),
                "detail": (f"{pr.number} is already {pr.status} — the cost is "
                           "waiting for the director as revision "
                           f"{n}, not written straight onto it."),
            })
            continue

        items = [dict(it) for it in (pr.items or [])]
        touched = 0
        for it in items:
            price = want.get(int(it.get("line_no") or 0))
            if price is None:
                continue
            it["cost_price"] = price
            it["cost_basis"] = "unit"
            # Where this number came from, on the line itself — the PR page
            # reads its lines, not this table. On a split job the lines
            # legitimately name different suppliers, which is the point.
            it["cost_source"] = spr.number
            it.pop("cost_from_stock", None)
            _mark_cost_currency(it, *money_by[int(it.get("line_no") or 0)], orig.get(int(it.get("line_no") or 0)))
            it["cost_supplier"] = supplier.name if supplier else None
            touched += 1
        pr.items = items
        pr.priced_by = user.id
        pr.priced_at = datetime.now(UTC)
        part = (f" — lines {', '.join(str(k) for k in sorted(want))}"
                if len(want) < len(items) else "")
        pr.notes = ((pr.notes or "")
                    + f"\n[purchasing] Cost from {spr.number}"
                    + (f" ({supplier.name})" if supplier else "")
                    + part).strip()

        # Only a fully-costed request goes up. A split job waits for the other
        # supplier's half rather than reaching the director half-priced.
        missing = [int(it.get("line_no") or 0) for it in items
                   if it.get("cost_price") in (None, "")]
        pr.status = "pending_purchasing" if missing else "pending_director"
        touched_total += touched
        results.append({
            "price_request_id": str(pr.id),
            "price_request_number": pr.number,
            "applied_lines": touched,
            "status": pr.status,
            "lines_still_uncosted": missing,
        })
        # The new cost reaches the quotation's estimate (never its price).
        from app.services.quotation_sync import sync_from_price_request
        await db.flush()
        await sync_from_price_request(db, pr, None)
        await audit_record(db, actor=user, action="apply_quote",
                           entity="price_request", entity_id=pr.id,
                           after={"from": spr.number, "lines": touched,
                                  "supplier": supplier.name if supplier else None,
                                  "still_uncosted": missing})

    # Nothing landed anywhere: that is a refusal, not a success with an empty
    # report. It is the single-request case that used to 409 — an approved
    # price request being re-costed underneath the director — and it has to
    # keep saying so. When *some* of a joint request applied, it is a partial
    # success and the per-request results carry the skips.
    if touched_total == 0:
        why = "; ".join(
            f"{r.get('price_request_number') or r['price_request_id']}: "
            f"{r.get('skipped')}" for r in results if r.get("skipped"))
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Nothing to cost — {why}" if why else "Nothing to cost.",
        )

    # Only one quote per *line* is the live cost — but two suppliers each
    # covering half a job are both live. So the mark is cleared only from
    # requests whose lines this one actually overlaps.
    mine = {(str(i.get("source_pr_id")), i.get("source_line_no")) for i in priced}
    siblings = (await db.scalars(
        select(SupplierPriceRequest).where(
            SupplierPriceRequest.id != spr.id,
            SupplierPriceRequest.applied_at.is_not(None),
        )
    )).all()
    for other in siblings:
        if any((str(i.get("source_pr_id")), i.get("source_line_no")) in mine
               for i in (other.items or [])):
            other.applied_at = None
    spr.applied_at = datetime.now(UTC)
    spr.status = "closed"

    await db.flush()
    first = results[0] if results else {}
    return {
        "applied_lines": touched_total,
        "price_requests": results,
        # Kept flat for the single-request case every existing caller reads.
        "price_request_status": first.get("status"),
        "price_request_number": first.get("price_request_number"),
        "supplier_price_request": (await _decorate(db, [spr]))[0],
    }


@router.post("/{spr_id}/close")
async def close_request(
    spr_id: UUID,
    payload: CloseIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """File it away: they never answered, or somebody else won the job."""
    spr = await _load(spr_id, db)
    # Closing something already closed is a no-op on the status but the reason
    # is still worth having: the usual case is a quote that `apply` closed
    # being annotated afterwards with why a different one won.
    spr.status = "closed"
    if payload.reason:
        spr.notes = ((spr.notes or "") + f"\n[closed] {payload.reason}").strip()
    await audit_record(db, actor=user, action="close",
                       entity="supplier_price_request", entity_id=spr.id,
                       after={"number": spr.number, "reason": payload.reason})
    await db.flush()
    return (await _decorate(db, [spr]))[0]


@router.patch("/{spr_id}/currency")
async def change_currency(
    spr_id: UUID,
    payload: CurrencyIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Correct what the supplier quoted in — at any point, closed included.

    Everything else on an answered request is frozen, and rightly: the vendor
    is holding the list they were sent. The currency is different. It is not
    a decision anybody made, it is a fact about a document that was read off
    it, and the way it goes wrong is quiet — a quote in CNY typed as though
    it were rupiah looks like a bargain, applies at face value, and sets a
    margin on a number that never existed. That mistake is usually noticed
    *after* the quote has been applied, which under the old rules was exactly
    when it stopped being fixable.

    So the label can always be corrected. What makes this worth doing rather
    than cosmetic is the second half: if this quote is the live cost on a
    price request, the cost is recomputed at the new rate in the same call.
    Correcting the currency and leaving the money is not a correction — it is
    the same wrong number with a more convincing label on it.

    Which is also why it refuses when it cannot finish. If a price request
    this quote costed has already gone past the point of being re-costed, the
    change is rejected whole rather than applied to the parts that are still
    reachable: half a correction across two jobs is worse than none, because
    nothing on the screen would say which half.
    """
    spr = await _load(spr_id, db)
    currency = (payload.currency or "").strip().upper()[:8]
    if not currency:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Say which currency they quoted in.")
    rate = float(payload.fx_rate) if payload.fx_rate is not None else None
    if currency == "IDR":
        # Rupiah is its own rate. Nobody is asked to type 1, and a rate typed
        # anyway is ignored rather than silently scaling rupiah by it.
        rate = 1.0
    elif rate is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Say how many rupiah one {currency} costs — without a rate the "
            "cost lands as though the supplier had quoted rupiah.")
    elif rate <= 0:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "A rate is how many rupiah one unit costs — a positive number.")

    before = {"currency": spr.currency,
              "fx_rate": float(spr.fx_rate) if spr.fx_rate is not None else None}
    if before["currency"] == currency and before["fx_rate"] == rate:
        return (await _decorate(db, [spr]))[0]

    # ── the money that already went out on the old rate ──────────────────
    recosted: list[dict] = []
    if spr.applied_at is not None:
        # Only the lines that follow the quote's currency: a line priced in its
        # own currency keeps its own rate.
        priced = [i for i in (spr.items or []) if i.get("quoted_price") is not None
                  and not i.get("currency")]
        by_pr: dict[str, list[dict]] = {}
        for i in priced:
            src = i.get("source_pr_id") or (str(spr.price_request_id)
                                            if spr.price_request_id else None)
            if src:
                by_pr.setdefault(str(src), []).append(i)

        # Look before writing anything: a refusal has to leave the record
        # exactly as it found it.
        blocked: list[str] = []
        targets: list[tuple] = []
        for pr_id_str, lines in by_pr.items():
            pr = await db.get(PriceRequest, UUID(pr_id_str))
            if not pr or pr.is_deleted:
                continue
            if pr.status not in ("pending_purchasing", "pending_director"):
                blocked.append(f"{pr.number} is '{pr.status}'")
                continue
            targets.append((pr, lines))
        if blocked:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"This quote is the cost on {'; '.join(blocked)}, which has "
                "moved past re-costing. Changing the currency here would "
                "leave that cost at the old rate, so it is refused rather "
                "than half-done — correct it on the price request itself.",
            )

        for pr, lines in targets:
            want = {int(i.get("source_line_no") or i.get("line_no") or 0):
                    round(float(i["quoted_price"]) * rate, 2) for i in lines}
            orig = {int(i.get("source_line_no") or i.get("line_no") or 0):
                    float(i["quoted_price"]) for i in lines}
            items = [dict(it) for it in (pr.items or [])]
            touched = 0
            for it in items:
                price = want.get(int(it.get("line_no") or 0))
                if price is None:
                    continue
                it["cost_price"] = price
                it["cost_basis"] = "unit"
                it["cost_source"] = spr.number
                it.pop("cost_from_stock", None)
                _mark_cost_currency(it, currency, rate, orig.get(int(it.get("line_no") or 0)))
                touched += 1
            pr.items = items
            pr.notes = ((pr.notes or "")
                        + f"\n[purchasing] {spr.number} was quoted in "
                        + f"{currency}, not {before['currency'] or 'IDR'} — "
                        + f"cost recomputed at {rate:g}").strip()
            from app.services.quotation_sync import sync_from_price_request
            await db.flush()
            await sync_from_price_request(db, pr, None)
            recosted.append({"price_request_id": str(pr.id),
                             "price_request_number": pr.number,
                             "recosted_lines": touched})
            await audit_record(db, actor=user, action="recost",
                               entity="price_request", entity_id=pr.id,
                               before={"currency": before["currency"],
                                       "fx_rate": str(before["fx_rate"])},
                               after={"from": spr.number, "currency": currency,
                                      "fx_rate": str(rate), "lines": touched})

    spr.currency = currency
    spr.fx_rate = rate
    spr.notes = ((spr.notes or "")
                 + f"\n[currency] {before['currency'] or 'IDR'} → {currency}"
                 + (f" at {rate:g}" if currency != "IDR" else "")).strip()
    await audit_record(db, actor=user, action="change_currency",
                       entity="supplier_price_request", entity_id=spr.id,
                       before={k: str(v) for k, v in before.items()},
                       after={"currency": currency, "fx_rate": str(rate),
                              "recosted": len(recosted)})
    await db.flush()
    out = (await _decorate(db, [spr]))[0]
    out["recosted"] = recosted
    return out


async def _undo_on_price_requests(db: AsyncSession, spr, user: User, reason: str | None,
                                  spr_lines: list[dict] | None = None) -> tuple[list, list]:
    """What a quote (or some of its lines) leaves on the price requests it
    costed, undone. Returns (unlinked, withdrawn).

    Lines whose cost came from it lose the link — the supplier and the quoted
    currency — and keep their figure until the right quote is applied or the
    director re-costs them; the request is noted to say so. A cost revision
    the quote queued for the director is withdrawn: it proposed a price that
    is no longer on offer. `spr_lines` limits it to those quote lines (removed
    ones); None means the whole quote.
    """
    from app.models.approval import ApprovalRequest, ApprovalStatus

    supplier = await db.get(Supplier, spr.supplier_id)
    why = (reason or "").strip()
    only: set | None = None
    if spr_lines is not None:
        only = set()
        for ln in spr_lines:
            src = ln.get("source_pr_id") or (str(spr.price_request_id) if spr.price_request_id else None)
            if src:
                only.add((str(src), int(ln.get("source_line_no") or ln.get("line_no") or 0)))
    pr_ids = {str(x) for x in (spr.source_pr_ids or [])}
    if spr.price_request_id:
        pr_ids.add(str(spr.price_request_id))
    unlinked: list[dict] = []
    withdrawn: list[dict] = []
    for pid in pr_ids:
        pr = await db.get(PriceRequest, UUID(pid))
        if not pr:
            continue
        items = [dict(it) for it in (pr.items or [])]
        lines = []
        for it in items:
            n = int(it.get("line_no") or 0)
            if it.get("cost_source") == spr.number and (only is None or (pid, n) in only):
                for k in ("cost_source", "cost_supplier", "cost_currency",
                          "cost_fx_rate", "cost_original"):
                    it.pop(k, None)
                lines.append(n)
        revs = [dict(r) for r in (pr.revisions or [])]
        pulled = False
        for r in revs:
            if r.get("status") != "pending" or not (r.get("reason") or "").startswith(f"Cost from {spr.number}"):
                continue
            r["status"] = "withdrawn"
            r["decided_at"] = datetime.now(UTC).isoformat()
            r["decision_notes"] = f"{spr.number} changed: " + ("deleted" if only is None else "lines removed")
            # Its card in the director's approvals: by the id it kept, else by
            # the request and revision number it was filed for.
            req = (await db.get(ApprovalRequest, UUID(r["approval_request_id"]))
                   if r.get("approval_request_id") else None)
            if req is None:
                for cand in (await db.scalars(select(ApprovalRequest).where(
                        ApprovalRequest.target_type == "price_request_revision",
                        ApprovalRequest.target_id == pr.id,
                        ApprovalRequest.status == ApprovalStatus.PENDING.value))).all():
                    if int((cand.payload or {}).get("revision_n") or 0) == int(r.get("n") or 0):
                        req = cand
                        break
            if req and req.status == ApprovalStatus.PENDING.value:
                req.status = ApprovalStatus.REJECTED.value
                req.decided_by = user.id
                req.decided_at = datetime.now(UTC)
                req.decision_notes = f"Withdrawn: {r['decision_notes']}"
            withdrawn.append({"price_request": pr.number, "revision": r.get("n")})
            pulled = True
        if lines or pulled:
            pr.items = items
            pr.revisions = revs
            what = "was deleted" if only is None else "had lines removed — the supplier can't supply them"
            pr.notes = ((pr.notes or "") + f"\n[director] {spr.number}"
                        + (f" ({supplier.name})" if supplier else "") + f" {what}"
                        + (f": {why}" if why else "")
                        + (f" — line {', '.join(map(str, lines))} took its cost from it; "
                           "apply the right quote or re-cost it" if lines else "")
                        + (" — the cost revision it sent was withdrawn; apply it again for "
                           "what is still on offer" if pulled else "")).strip()
            if lines:
                unlinked.append({"price_request": pr.number, "lines": lines})
    return unlinked, withdrawn


@router.delete("/{spr_id}")
async def delete_request(
    spr_id: UUID,
    reason: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Throw away a request raised by mistake.

    A draft, by whoever can open it. One already sent, quoted, applied or
    closed only by the director — a quote applied with the wrong supplier or
    price is the case: it has to go, so the right one can be applied. What it
    left on the price requests is undone (`_undo_on_price_requests`), and the
    audit log keeps the whole request.
    """
    spr = await _load(spr_id, db)
    if spr.status != "draft" and Role(user.role) != Role.DIRECTOR:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A '{spr.status}' request is part of the record — only the director "
            "can delete it. Close it instead.",
        )
    supplier = await db.get(Supplier, spr.supplier_id)
    unlinked, withdrawn = ([], [])
    if spr.status != "draft":
        unlinked, withdrawn = await _undo_on_price_requests(db, spr, user, reason)
    await audit_record(db, actor=user, action="delete",
                       entity="supplier_price_request", entity_id=spr.id,
                       before={"number": spr.number, "status": spr.status,
                               "supplier": supplier.name if supplier else None,
                               "currency": spr.currency,
                               "fx_rate": str(spr.fx_rate) if spr.fx_rate is not None else None,
                               "items": spr.items},
                       after={"reason": (reason or "").strip() or None,
                              "unlinked": unlinked, "withdrawn": withdrawn})
    was_draft = spr.status == "draft"
    await db.delete(spr)
    await db.flush()
    if was_draft:
        from fastapi import Response
        return Response(status_code=204)
    return {"deleted": spr.number, "unlinked": unlinked, "withdrawn": withdrawn}


class RemoveLinesIn(BaseModel):
    line_nos: list[int]
    reason: str | None = None


@router.post("/{spr_id}/remove-lines")
async def remove_lines(
    spr_id: UUID,
    payload: RemoveLinesIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Take lines off a request the supplier turned out not to supply —
    after it was quoted, applied, even closed. The director's.

    The rest of the quote stands. What the removed lines left on the price
    requests is undone the same way a deleted quote's is: their costs lose
    the link and are noted for re-costing, and a revision the quote queued is
    withdrawn (apply the quote again for what is still on offer). Removing
    every line is deleting the request — use Delete for that.
    """
    spr = await _load(spr_id, db)
    if spr.status != "draft" and Role(user.role) != Role.DIRECTOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only the director can take lines off a request already sent")
    want = {int(n) for n in payload.line_nos}
    if not want:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pick the lines to remove")
    items = [dict(i) for i in (spr.items or [])]
    gone = [i for i in items if int(i.get("line_no") or 0) in want]
    if len(gone) != len(want):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "This request has no such line — refresh and try again")
    keep = [i for i in items if int(i.get("line_no") or 0) not in want]
    if not keep:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "That would remove every line — delete the request instead")
    unlinked, withdrawn = ([], [])
    if spr.status != "draft":
        unlinked, withdrawn = await _undo_on_price_requests(db, spr, user, payload.reason, gone)
    spr.items = keep
    # The jobs it still asks about, now that some lines are gone.
    srcs = {str(i["source_pr_id"]) for i in keep if i.get("source_pr_id")}
    if spr.source_pr_ids:
        spr.source_pr_ids = sorted(srcs) or ([str(spr.price_request_id)] if spr.price_request_id else [])
    why = (payload.reason or "").strip()
    spr.notes = ((spr.notes or "") + f"\n[director] removed "
                 + "; ".join(f"#{i.get('line_no')} {i.get('description')}" for i in gone)
                 + (f" — {why}" if why else "")).strip()
    await audit_record(db, actor=user, action="remove_lines",
                       entity="supplier_price_request", entity_id=spr.id,
                       before={"lines": gone},
                       after={"reason": why or None, "unlinked": unlinked, "withdrawn": withdrawn})
    await db.flush()
    out = (await _decorate(db, [spr]))[0]
    out["unlinked"] = unlinked
    out["withdrawn"] = withdrawn
    return out


@router.get("/for-price-request/{pr_id}/compare")
async def compare_for_price_request(
    pr_id: UUID,
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(get_current_user),
):
    """Every vendor asked about one job, side by side.

    Ordered cheapest complete quote first, then the ones still outstanding —
    which is the order the decision is made in. Finds requests by their
    *lines*, not by the header link, so a vendor asked about half the job and
    a vendor asked about it inside a combined order both show up here.
    """
    pr = await db.get(PriceRequest, pr_id)
    if not pr or pr.is_deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Price request not found")
    rows = await _touching(db, pr_id)
    out = await _decorate(db, rows)

    def key(r: dict):
        complete = r["lines_quoted"] == r["lines_total"] and r["lines_total"] > 0
        return (0 if complete else 1, r["quoted_total"] if complete else 0)

    out.sort(key=key)
    return {"price_request_number": pr.number, "price_request_status": pr.status,
            "requests": out}


@router.get("/for-price-request/{pr_id}/coverage")
async def coverage_for_price_request(
    pr_id: UUID,
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(get_current_user),
):
    """Line by line: who has been asked, who answered, what it cost.

    The question purchasing actually has in front of a split job — *which
    lines still have nobody on them* — and the reason the customer request
    does not go to the director until the answer is "none".
    """
    pr = await db.get(PriceRequest, pr_id)
    if not pr or pr.is_deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Price request not found")
    rows = await _touching(db, pr_id)
    sups = {s.id: s for s in (await db.scalars(
        select(Supplier).where(
            Supplier.id.in_({r.supplier_id for r in rows}))))} if rows else {}

    from app.services.stock_use import from_stock_for_pr
    # Sales is not told what we have on the shelf.
    stock = {} if Role(_u.role) == Role.SALES else await from_stock_for_pr(db, pr.id)
    lines = []
    for it in (pr.items or []):
        no = int(it.get("line_no") or 0)
        asked = []
        for r in rows:
            for i in (r.items or []):
                if str(i.get("source_pr_id")) != str(pr_id):
                    continue
                if int(i.get("source_line_no") or 0) != no:
                    continue
                sup = sups.get(r.supplier_id)
                asked.append({
                    "supplier_price_request_id": str(r.id),
                    "number": r.number,
                    "status": r.status,
                    "supplier_id": str(r.supplier_id),
                    "supplier_name": sup.name if sup else None,
                    "quoted_price": i.get("quoted_price"),
                    # In the line's own currency (or the quote's), and in
                    # rupiah, so vendors quoting in different money compare.
                    "currency": line_money(r, i)[0],
                    "quoted_price_idr": (round(float(i["quoted_price"]) * line_money(r, i)[1], 2)
                                         if i.get("quoted_price") is not None and line_money(r, i)[1]
                                         else None),
                    "lead_days": i.get("lead_days"),
                    "is_applied": r.applied_at is not None,
                })
        lines.append({
            "line_no": no,
            "description": it.get("description"),
            "qty": it.get("qty"),
            "uom": it.get("uom"),
            "cost_price": it.get("cost_price"),
            "cost_source": it.get("cost_source"),
            "cost_supplier": it.get("cost_supplier"),
            # Taken from our own stock — not asked of anybody.
            "from_stock": round(stock.get(no, 0.0), 4),
            "asked": asked,
            "is_asked": bool(asked),
            "is_quoted": any(a["quoted_price"] is not None for a in asked),
            "is_costed": it.get("cost_price") not in (None, ""),
        })

    return {
        "price_request_id": str(pr.id),
        "price_request_number": pr.number,
        "price_request_status": pr.status,
        "lines": lines,
        "lines_total": len(lines),
        "lines_asked": sum(1 for x in lines if x["is_asked"]),
        "lines_costed": sum(1 for x in lines if x["is_costed"]),
        "uncovered": [x["line_no"] for x in lines if not x["is_costed"]],
        # The whole point in one field: can this go to the director yet.
        "fully_costed": all(x["is_costed"] for x in lines) and bool(lines),
    }
