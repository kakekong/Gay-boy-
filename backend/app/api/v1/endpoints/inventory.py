"""Inventory endpoints.

Everyone can VIEW stock (so sales can answer 'do we have this in stock?').
Only admin/director can CREATE / EDIT items or ADJUST stock.
Any logged-in user can REQUEST AN ORDER — this creates a PurchaseRequest
that purchasing handles via the existing flow.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.approval import request_approval, require_pr_approval
from app.core.db import get_db
from app.core.deps import get_current_user
from app.core.permissions import Role, require, require_min
from app.models.inventory import InventoryItem, InventoryMovement
from app.models.purchasing import PurchaseRequest
from app.models.user import User

router = APIRouter(
    # Internal-only surface. External portal accounts (customer /
    # supplier, hierarchy tier 0) must never reach the CRM, pricing,
    # calendar or notification data — they have /portal/* instead.
    dependencies=[Depends(require_min(Role.SALES))]
)
_editor = require(Role.ADMIN, Role.DIRECTOR)
# Who may initiate adding inventory. Non-directors' adds are queued for
# director approval; the director's own add lands immediately.
_can_add = require(Role.PURCHASING, Role.ADMIN, Role.MANAGER, Role.DIRECTOR)


# ─── Schemas ─────────────────────────────────────────────────────────────────

class ItemIn(BaseModel):
    sku: str = ""
    name: str
    category: str | None = None
    uom: str = "pcs"
    unit_cost: float = 0
    cost_currency: str = "IDR"
    cost_fx_rate: float | None = None
    current_stock: float = 0
    reorder_point: float = 0
    reorder_qty: float = 0
    location: str | None = None
    supplier_hint: str | None = None
    notes: str | None = None
    is_active: bool = True
    # The item's accounts (Akun-Akun); empty takes the company default.
    acc_inventory: str | None = None
    acc_sales: str | None = None
    acc_sales_return: str | None = None
    acc_sales_discount: str | None = None
    acc_cogs: str | None = None
    acc_purchase_return: str | None = None
    acc_unbilled: str | None = None


class ItemAccountsIn(BaseModel):
    acc_inventory: str | None = None
    acc_sales: str | None = None
    acc_sales_return: str | None = None
    acc_sales_discount: str | None = None
    acc_cogs: str | None = None
    acc_purchase_return: str | None = None
    acc_unbilled: str | None = None


# Who sets the accounts an item posts to: the books are finance's.
_accounts_editor = require(Role.FINANCE, Role.DIRECTOR)


class BulkItemsIn(BaseModel):
    items: list[ItemIn] = []


class ItemPatch(BaseModel):
    # A new code — a temporary one replaced by the real one. Director only:
    # it is rewritten on every document that carries the old one.
    sku: str | None = None
    # The currency the unit cost is in, and its rupiah rate (non-rupiah).
    cost_currency: str | None = None
    cost_fx_rate: float | None = None
    name: str | None = None
    category: str | None = None
    uom: str | None = None
    unit_cost: float | None = None
    reorder_point: float | None = None
    reorder_qty: float | None = None
    location: str | None = None
    supplier_hint: str | None = None
    notes: str | None = None
    is_active: bool | None = None


class AdjustIn(BaseModel):
    delta: float
    reason: str = "adjust"   # adjust | receive | issue | return | transfer
    reference: str | None = None
    notes: str | None = None


class OrderIn(BaseModel):
    qty: float | None = None    # default = reorder_qty
    notes: str | None = None
    # What we expect to pay per unit; default the item's last known cost.
    unit_price: float | None = None
    currency: str | None = None
    # The supplier to order it from. Purchasing must name one — they are
    # the desk placing the order; anyone else may leave it to purchasing.
    supplier_id: UUID | None = None


class FreeOrderLine(BaseModel):
    name: str
    qty: float
    uom: str = "pcs"
    supplier_hint: str | None = None
    # The buying price per unit, when the one asking knows it.
    unit_price: float | None = None


class FreeOrderIn(BaseModel):
    items: list[FreeOrderLine] = []
    project_id: UUID | None = None
    supplier_id: UUID | None = None   # see OrderIn
    notes: str | None = None
    # The currency the prices are in — stock from China is bought in yuan.
    currency: str = "IDR"


# Who may put a buying price on a request: the desks that see what stock
# costs. Sales quote the sell price and admin run the customer side — neither
# is shown the buy price anywhere, so neither sets one (write follows read).
_NO_COST_ROLES = (Role.SALES, Role.ADMIN)
async def _order_supplier(db: AsyncSession, user: User, supplier_id: UUID | None):
    """The supplier a request is to be ordered from, or None.

    Purchasing raising a request is purchasing deciding to buy, so it names
    where from — a request that reaches the PO desk without a vendor has to
    be asked about again. Anyone else may leave it to purchasing."""
    from app.models.purchasing import Supplier
    if supplier_id is None:
        if Role(user.role) == Role.PURCHASING:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "Pick the supplier to order this from.")
        return None
    sup = await db.get(Supplier, supplier_id)
    if sup is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown supplier")
    return sup


# The currencies a purchase order is written in (frontend lib/currency).
ITEM_CURRENCIES = ("IDR", "USD", "CNY", "EUR", "SGD", "JPY")
_ORDER_CURRENCIES = ITEM_CURRENCIES


def _order_price(user: User, price, currency) -> tuple[float | None, str]:
    cur = (currency or "IDR").upper()
    if cur not in _ORDER_CURRENCIES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Currency must be one of {', '.join(_ORDER_CURRENCIES)}")
    if price in (None, ""):
        return None, cur
    if Role(user.role) in _NO_COST_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Buying prices aren't yours to set.")
    p = float(price)
    if p < 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A price can't be below zero")
    return round(p, 4), cur


class ItemOut(ItemIn):
    id: UUID
    stock_status: str   # ok | low | out
    model_config = {"from_attributes": True}


async def _next_pr_number(db: AsyncSession) -> str:
    """Next PurchaseRequest number in the PR-YYYY-NNNN series."""
    year = datetime.now(UTC).year
    prefix = f"PR-{year}-"
    seq = await db.scalar(
        select(func.count(PurchaseRequest.id))
        .where(PurchaseRequest.number.like(f"{prefix}%"))
    ) or 0
    return f"{prefix}{seq + 1:04d}"


def _cost_fields(r, show: bool) -> dict:
    """The price in the currency it was bought in, and in rupiah.

    `unit_cost` stays in the purchase currency (an RMB part keeps its RMB
    price); `unit_cost_idr` is what that is in rupiah at the order's rate.
    Rupiah prices read the same in both.
    """
    if not show:
        return {"unit_cost": None, "cost_currency": None, "cost_fx_rate": None,
                "unit_cost_idr": None}
    cost = float(r.unit_cost or 0)
    cur = (r.cost_currency or "IDR").upper()
    rate = float(r.cost_fx_rate) if r.cost_fx_rate else None
    idr = cost if cur == "IDR" else (cost * rate if rate else None)
    return {"unit_cost": cost, "cost_currency": cur, "cost_fx_rate": rate,
            "unit_cost_idr": round(idr, 2) if idr is not None else None}


# What is on the shelf is purchasing's and management's business: sales quote
# and promise from the price request, not from the warehouse.
_STOCK_KEYS = ("current_stock", "held", "free", "on_order", "short", "stock_status",
               "reorder_point", "reorder_qty", "leftover_stock")


def _hides_stock(user: User | None) -> bool:
    return user is not None and Role(user.role) == Role.SALES


def _strip_stock(row: dict, user: User | None) -> dict:
    if _hides_stock(user):
        for k in _STOCK_KEYS:
            row.pop(k, None)
    return row


def _no_stock_for_sales(user: User) -> None:
    if _hides_stock(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Stock levels are for purchasing and management.")


def _may_see_cost(user: User) -> bool:
    """Whether this user may see what stock cost us.

    The same wall the project page draws, in the one place it had not been
    drawn: admin runs the customer side — drawings, logistics, delivery,
    invoicing — and what we paid a vendor for a part is not part of any of
    that. It is also the figure that maps a customer's job to a supplier's
    price, which is exactly what admin is kept away from everywhere else.

    Sales are out for the same reason they are out of the cost column on a
    price request: they quote the sell price, and knowing the buy price is
    how a discount gets given away.
    """
    return Role(user.role) not in (Role.ADMIN, Role.SALES)


def _status(item: InventoryItem) -> str:
    stock = float(item.current_stock or 0)
    rp = float(item.reorder_point or 0)
    if stock <= 0:
        return "out"
    if stock < rp:
        return "low"
    return "ok"


# ─── Endpoints ───────────────────────────────────────────────────────────────

@router.get("/code-for")
async def code_for(customer_id: UUID, name: str = "", sku: str = "",
                   db: AsyncSession = Depends(get_db)):
    """The code a price request line will carry: this customer's part under
    that name, locked — or none yet, when it is new to them."""
    from app.services.sku_codes import lookup
    hit = await lookup(db, customer_id, name, sku)
    return {"sku": hit.sku if hit else None, "name": hit.name if hit else None,
            "locked": hit is not None}


@router.get("/suggest")
async def suggest(q: str = "", limit: int = Query(20, ge=1, le=200),
                  offset: int = Query(0, ge=0),
                  customer_id: UUID | None = None,
                  db: AsyncSession = Depends(get_db),
                  _u: User = Depends(get_current_user)):
    """Catalogue parts matching what is being typed, best first.

    For the price request line: a customer ordering the same part again
    should land on the same catalogue row (and its SKU) rather than a new
    one spelled slightly differently. Every word typed has to appear in the
    name or SKU, in any order, so the list narrows with each word — "6205
    bearing" finds "BEARING 6205 ZZ". A SKU typed exactly, then names that
    start with what was typed, come first.

    A page at a time, with the total: a catalogue where hundreds of parts
    start "SPROCKET" must say so rather than show the first few as though
    they were all of them. The order is fixed (ties broken by id), so the
    next page continues the last one.
    """
    words = [w for w in (q or "").strip().split() if w]
    if not words or len("".join(words)) < 2:
        return {"items": [], "total": 0}
    stmt = select(InventoryItem).where(InventoryItem.is_active.is_(True))
    # On a customer's price request: only that customer's parts, so a line
    # never takes another customer's code.
    if customer_id:
        stmt = stmt.where(InventoryItem.customer_id == customer_id)
    # Every word narrows the list; a word that would leave nothing is skipped
    # and reported, so "gigi 60" still finds the 60 (services/item_search).
    from app.services.item_search import narrow
    stmt, words, dropped = await narrow(db, stmt, " ".join(words))
    whole = " ".join(words)
    from sqlalchemy import case
    rank = case(
        (func.lower(InventoryItem.sku) == whole.lower(), 0),
        (InventoryItem.name.ilike(f"{whole}%"), 1),
        (InventoryItem.name.ilike(f"%{whole}%"), 2),
        else_=3,
    )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (await db.scalars(
        stmt.order_by(rank, func.length(InventoryItem.name), InventoryItem.name,
                      InventoryItem.id)
        .limit(limit).offset(offset)
    )).all()
    return {"total": total, "dropped": dropped, "items": [_strip_stock({
        "id": str(r.id), "sku": r.sku, "name": r.name, "category": r.category,
        "uom": r.uom, "link": r.link, "current_stock": float(r.current_stock or 0),
    }, _u) for r in rows]}


# ─── Merging duplicates ──────────────────────────────────────────────────────
# Director only, like deleting records: a merge deletes catalogue rows and
# rewrites documents, and it is previewed in full before it runs.
_merger = require(Role.DIRECTOR)


class MergeGroup(BaseModel):
    keep_id: UUID
    merge_ids: list[UUID]


class MergeIn(BaseModel):
    groups: list[MergeGroup]


def _check_groups(groups: list[MergeGroup]) -> None:
    if not groups:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing chosen to merge.")
    seen: set = set()
    for g in groups:
        for i in [g.keep_id, *g.merge_ids]:
            if i in seen:
                raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                    "An item appears in more than one merge — "
                                    "each item can only be merged once.")
            seen.add(i)


@router.get("/duplicates", dependencies=[Depends(_merger)])
async def duplicates(db: AsyncSession = Depends(get_db)):
    """Items that look like the same part typed differently."""
    from app.services.inventory_merge import find_duplicates
    return {"groups": await find_duplicates(db)}


@router.post("/merge/preview", dependencies=[Depends(_merger)])
async def merge_preview(payload: MergeIn, db: AsyncSession = Depends(get_db)):
    """Exactly what the merge would change — nothing is written."""
    from app.services.inventory_merge import MergeError, plan
    _check_groups(payload.groups)
    try:
        plans = [await plan(db, g.keep_id, g.merge_ids) for g in payload.groups]
    except MergeError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    return {"plans": plans,
            "totals": {"items_removed": sum(len(p["merge"]) for p in plans),
                       "movements_moved": sum(m["movements"] for p in plans for m in p["merge"]),
                       "documents": sum(len(p["documents"]) for p in plans)}}


@router.post("/merge", dependencies=[Depends(_merger)])
async def merge(payload: MergeIn, db: AsyncSession = Depends(get_db),
                user: User = Depends(get_current_user)):
    from app.core.audit import record as audit_record
    from app.services.inventory_merge import MergeError, plan
    _check_groups(payload.groups)
    done = []
    try:
        for g in payload.groups:
            res = await plan(db, g.keep_id, g.merge_ids, write=True, user=user)
            done.append(res)
            await audit_record(db, actor=user, action="inventory.merge",
                               entity="inventory_item", entity_id=g.keep_id,
                               before={"merged": res["merge"]},
                               after={"stock": res["after"]["current_stock"],
                                      "documents": res["documents"]})
    except MergeError as e:
        await db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    await db.commit()
    return {"merged": len(done),
            "items_removed": sum(len(p["merge"]) for p in done),
            "documents": sum(len(p["documents"]) for p in done)}


# ─── Reorganizing part codes ─────────────────────────────────────────────────
# Each customer's series renumbered by the order its parts came in: MTP-0001,
# MTP-0002 … (services/sku_codes). Director only, previewed in full.

class RecodeIn(BaseModel):
    customer_ids: list[UUID] = []


@router.get("/recode", dependencies=[Depends(_merger)])
async def recode_preview(db: AsyncSession = Depends(get_db)):
    """Every customer's series as it is and as it would be — nothing renamed."""
    from app.services.sku_codes import plan
    return await plan(db)


@router.post("/recode/preview", dependencies=[Depends(_merger)])
async def recode_preview_for(payload: RecodeIn, db: AsyncSession = Depends(get_db)):
    """The documents the chosen customers' renumbering would rewrite."""
    from app.services.sku_codes import plan
    if not payload.customer_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pick at least one customer")
    return await plan(db, payload.customer_ids)


@router.get("/recode/sync", dependencies=[Depends(_merger)])
async def recode_sync_preview(db: AsyncSession = Depends(get_db)):
    """Document lines still carrying an outdated code — another spelling, a
    code from before a reorganize, or a number now given to another part —
    and the current code each would take. Nothing is changed."""
    from app.services.sku_codes import sync_document_codes
    return await sync_document_codes(db, write=False)


@router.post("/recode/sync", dependencies=[Depends(_merger)])
async def recode_sync(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Bring every document line to the part's current code."""
    from app.core.audit import record as audit_record
    from app.services.sku_codes import sync_document_codes
    res = await sync_document_codes(db, write=True)
    await audit_record(db, actor=user, action="inventory.recode_sync", entity="inventory_item",
                       entity_id=None, after={"lines": res["lines"], "documents": len(res["documents"]),
                                              "why": res["why"]})
    await db.commit()
    return res


@router.post("/recode", dependencies=[Depends(_merger)])
async def recode(payload: RecodeIn, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_user)):
    from app.core.audit import record as audit_record
    from app.services.sku_codes import plan
    if not payload.customer_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pick at least one customer")
    res = await plan(db, payload.customer_ids, write=True, user=user)
    await audit_record(db, actor=user, action="inventory.recode", entity="inventory_item",
                       entity_id=None,
                       after={"customers": [str(c) for c in payload.customer_ids],
                              "renamed": res["renaming"],
                              "documents": len(res["documents"])})
    await db.commit()
    return {"renamed": res["renaming"], "documents": len(res["documents"]),
            "synced_lines": (res.get("synced") or {}).get("lines", 0)}


# Declared above `/{item_id}` — "reconcile" is a valid-looking UUID path
# segment as far as the router is concerned, and the first match wins.

@router.get("/reconcile")
async def reconcile_preview(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(_can_add),
):
    """What in the stock list no longer follows from its own history.

    Read-only. Reports three faults separately, because they have three
    different answers — see `services/stock_reconcile`: a running total that
    disagrees with the movements behind it, a quantity with no movements at
    all, and a live supplier order whose goods were never counted in.
    """
    from app.services.stock_reconcile import reconcile

    return await reconcile(db, apply=False)


@router.post("/reconcile")
async def reconcile_apply(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require(Role.DIRECTOR)),
):
    """Fix what the preview found. Director only.

    Director only because it rewrites stock figures across the whole list at
    once, which is not something to discover afterwards. It is not
    destructive — no quantity is deleted, opening balances are explained
    rather than erased, and orders are replayed through the ordinary path —
    but it is wide, and wide is its own kind of risk.

    Run `GET /inventory/reconcile` first: it computes the same findings
    without writing, so what you approve is what runs.
    """
    from app.core.audit import record as audit_record
    from app.services.stock_reconcile import reconcile

    out = await reconcile(db, apply=True, user=user)
    await audit_record(
        db, actor=user, action="reconciled", entity="inventory", entity_id=None,
        after=out["summary"],
    )
    return out


@router.get("")
async def list_items(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(get_current_user),  # noqa: ARG001 — read for the cost gate
    q: str | None = None,
    category: str | None = None,
    only_low: bool = False,
    # One status, as the list's filter picks it: ok | low | out. The same
    # rule as `_status`, said in SQL.
    stock_status: str | None = None,
    only_active: bool = True,
    limit: int = 200,
    offset: int = 0,
):
    """The catalogue, a page at a time.

    It used to return every row and then drop the ones the caller did not
    want in Python. That was fine at fifteen items; the catalogue now gains
    a SKU for every purchase-order line, so it will not stay small, and both
    halves of that — the unbounded read and the filter-after-the-fact — get
    slower in step with it. The filters are the database's job now, and the
    answer is a page.
    """
    stmt = select(InventoryItem)
    if only_active:
        stmt = stmt.where(InventoryItem.is_active.is_(True))
    if category:
        stmt = stmt.where(InventoryItem.category == category)
    if only_low:
        # "Needs attention" is out-of-stock or under its reorder point —
        # the same rule `_status` applies, said in SQL so the rows that
        # don't qualify are never read.
        stmt = stmt.where(
            (InventoryItem.current_stock <= 0)
            | (InventoryItem.current_stock < InventoryItem.reorder_point)
        )
    if stock_status == "out":
        stmt = stmt.where(InventoryItem.current_stock <= 0)
    elif stock_status == "low":
        stmt = stmt.where(InventoryItem.current_stock > 0,
                          InventoryItem.current_stock < InventoryItem.reorder_point)
    elif stock_status == "ok":
        stmt = stmt.where(InventoryItem.current_stock > 0,
                          InventoryItem.current_stock >= InventoryItem.reorder_point)
    # Each word typed narrows the list, in any order; a word no part matches
    # is skipped rather than emptying it (services/item_search), and named.
    from app.services.item_search import narrow
    stmt, _used, dropped = await narrow(db, stmt, q)
    total = await db.scalar(
        select(func.count()).select_from(stmt.subquery())
    ) or 0
    # What is actually on the shelf comes first: items with stock, then the
    # rest — each group by name. Paging follows the same order, so page one
    # is the stock you can use.
    in_stock_first = case((InventoryItem.current_stock > 0, 0), else_=1)
    rows = (await db.scalars(
        stmt.order_by(in_stock_first, InventoryItem.name.asc(), InventoryItem.id)
        .limit(max(1, min(limit, 10000))).offset(max(0, offset))
    )).all()
    show_cost = _may_see_cost(_u)
    # What is ordered and not yet in: on order (open POs) and short (POs
    # received or closed under what they ordered).
    from app.services.stock_sync import on_order
    pending = await on_order(db, [r.id for r in rows]) if rows else {}
    # Held on the shelf for jobs and not yet delivered (services/stock_use).
    from app.services.stock_use import held_by_item
    holds = await held_by_item(db, [r.id for r in rows]) if rows else {}
    out = []
    for r in rows:
        st = _status(r)
        lines = pending.get(r.id, [])
        out.append({
            "id": str(r.id),
            "sku": r.sku, "name": r.name, "category": r.category,
            "uom": r.uom,
            # None, not zero: a nought in a money column reads as "this cost
            # nothing", which is a different lie from "not yours to see".
            **_cost_fields(r, show_cost),
            "current_stock": float(r.current_stock or 0),
            "held": round(holds.get(r.id, 0.0), 4),
            "free": round(max(float(r.current_stock or 0) - holds.get(r.id, 0.0), 0.0), 4),
            "reorder_point": float(r.reorder_point or 0),
            "reorder_qty": float(r.reorder_qty or 0),
            "location": r.location, "supplier_hint": r.supplier_hint,
            "link": r.link,
            "notes": r.notes, "is_active": r.is_active,
            "stock_status": st,
            "on_order": round(sum(x["outstanding"] for x in lines
                                  if x["state"] == "on_order"), 4),
            "short": round(sum(x["outstanding"] for x in lines
                               if x["state"] == "short"), 4),
        })
    return {"items": [_strip_stock(x, _u) for x in out], "total": total,
            "limit": limit, "offset": offset, "dropped": dropped}


@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db),
                  _u: User = Depends(get_current_user)):
    """The three figures at the top of the page, counted by the database.

    The page used to work them out by loading the whole catalogue and
    reducing it in the browser — three numbers at the cost of every row.
    They are one query each here, and they describe the catalogue rather
    than whichever page happens to be on screen.
    """
    _no_stock_for_sales(_u)
    active = InventoryItem.is_active.is_(True)
    tracked = await db.scalar(
        select(func.count(InventoryItem.id)).where(active)) or 0
    out_of = await db.scalar(select(func.count(InventoryItem.id)).where(
        active, InventoryItem.current_stock <= 0)) or 0
    low = await db.scalar(select(func.count(InventoryItem.id)).where(
        active, InventoryItem.current_stock > 0,
        InventoryItem.current_stock < InventoryItem.reorder_point)) or 0
    value = None
    if _may_see_cost(_u):
        value = float(await db.scalar(
            select(func.coalesce(
                # In rupiah: a foreign price is converted at its own rate.
                func.sum(InventoryItem.current_stock * InventoryItem.unit_cost
                         * func.coalesce(InventoryItem.cost_fx_rate, 1)), 0)
            ).where(active)
        ) or 0)
    return {"tracked": tracked, "low": low, "out": out_of,
            "needs_attention": low + out_of, "stock_value": value}


class AllocationIn(BaseModel):
    # A job, or — before the customer has ordered — a price request.
    project_id: UUID | None = None
    price_request_id: UUID | None = None
    line_no: int
    qty: float


async def _pr_or_404(db: AsyncSession, pr_id: UUID):
    from app.models.price_request import PriceRequest
    pr = await db.get(PriceRequest, pr_id)
    if not pr or pr.is_deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return pr


@router.get("/allocations")
async def list_allocations(project_id: UUID | None = None, price_request_id: UUID | None = None,
                           db: AsyncSession = Depends(get_db),
                           _u: User = Depends(get_current_user)):
    """A job's — or a price request's — lines against the shelf: per line,
    the stock item, what is on hand and free, and what is held for it
    (services/stock_use)."""
    _no_stock_for_sales(_u)
    from app.models.operation import Project
    from app.services.stock_use import view, view_pr
    if price_request_id is not None:
        out = await view_pr(db, await _pr_or_404(db, price_request_id))
    else:
        if project_id is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Say which job or price request.")
        p = await db.get(Project, project_id)
        if not p:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        out = await view(db, p)
    out["may_allocate"] = Role(_u.role) in (Role.PURCHASING, Role.DIRECTOR)
    if not _may_see_cost(_u):
        for l in out["lines"]:
            if l["item"]:
                l["item"].pop("unit_cost", None)
            if l["allocation"]:
                l["allocation"].pop("unit_cost", None)
    return out


@router.post("/allocations")
async def set_allocation_ep(payload: AllocationIn, db: AsyncSession = Depends(get_db),
                            _u: User = Depends(require(Role.PURCHASING, Role.DIRECTOR))):
    """Take a job line from stock: hold `qty` of it on the shelf for the job
    until its delivery order takes it out. 0 lets the hold go."""
    from app.core.audit import record as audit_record
    from app.models.operation import Project
    from app.services.stock_use import set_allocation, set_pr_allocation
    if payload.project_id is not None:
        p = await db.get(Project, payload.project_id)
        if not p:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        a = await set_allocation(db, p, payload.line_no, payload.qty, _u)
        entity, eid = "project", p.id
    elif payload.price_request_id is not None:
        pr = await _pr_or_404(db, payload.price_request_id)
        a = await set_pr_allocation(db, pr, payload.line_no, payload.qty, _u)
        entity, eid = "price_request", pr.id
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Say which job or price request.")
    await audit_record(db, actor=_u, action="stock_hold", entity=entity, entity_id=eid,
                       after={"line_no": payload.line_no, "qty": payload.qty})
    return {"ok": True, "allocation_id": str(a.id) if a else None,
            "status": a.status if a else "none"}


@router.get("/categories")
async def categories(db: AsyncSession = Depends(get_db),
                     _u: User = Depends(get_current_user)):
    rows = await db.scalars(
        select(InventoryItem.category)
        .where(InventoryItem.category.is_not(None))
        .distinct()
    )
    return sorted({c for c in rows if c})


@router.get("/{item_id}")
async def get_item(item_id: UUID,
                   db: AsyncSession = Depends(get_db),
                   _u: User = Depends(get_current_user)):
    r = await db.get(InventoryItem, item_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    from app.services.stock_sync import on_order
    pending = (await on_order(db, [r.id])).get(r.id, []) if not _hides_stock(_u) else []
    return _strip_stock({
        # Ordered and not yet on the shelf, PO by PO: still to come, or
        # short — received or closed under what was ordered.
        "on_order_lines": pending,
        "on_order": round(sum(x["outstanding"] for x in pending if x["state"] == "on_order"), 4),
        "short": round(sum(x["outstanding"] for x in pending if x["state"] == "short"), 4),
        "id": str(r.id), "sku": r.sku, "name": r.name, "category": r.category,
        "uom": r.uom,
        **_cost_fields(r, _may_see_cost(_u)),
        "current_stock": float(r.current_stock or 0),
        "reorder_point": float(r.reorder_point or 0),
        "reorder_qty": float(r.reorder_qty or 0),
        "location": r.location, "supplier_hint": r.supplier_hint,
        "link": r.link,
        "notes": r.notes, "is_active": r.is_active,
        "stock_status": _status(r),
        **({"accounts": await _accounts_out(db, r)} if _may_see_cost(_u) else {}),
    }, _u)


async def _accounts_out(db: AsyncSession, r: InventoryItem | None) -> dict:
    """The item's accounts as the Akun-Akun tab shows them: each one's
    number and name, and whether it is the item's own or the default."""
    from app.models.account import Account
    from app.services import item_accounts as ia
    dflt = await ia.defaults(db)
    eff = ia.resolved(r, dflt)
    names = {a.account_no: a.name for a in (await db.scalars(
        select(Account).where(Account.account_no.in_(set(eff.values()) | set(dflt.values()))))).all()}
    return {"fields": [
        {"field": f, "label": lbl, "account_no": eff[f], "account_name": names.get(eff[f]),
         "own": bool(r is not None and getattr(r, f, None)),
         "default_no": dflt[f], "default_name": names.get(dflt[f]),
         "types": list(ia.TYPES[f])}
        for f, lbl, _ in ia.FIELDS]}


@router.get("/item-accounts/defaults")
async def get_item_account_defaults(db: AsyncSession = Depends(get_db),
                                    _u: User = Depends(get_current_user)):
    """The accounts a new item takes (Accurate's "Set sbg Default")."""
    return await _accounts_out(db, None)


@router.put("/item-accounts/defaults")
async def set_item_account_defaults(payload: ItemAccountsIn,
                                    db: AsyncSession = Depends(get_db),
                                    u: User = Depends(_accounts_editor)):
    from app.core.audit import record as audit_record
    from app.services import item_accounts as ia
    try:
        merged = await ia.set_defaults(db, payload.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    await audit_record(db, actor=u, action="update", entity="item_account_defaults",
                       entity_id=None, after=merged)
    return await _accounts_out(db, None)


@router.put("/{item_id}/accounts")
async def set_item_accounts(item_id: UUID, payload: ItemAccountsIn,
                            db: AsyncSession = Depends(get_db),
                            u: User = Depends(_accounts_editor)):
    """Set an item's accounts. One equal to the default is kept as "the
    default", so the item follows the default if that changes later."""
    from app.core.audit import record as audit_record
    from app.services import item_accounts as ia
    r = await db.get(InventoryItem, item_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    data = payload.model_dump()
    try:
        await ia.validate(db, data)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    dflt = await ia.defaults(db)
    before = {f: getattr(r, f) for f in ia.NAMES}
    for f in ia.NAMES:
        v = (data.get(f) or "").strip() or None
        setattr(r, f, None if v == dflt[f] else v)
    await audit_record(db, actor=u, action="update_accounts", entity="inventory_item",
                       entity_id=r.id, before=before,
                       after={f: getattr(r, f) for f in ia.NAMES})
    await db.flush()
    return await _accounts_out(db, r)


@router.get("/{item_id}/movements")
async def list_movements(item_id: UUID,
                         db: AsyncSession = Depends(get_db),
                         _u: User = Depends(get_current_user),
                         limit: int = Query(50, ge=1, le=500)):
    _no_stock_for_sales(_u)
    rows = (await db.scalars(
        select(InventoryMovement)
        .where(InventoryMovement.item_id == item_id)
        .order_by(InventoryMovement.created_at.desc())
        .limit(limit)
    )).all()
    return [
        {
            "id": str(m.id), "delta": float(m.delta),
            "reason": m.reason, "reference": m.reference,
            "notes": m.notes, "user_id": str(m.user_id) if m.user_id else None,
            "at": m.created_at,
        }
        for m in rows
    ]


@router.get("/{item_id}/history")
async def item_history(item_id: UUID,
                       db: AsyncSession = Depends(get_db),
                       _u: User = Depends(get_current_user)):
    """The item's page: what it is, and every movement that made its count.

    Oldest first with a running balance, so each line says what the shelf
    held after it — and each names the document that caused it, linked where
    that document has a page (a purchase order, a delivery order).
    """
    _no_stock_for_sales(_u)
    from app.models.operation import DeliveryOrder
    from app.models.purchasing import SupplierPO

    r = await db.get(InventoryItem, item_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    rows = (await db.scalars(
        select(InventoryMovement).where(InventoryMovement.item_id == item_id)
        .order_by(InventoryMovement.created_at.asc())
    )).all()
    refs = {m.reference for m in rows if m.reference}
    pos = {p.number: p for p in (await db.scalars(
        select(SupplierPO).where(SupplierPO.number.in_(refs)))).all()} if refs else {}
    dos = {d.number: d for d in (await db.scalars(
        select(DeliveryOrder).where(DeliveryOrder.number.in_(refs)))).all()} if refs else {}
    users = {u.id: u.full_name for u in (await db.scalars(
        select(User).where(User.id.in_({m.user_id for m in rows if m.user_id})))).all()}
    show_cost = _may_see_cost(_u)
    bal = 0.0
    out = []
    for m in rows:
        bal += float(m.delta)
        link = None
        kind = None
        if m.reference in pos:
            link, kind = f"/purchase-orders/{pos[m.reference].id}", "purchase_order"
        elif m.reference in dos:
            link, kind = f"/deliveries/{dos[m.reference].id}", "delivery_order"
        out.append({
            "id": str(m.id), "at": m.created_at, "delta": float(m.delta),
            "balance": round(bal, 4), "reason": m.reason,
            "reference": m.reference, "reference_kind": kind, "link": link,
            "by": users.get(m.user_id), "notes": m.notes,
        })
    out.reverse()                           # newest first on the page
    from app.services.stock_sync import on_order
    pending = (await on_order(db, [r.id])).get(r.id, [])
    # Held for jobs: what is on the shelf but already promised.
    from app.models.inventory import StockAllocation
    from app.models.operation import Project
    from app.services.stock_use import outstanding
    hold_rows = (await db.scalars(select(StockAllocation).where(
        StockAllocation.item_id == r.id, StockAllocation.status == "held")
        .order_by(StockAllocation.created_at.asc()))).all()
    hprojs = {p.id: p for p in (await db.scalars(select(Project).where(
        Project.id.in_({h.project_id for h in hold_rows if h.project_id}))))} if hold_rows else {}
    from app.models.price_request import PriceRequest
    hprs = {p.id: p for p in (await db.scalars(select(PriceRequest).where(
        PriceRequest.id.in_({h.price_request_id for h in hold_rows
                             if h.price_request_id and not h.project_id}))))} if hold_rows else {}
    holds = [{"project_id": str(h.project_id) if h.project_id else None,
              "project_code": hprojs[h.project_id].code if h.project_id in hprojs else None,
              "price_request_id": str(h.price_request_id) if h.price_request_id and not h.project_id else None,
              "price_request_number": hprs[h.price_request_id].number
              if not h.project_id and h.price_request_id in hprs else None,
              "line_no": h.line_no, "qty": float(h.qty or 0),
              "delivered": float(h.delivered_qty or 0), "outstanding": outstanding(h),
              "since": h.created_at} for h in hold_rows]
    held_total = round(sum(h["outstanding"] for h in holds), 4)
    return {
        # Ordered and not yet on the shelf, PO by PO — still to come, or short
        # (received or closed under what was ordered). Not stock: it joins the
        # count only when it is received.
        "on_order": pending,
        "holds": holds,
        "item": {
            "id": str(r.id), "sku": r.sku, "name": r.name, "category": r.category,
            "uom": r.uom, **_cost_fields(r, show_cost),
            "current_stock": float(r.current_stock or 0),
            "held": held_total,
            "free": round(max(float(r.current_stock or 0) - held_total, 0.0), 4),
            "reorder_point": float(r.reorder_point or 0),
            "location": r.location, "supplier_hint": r.supplier_hint,
            "link": r.link, "notes": r.notes, "stock_status": _status(r),
            # Duplicates merged into this item, so an old SKU on a shelf label
            # can be recognised here.
            "aliases": r.aliases or [],
        },
        "movements": out,
        # The movements are the record; say so when the total disagrees.
        "ledger_total": round(bal, 4),
        "in_step": abs(bal - float(r.current_stock or 0)) < 1e-6,
    }


@router.post("", status_code=201)
async def create_item(payload: ItemIn,
                      db: AsyncSession = Depends(get_db),
                      _u: User = Depends(_editor)):
    # One format: mtp-010 is stored as MTP-0010, and is refused when MTP-0010
    # (in any spelling) is already a part. Blank → the next stock code.
    from app.services.sku_codes import STOCK_PREFIX, canonical, next_code
    typed = (payload.sku or "").strip()
    payload.sku = canonical(typed) or typed or await next_code(db, STOCK_PREFIX)
    from app.services.stock_sync import ItemIndex
    if ItemIndex((await db.scalars(select(InventoryItem))).all()).find(payload.sku, None):
        raise HTTPException(status.HTTP_409_CONFLICT, f"SKU {payload.sku} already exists.")
    payload.cost_currency = (payload.cost_currency or "IDR").upper()
    if payload.cost_currency not in ITEM_CURRENCIES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Currency must be one of {', '.join(ITEM_CURRENCIES)}")
    if payload.cost_currency == "IDR":
        payload.cost_fx_rate = None
    from app.services import item_accounts as ia
    try:
        await ia.validate(db, payload.model_dump())
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    r = InventoryItem(**payload.model_dump())
    db.add(r)
    await db.flush()
    return {"id": str(r.id), "ok": True}


@router.post("/parse-file")
async def parse_file(file: UploadFile,
                     _u: User = Depends(_can_add)):
    """Parse an uploaded Excel/CSV/PDF/Word file into draft inventory rows so
    the add form can be pre-filled. Nothing is persisted — the caller reviews
    and edits before submitting (which still goes through director approval)."""
    from app.services import quote_import

    MAX_BYTES = 5 * 1024 * 1024
    blob = await file.read()
    if len(blob) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "File too large (max 5 MB)")
    parsed = await quote_import.parse_upload(
        blob, filename=file.filename, content_type=file.content_type
    )
    # Map quote-style line items onto the inventory shape. SKU is left blank
    # for the user to fill — source docs rarely carry our internal SKUs.
    items = [
        {
            "sku": "",
            "name": it.get("description") or "",
            "category": "",
            "uom": it.get("uom") or "pcs",
            "unit_cost": float(it.get("unit_price") or it.get("cost_estimate") or 0),
            "current_stock": float(it.get("qty") or 0),
            "reorder_point": 0,
            "reorder_qty": 0,
        }
        for it in (parsed.get("items") or [])
        if (it.get("description") or "").strip()
    ]
    return {"items": items, "warnings": parsed.get("warnings", []), "source": parsed.get("source")}


@router.post("/bulk", status_code=201)
async def create_items_bulk(payload: BulkItemsIn,
                            db: AsyncSession = Depends(get_db),
                            user: User = Depends(_can_add)):
    """Add one or more inventory items at once. Every add is director-gated:
    a non-director's batch is filed as a single approval and only becomes
    real stock when the director signs off. A director's batch lands now."""
    rows = [i for i in payload.items if i.sku.strip() and i.name.strip()]
    if not rows:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Add at least one item with a SKU and a name.")
    # Reject duplicate SKUs inside the batch up front.
    skus = [r.sku.strip() for r in rows]
    if len(set(skus)) != len(skus):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Duplicate SKUs in the batch — each must be unique.")

    if Role(user.role) == Role.DIRECTOR:
        created, skipped = [], []
        for r in rows:
            sku = r.sku.strip()
            clash = await db.scalar(select(InventoryItem).where(InventoryItem.sku == sku))
            if clash:
                skipped.append(sku)
                continue
            db.add(InventoryItem(**r.model_dump()))
            created.append(sku)
        await db.flush()
        return {"pending_approval": False, "created_skus": created, "skipped_skus": skipped}

    await request_approval(
        db,
        target_type="inventory_item",
        target_id=uuid4(),   # synthetic — the items don't exist until approved
        requested_by=user.id,
        required_role=Role.DIRECTOR,
        reason=f"Add {len(rows)} inventory item(s): {', '.join(skus[:5])}"
               + ("…" if len(skus) > 5 else ""),
        payload={"action": "create_bulk", "items": [r.model_dump() for r in rows]},
    )
    return {"pending_approval": True, "count": len(rows)}


# Purchasing keeps the buying side of a part current: what it costs (and in
# which currency) and its code — a temporary one replaced by the real one.
# The rest of the record stays admin's and the director's.
_PURCHASING_FIELDS = {"sku", "unit_cost", "cost_currency", "cost_fx_rate"}
# Who may change a part's code: it is rewritten on every document.
_RECODERS = (Role.DIRECTOR, Role.PURCHASING)


@router.patch("/{item_id}")
async def update_item(item_id: UUID,
                      payload: ItemPatch,
                      db: AsyncSession = Depends(get_db),
                      _u: User = Depends(require(Role.ADMIN, Role.DIRECTOR, Role.PURCHASING))):
    r = await db.get(InventoryItem, item_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    data = payload.model_dump(exclude_unset=True)
    if Role(_u.role) == Role.PURCHASING:
        # The edit form sends the whole record; what purchasing may not
        # change is refused only when it actually differs.
        def same(a, b) -> bool:
            a, b = (None if x == "" else x for x in (a, b))
            if isinstance(a, (int, float)) or isinstance(b, (int, float)):
                try:
                    return float(a or 0) == float(b or 0)
                except (TypeError, ValueError):
                    return False
            return a == b
        changed = {k for k, v in data.items() if k not in _PURCHASING_FIELDS
                   and not same(v, getattr(r, k, None))}
        if changed:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "Purchasing edits a part's price and code — "
                                "ask admin or the director for the rest.")
        data = {k: v for k, v in data.items() if k in _PURCHASING_FIELDS}
    renamed = None
    new_sku = data.pop("sku", None)
    if new_sku is not None and new_sku.strip() != (r.sku or ""):
        if Role(_u.role) not in _RECODERS:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "Only the director or purchasing can change a part's code")
        from app.core.audit import record as audit_record
        from app.services.sku_codes import rename_item
        renamed = await rename_item(db, r, new_sku, user=_u)
        await audit_record(db, actor=_u, action="recode", entity="inventory_item",
                           entity_id=r.id, before={"sku": renamed.get("was")},
                           after={"sku": renamed["sku"],
                                  "documents": len(renamed["documents"])})
    if "cost_currency" in data:
        cur = (data["cost_currency"] or "IDR").upper()
        if cur not in ITEM_CURRENCIES:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Currency must be one of {', '.join(ITEM_CURRENCIES)}")
        data["cost_currency"] = cur
        if cur == "IDR":
            data["cost_fx_rate"] = None
    if data.get("cost_fx_rate") is not None and float(data["cost_fx_rate"]) <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A rate is more than zero")
    for k, v in data.items():
        setattr(r, k, v)
    await db.flush()
    return {"id": str(r.id), "ok": True, "sku": r.sku,
            "documents": renamed["documents"] if renamed else []}


@router.delete("/{item_id}", status_code=204)
async def delete_item(item_id: UUID,
                      db: AsyncSession = Depends(get_db),
                      _u: User = Depends(_editor)):
    r = await db.get(InventoryItem, item_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    has_moves = await db.scalar(
        select(func.count(InventoryMovement.id)).where(InventoryMovement.item_id == item_id)
    )
    if has_moves:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Cannot delete: this item has movement history.")
    await db.delete(r)
    return None


@router.post("/{item_id}/adjust")
async def adjust_stock(item_id: UUID,
                       payload: AdjustIn,
                       db: AsyncSession = Depends(get_db),
                       user: User = Depends(_editor)):
    r = await db.get(InventoryItem, item_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    new_stock = float(r.current_stock or 0) + float(payload.delta)
    if new_stock < 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Resulting stock would be negative.")
    r.current_stock = new_stock
    db.add(InventoryMovement(
        item_id=item_id, delta=payload.delta, reason=payload.reason,
        reference=payload.reference, notes=payload.notes, user_id=user.id,
    ))
    await db.flush()
    return {"id": str(r.id), "current_stock": new_stock, "status": _status(r)}


@router.post("/{item_id}/request-order")
async def request_order(item_id: UUID,
                        payload: OrderIn,
                        db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_user)):
    """Any logged-in employee can request an order. Creates a PurchaseRequest."""
    r = await db.get(InventoryItem, item_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    qty = payload.qty or float(r.reorder_qty or 0)
    if qty <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Quantity required (set reorder_qty or pass qty).")
    price, cur = _order_price(user, payload.unit_price, payload.currency or r.cost_currency)
    if price is None:
        price, cur = float(r.unit_cost or 0), (r.cost_currency or "IDR").upper()
    sup = await _order_supplier(db, user, payload.supplier_id)
    pr = PurchaseRequest(
        number=await _next_pr_number(db),
        requested_by=user.id,
        items=[{
            "sku": r.sku, "name": r.name, "qty": qty, "uom": r.uom,
            "supplier_hint": sup.name if sup else r.supplier_hint,
            "supplier_id": str(sup.id) if sup else None,
            "supplier_name": sup.name if sup else None,
            "unit_cost": price, "unit_price": price, "currency": cur,
            "amount": round(price * qty, 2),
            "from_inventory_id": str(item_id),
        }],
        status="open",
        notes=payload.notes,
    )
    db.add(pr)
    await db.flush()
    pending = await require_pr_approval(db, pr=pr, requester=user)
    return {"purchase_request_id": str(pr.id), "number": pr.number, "qty": qty,
            "supplier_name": sup.name if sup else None,
            "pending_approval": pending}


@router.post("/request-order")
async def request_order_freeform(payload: FreeOrderIn,
                                 db: AsyncSession = Depends(get_db),
                                 user: User = Depends(get_current_user)):
    """Raise a Purchase Request not tied to a stocked item — the entry point
    for 'we need to buy this' when it isn't in inventory yet. Any logged-in
    employee can request; purchasing handles it via the PR flow."""
    from app.models.operation import Project

    lines = [i for i in payload.items if i.name.strip() and i.qty > 0]
    if not lines:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Add at least one item with a name and a quantity.")
    if payload.project_id and not await db.get(Project, payload.project_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown project")
    sup = await _order_supplier(db, user, payload.supplier_id)
    rows = []
    for ln in lines:
        price, cur = _order_price(user, ln.unit_price, payload.currency)
        row = {"name": ln.name.strip(), "qty": ln.qty, "uom": ln.uom,
               "supplier_hint": sup.name if sup else ln.supplier_hint,
               "supplier_id": str(sup.id) if sup else None,
               "supplier_name": sup.name if sup else None}
        if price is not None:
            row.update(unit_cost=price, unit_price=price, currency=cur,
                       amount=round(price * ln.qty, 2))
        rows.append(row)
    pr = PurchaseRequest(
        number=await _next_pr_number(db),
        requested_by=user.id,
        project_id=payload.project_id,
        items=rows,
        status="open",
        notes=payload.notes,
    )
    db.add(pr)
    await db.flush()
    pending = await require_pr_approval(db, pr=pr, requester=user)
    return {"purchase_request_id": str(pr.id), "number": pr.number,
            "supplier_name": sup.name if sup else None,
            "pending_approval": pending}
