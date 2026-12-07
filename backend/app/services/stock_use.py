"""Using stock already on the shelf for a job.

* **Purchasing takes a line from stock** on the project's order card: some or
  all of what the line needs (3 of 5 from stock, the other 2 bought). The
  quantity is **held** for that job (`StockAllocation`): other jobs can only
  take what is left free — on hand less everything held.
* **The supplier PO form** offers only what still has to be bought, and **the
  deal check** counts what comes from stock as covered.
* **The delivery order** takes the goods off the shelf as it always has, and
  uses up the hold: the allocation is then delivered. Withdrawing the delivery
  puts the hold back.
* **The books.** What comes from stock is the job's HPP at the stock card's
  cost when it was taken, booked under the same rule as the job's bought
  goods — once the job is paid in full (`ledger.sync_allocation_cogs`). And
  goods a supplier PO brought in beyond what its job needed stay in stock and
  in Persediaan, instead of being expensed with that job (`kept_in_stock`).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.inventory import InventoryItem, StockAllocation

EPS = 1e-9
LIVE = ("held", "delivered")


def outstanding(a: StockAllocation) -> float:
    """What is still held on the shelf for the job."""
    if a.status != "held":
        return 0.0
    return max(float(a.qty or 0) - float(a.delivered_qty or 0), 0.0)


async def held_by_item(db: AsyncSession, item_ids=None, exclude_id=None) -> dict:
    """{item_id: quantity held for jobs and not yet delivered}."""
    stmt = select(StockAllocation).where(StockAllocation.status == "held")
    if item_ids is not None:
        ids = list(item_ids)
        if not ids:
            return {}
        stmt = stmt.where(StockAllocation.item_id.in_(ids))
    out: dict = defaultdict(float)
    for a in (await db.scalars(stmt)).all():
        if exclude_id and a.id == exclude_id:
            continue
        out[a.item_id] += outstanding(a)
    return dict(out)


async def _project_pr(db: AsyncSession, project):
    from app.models.price_request import PriceRequest
    from app.models.quotation import Quotation
    pr_id = project.price_request_id
    if not pr_id and project.quotation_id:
        q = await db.get(Quotation, project.quotation_id)
        pr_id = q.price_request_id if q else None
    return await db.get(PriceRequest, pr_id) if pr_id else None


async def job_lines(db: AsyncSession, project) -> list[dict]:
    """The job's lines with what each needs (this project's PO quantity where
    it has one, else the request's), and the stock item it names."""
    from app.services.ordered_lines import project_po_lines
    from app.services.stock_sync import ItemIndex
    pr = await _project_pr(db, project)
    if pr is None:
        return []
    mine = await project_po_lines(db, project)
    idx = ItemIndex((await db.scalars(select(InventoryItem))).all())
    out = []
    for it in (pr.items or []):
        if not isinstance(it, dict) or it.get("line_no") is None:
            continue
        no = int(it["line_no"])
        need = float(mine[no]) if mine is not None and no in mine else float(it.get("qty") or 0)
        if mine is not None and no not in mine:
            need = 0.0                       # not on this job's customer PO
        out.append({"line_no": no, "description": it.get("description"), "uom": it.get("uom"),
                    "need": need, "item": idx.find(it.get("sku"), it.get("description"))})
    return out


async def allocations(db: AsyncSession, project_id) -> list[StockAllocation]:
    return list((await db.scalars(select(StockAllocation).where(
        StockAllocation.project_id == project_id, StockAllocation.status.in_(LIVE))
        .order_by(StockAllocation.created_at.asc()))).all())


async def from_stock_by_line(db: AsyncSession, project_ids) -> dict[int, float]:
    """{price-request line: quantity taken from stock} over these jobs —
    held or already delivered."""
    ids = [p for p in project_ids if p]
    if not ids:
        return {}
    out: dict[int, float] = defaultdict(float)
    for a in (await db.scalars(select(StockAllocation).where(
            StockAllocation.project_id.in_(ids), StockAllocation.status.in_(LIVE)))).all():
        if a.line_no is not None:
            out[int(a.line_no)] += float(a.qty or 0)
    return dict(out)


async def job_source(db: AsyncSession, project) -> str | None:
    """Where the job's goods come from: "stock" when every line its customer
    PO orders is held (or already delivered) from our shelf, "mixed" when
    some are, None when nothing is. A job from stock has nothing to buy,
    ship in or receive — no supplier documents, a pick list instead of
    receiving (see operation.confirm_delivery)."""
    lines = [l for l in await job_lines(db, project) if l["need"] > EPS]
    if not lines:
        return None
    taken = await from_stock_by_line(db, [project.id])
    got = [taken.get(l["line_no"], 0.0) for l in lines]
    if not any(g > EPS for g in got):
        return None
    if all(g + EPS >= l["need"] for g, l in zip(got, lines)):
        return "stock"
    return "mixed"


async def pick_lines(db: AsyncSession, project) -> list[dict]:
    """The job's pick list: what is held for it on the shelf, where it sits,
    and whether the warehouse has set it aside (project.meta["picked"])."""
    picked = set((project.meta or {}).get("picked") or [])
    rows = [a for a in await allocations(db, project.id) if float(a.qty or 0) > EPS]
    items = {i.id: i for i in (await db.scalars(select(InventoryItem).where(
        InventoryItem.id.in_({a.item_id for a in rows}))))} if rows else {}
    out = []
    for a in rows:
        it = items.get(a.item_id)
        out.append({"allocation_id": str(a.id), "line_no": a.line_no,
                    "sku": it.sku if it else None, "name": it.name if it else None,
                    "uom": it.uom if it else None, "location": it.location if it else None,
                    "qty": float(a.qty or 0), "outstanding": outstanding(a),
                    "delivered": a.status == "delivered",
                    "picked": str(a.id) in picked or a.status == "delivered"})
    return out


async def held_qty_by_item(db: AsyncSession, project_id) -> dict:
    """{item_id: quantity still held on the shelf for this job}."""
    out: dict = defaultdict(float)
    for a in await allocations(db, project_id):
        out[a.item_id] += outstanding(a)
    return dict(out)


def _unit_cost_idr(item: InventoryItem) -> float | None:
    if not float(item.unit_cost or 0):
        return None
    cur = (item.cost_currency or "IDR").upper()
    rate = 1.0 if cur == "IDR" else (float(item.cost_fx_rate) if item.cost_fx_rate else None)
    return round(float(item.unit_cost) * rate, 2) if rate is not None else None


async def view(db: AsyncSession, project) -> dict:
    """The order card's stock column: per line, the item, what is on hand and
    free, and what is held for this job."""
    lines = await job_lines(db, project)
    items = [l["item"] for l in lines if l["item"] is not None]
    held = await held_by_item(db, [i.id for i in items])
    mine = {(a.line_no, a.item_id): a for a in await allocations(db, project.id)}
    out = []
    for l in lines:
        it = l["item"]
        row = {"line_no": l["line_no"], "need": l["need"], "item": None, "allocation": None}
        if it is not None:
            on_hand = float(it.current_stock or 0)
            a = mine.get((l["line_no"], it.id))
            own = outstanding(a) if a else 0.0
            row["item"] = {"id": str(it.id), "sku": it.sku, "name": it.name, "uom": it.uom,
                           "on_hand": on_hand, "held": round(held.get(it.id, 0.0), 4),
                           "free": round(max(on_hand - held.get(it.id, 0.0), 0.0), 4),
                           "unit_cost": _unit_cost_idr(it)}
            if a:
                row["allocation"] = {"id": str(a.id), "qty": float(a.qty or 0),
                                     "delivered": float(a.delivered_qty or 0),
                                     "outstanding": own, "status": a.status,
                                     "unit_cost": float(a.unit_cost) if a.unit_cost is not None else None}
        out.append(row)
    return {"lines": out}


async def set_allocation(db: AsyncSession, project, line_no: int, qty: float, user) -> StockAllocation | None:
    """Take `qty` of a line from stock for this job (0 lets the hold go)."""
    lines = {l["line_no"]: l for l in await job_lines(db, project)}
    l = lines.get(int(line_no))
    if l is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"This job has no line {line_no}.")
    return await _hold(db, l, qty, user, StockAllocation.project_id == project.id,
                       {"project_id": project.id})


async def _hold(db: AsyncSession, l: dict, qty: float, user, owner, owner_fields: dict
                ) -> StockAllocation | None:
    """Set the hold on one line — a job's, or a price request's — to `qty`,
    after the checks every hold passes: the line names a stock item counted
    in the line's unit, not below what has gone out, not above what the line
    needs, not above what is free."""
    from app.models.inventory import normalise_uom
    line_no = l["line_no"]
    it = l["item"]
    if it is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Line {line_no} ({l['description']}) isn't an item in the inventory, "
                            "so there is no stock to take it from.")
    qty = round(float(qty or 0), 4)
    if qty < 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The quantity can't be negative.")
    lu, iu = normalise_uom(l["uom"]) or (l["uom"] or ""), normalise_uom(it.uom) or (it.uom or "")
    if qty > 0 and lu and iu and lu != iu:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"The stock of {it.name} is counted in {it.uom}, the line in {l['uom']}.")
    existing = (await db.scalars(select(StockAllocation).where(
        owner, StockAllocation.line_no == int(line_no),
        StockAllocation.item_id == it.id, StockAllocation.status.in_(LIVE)))).first()
    delivered = float(existing.delivered_qty or 0) if existing else 0.0
    if qty + EPS < delivered:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{delivered:g} {it.uom} of it have already gone out on a delivery order.")
    if qty > l["need"] + EPS:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Line {line_no} needs {l['need']:g} {l['uom'] or ''} — {qty:g} is more than that.")
    others = (await held_by_item(db, [it.id], exclude_id=existing.id if existing else None)).get(it.id, 0.0)
    free = float(it.current_stock or 0) - others
    if qty - delivered > free + EPS:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Only {max(free, 0):g} {it.uom} of {it.name} are free — "
                            f"{float(it.current_stock or 0):g} on hand, {others:g} held for other jobs.")
    if existing is None:
        if qty <= EPS:
            return None
        existing = StockAllocation(item_id=it.id, **owner_fields, line_no=int(line_no),
                                   qty=qty, delivered_qty=0, unit_cost=_unit_cost_idr(it),
                                   status="held", deliveries={}, cogs_by={},
                                   created_by=user.id if user else None)
        db.add(existing)
    else:
        existing.qty = qty
        if qty <= EPS:
            existing.status = "released"
            existing.released_at = datetime.now(UTC)
        else:
            existing.status = "delivered" if qty - delivered <= EPS and delivered > 0 else "held"
    await db.flush()
    return existing


# ── held before there is a job: on the price request ─────────────────────────
#
# Purchasing can take a line from stock while asking suppliers for prices —
# before the customer has ordered. The hold is the price request's then
# (project_id empty). When the customer's PO is approved and its project
# opens, the hold moves onto that project; if the quotation is lost or the
# request rejected, it is let go.

def _pr_owner(pr_id):
    return (StockAllocation.price_request_id == pr_id) & StockAllocation.project_id.is_(None)


async def pr_projects(db: AsyncSession, pr_id) -> list:
    """The live jobs opened from this price request."""
    from app.models.operation import Project
    return list((await db.scalars(select(Project).where(
        Project.price_request_id == pr_id,
        Project.status.not_in(("cancelled",))).order_by(Project.created_at.asc()))).all())


async def pr_lines(db: AsyncSession, pr) -> list[dict]:
    """The request's lines at the request's quantities, with the stock item
    each names."""
    from app.services.stock_sync import ItemIndex
    idx = ItemIndex((await db.scalars(select(InventoryItem))).all())
    out = []
    for it in (pr.items or []):
        if not isinstance(it, dict) or it.get("line_no") is None:
            continue
        out.append({"line_no": int(it["line_no"]), "description": it.get("description"),
                    "uom": it.get("uom"), "need": float(it.get("qty") or 0),
                    "item": idx.find(it.get("sku"), it.get("description"))})
    return out


async def from_stock_for_pr(db: AsyncSession, pr_id) -> dict[int, float]:
    """{request line: quantity from stock} — held on the request itself, plus
    what its jobs took."""
    out: dict[int, float] = defaultdict(float)
    for a in (await db.scalars(select(StockAllocation).where(
            _pr_owner(pr_id), StockAllocation.status.in_(LIVE)))).all():
        if a.line_no is not None:
            out[int(a.line_no)] += float(a.qty or 0)
    jobs = [p.id for p in await pr_projects(db, pr_id)]
    for k, v in (await from_stock_by_line(db, jobs)).items():
        out[k] += v
    return dict(out)


async def from_stock_for_prs(db: AsyncSession, pr_ids) -> dict[tuple[str, int], float]:
    """{(request id, line): quantity from stock} over several requests."""
    out: dict[tuple[str, int], float] = {}
    for pid in {str(p) for p in pr_ids if p}:
        for no, q in (await from_stock_for_pr(db, UUID(pid))).items():
            out[(pid, no)] = q
    return out


async def view_pr(db: AsyncSession, pr) -> dict:
    """Per request line: the stock item, what is on hand and free, and what
    is from stock for this deal. Once the deal has one job, its holds are the
    ones shown — set on its order card or here, it is the same hold."""
    jobs = await pr_projects(db, pr.id)
    if len(jobs) == 1:
        out = await view(db, jobs[0])
        out.update(stage="project", project_id=str(jobs[0].id), project_code=jobs[0].code)
        return out
    lines = await pr_lines(db, pr)
    items = [l["item"] for l in lines if l["item"] is not None]
    held = await held_by_item(db, [i.id for i in items])
    mine = {(a.line_no, a.item_id): a for a in (await db.scalars(select(StockAllocation).where(
        _pr_owner(pr.id), StockAllocation.status.in_(LIVE)))).all()}
    taken = await from_stock_by_line(db, [j.id for j in jobs])
    out = []
    for l in lines:
        it = l["item"]
        row = {"line_no": l["line_no"], "need": l["need"], "item": None, "allocation": None,
               "on_jobs": round(taken.get(l["line_no"], 0.0), 4)}
        if it is not None:
            on_hand = float(it.current_stock or 0)
            a = mine.get((l["line_no"], it.id))
            row["item"] = {"id": str(it.id), "sku": it.sku, "name": it.name, "uom": it.uom,
                           "on_hand": on_hand, "held": round(held.get(it.id, 0.0), 4),
                           "free": round(max(on_hand - held.get(it.id, 0.0), 0.0), 4),
                           "unit_cost": _unit_cost_idr(it)}
            if a:
                row["allocation"] = {"id": str(a.id), "qty": float(a.qty or 0),
                                     "delivered": 0.0, "outstanding": outstanding(a),
                                     "status": a.status,
                                     "unit_cost": float(a.unit_cost) if a.unit_cost is not None else None}
        out.append(row)
    return {"lines": out, "stage": "jobs" if jobs else "request",
            "jobs": [j.code for j in jobs]}


async def set_pr_allocation(db: AsyncSession, pr, line_no: int, qty: float, user) -> StockAllocation | None:
    """Take `qty` of a request line from stock (0 lets the hold go).

    Before the customer has ordered, the hold is the request's. With one job
    open from it, it is that job's — the same as taking it on the order card.
    With several, each job's card says which job it is for."""
    jobs = await pr_projects(db, pr.id)
    if len(jobs) == 1:
        return await set_allocation(db, jobs[0], line_no, qty, user)
    if jobs:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{pr.number} has {len(jobs)} jobs ({', '.join(j.code for j in jobs)}). "
                            "Take the stock on the order card of the job it is for.")
    if pr.status in ("rejected", "draft") or getattr(pr, "is_deleted", False):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{pr.number} is {pr.status} — there is no deal to hold stock for.")
    lines = {l["line_no"]: l for l in await pr_lines(db, pr)}
    l = lines.get(int(line_no))
    if l is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{pr.number} has no line {line_no}.")
    a = await _hold(db, l, qty, user, _pr_owner(pr.id), {"price_request_id": pr.id})
    await _stock_cost(db, pr, l, a)
    return a


async def _stock_cost(db: AsyncSession, pr, l: dict, a: StockAllocation | None) -> None:
    """A line wholly from stock costs what the stock card says: that is its
    cost on the request, so purchasing has nothing to type. Only while the
    request is still being costed — a cost the director has seen is changed
    through a revision, not here. Partly from stock, the supplier's price
    stands. Letting the hold go takes back a cost it filled in."""
    if pr.status != "pending_purchasing":
        return
    whole = a is not None and a.status in LIVE and float(a.qty or 0) + EPS >= l["need"] > 0
    items = [dict(it) for it in (pr.items or [])]
    changed = False
    for it in items:
        if it.get("line_no") is None or int(it["line_no"]) != l["line_no"]:
            continue
        if whole and a.unit_cost is not None:
            it["cost_price"] = float(a.unit_cost)
            it["cost_basis"] = "unit"
            for k in ("cost_currency", "cost_fx_rate", "cost_original", "cost_supplier"):
                it.pop(k, None)
            it["cost_source"] = "Stock"
            it["cost_from_stock"] = l["item"].sku if l["item"] is not None else True
            changed = True
        elif not whole and it.get("cost_from_stock"):
            for k in ("cost_price", "cost_basis", "cost_source", "cost_from_stock"):
                it.pop(k, None)
            changed = True
    if not changed:
        return
    pr.items = items
    await db.flush()
    from app.services.quotation_sync import sync_from_price_request
    await sync_from_price_request(db, pr, None)


async def adopt_pr_holds(db: AsyncSession, project) -> None:
    """The customer's PO is approved and its job opens: the request's holds
    become the job's, as much of each as the job's PO needs. What is over
    stays on the request, for a later PO of the same deal."""
    pr = await _project_pr(db, project)
    if pr is None:
        return
    holds = [a for a in (await db.scalars(select(StockAllocation).where(
        _pr_owner(pr.id), StockAllocation.status == "held")
        .order_by(StockAllocation.created_at.asc()))).all()]
    if not holds:
        return
    need = {l["line_no"]: l["need"] for l in await job_lines(db, project)}
    taken = await from_stock_by_line(db, [project.id])
    for a in holds:
        no = int(a.line_no) if a.line_no is not None else None
        room = max(need.get(no, 0.0) - taken.get(no, 0.0), 0.0) if no is not None else 0.0
        move = min(outstanding(a), room)
        if move <= EPS:
            continue
        taken[no] = taken.get(no, 0.0) + move
        mine = (await db.scalars(select(StockAllocation).where(
            StockAllocation.project_id == project.id, StockAllocation.line_no == no,
            StockAllocation.item_id == a.item_id, StockAllocation.status.in_(LIVE)))).first()
        if mine is None and move + EPS >= float(a.qty or 0):
            a.project_id = project.id               # the whole hold moves
            continue
        if mine is not None:
            mine.qty = round(float(mine.qty or 0) + move, 4)
            mine.status = "held"
        else:
            db.add(StockAllocation(item_id=a.item_id, project_id=project.id,
                                   price_request_id=pr.id, line_no=no, qty=move,
                                   delivered_qty=0, unit_cost=a.unit_cost, status="held",
                                   deliveries={}, cogs_by={}, created_by=a.created_by))
        a.qty = round(float(a.qty or 0) - move, 4)
        if a.qty <= EPS:
            a.status = "released"
            a.released_at = datetime.now(UTC)
    await db.flush()


async def release_pr_holds(db: AsyncSession, pr_id) -> int:
    """The deal is off: what was held on the request goes back on the shelf
    for anyone. Holds already on a job are the job's business."""
    n = 0
    for a in (await db.scalars(select(StockAllocation).where(
            _pr_owner(pr_id), StockAllocation.status == "held"))).all():
        a.status = "released"
        a.released_at = datetime.now(UTC)
        n += 1
    if n:
        await db.flush()
    return n


async def consume_for_delivery(db: AsyncSession, do) -> None:
    """A delivery order uses up what was held for its job."""
    from app.services.stock_sync import ItemIndex
    if not getattr(do, "project_id", None):
        return
    allocs = [a for a in await allocations(db, do.project_id) if a.status == "held"]
    if not allocs:
        return
    idx = ItemIndex((await db.scalars(select(InventoryItem))).all())
    sent: dict = defaultdict(float)
    for line in (do.items or []):
        item = idx.find(line.get("sku"), line.get("description"))
        if item is not None:
            sent[item.id] += float(line.get("qty") or 0)
    for a in allocs:
        left = sent.get(a.item_id, 0.0)
        take = min(outstanding(a), left)
        if take <= EPS:
            continue
        sent[a.item_id] = left - take
        a.delivered_qty = round(float(a.delivered_qty or 0) + take, 4)
        d = dict(a.deliveries or {})
        d[do.number] = round(float(d.get(do.number, 0)) + take, 4)
        a.deliveries = d
        if outstanding(a) <= EPS:
            a.status = "delivered"
    await db.flush()


async def restore_delivery(db: AsyncSession, reference: str) -> None:
    """A withdrawn delivery order puts the hold back, and the HPP booked for
    it comes off with it."""
    jobs = set()
    for a in (await db.scalars(select(StockAllocation).where(
            StockAllocation.status.in_(LIVE)))).all():
        d = dict(a.deliveries or {})
        if reference not in d:
            continue
        a.delivered_qty = round(max(float(a.delivered_qty or 0) - float(d.pop(reference) or 0), 0.0), 4)
        a.deliveries = d
        a.status = "held"
        jobs.add(a.project_id)
    await db.flush()
    from app.services.ledger import sync_allocation_cogs
    for pid in jobs:
        await sync_allocation_cogs(db, pid)


# ── the leftover of a supplier PO ─────────────────────────────────────────────

async def kept_in_stock(db: AsyncSession, po) -> dict[str, float]:
    """What a supplier PO brought in beyond what its job needed, in rupiah per
    stock/HPP account pair: it stays on the shelf, so its value stays in
    Persediaan instead of becoming the job's HPP. 10 bought for a job that
    needs 7 (or 7 less what it took from stock) keeps 3.

    Only lines tied to a request line of a job can be told apart; anything
    else counts as used by the job, as it always did."""
    from app.models.operation import Project
    from app.models.purchasing import SupplierPO
    from app.services.ledger import po_rate
    from app.services.stock_reconcile import _receipted_quantities
    from app.services.stock_sync import ItemIndex

    rate = po_rate(po)
    if rate is None:
        return {}
    got = await _receipted_quantities(db, po)
    if not got:
        return {}
    idx = None
    need_cache: dict = {}
    out: dict[str, float] = defaultdict(float)
    for i, ln in enumerate(po.items or [], 1):
        if not isinstance(ln, dict) or not got.get(i):
            continue
        linked = ln.get("source_pr_id") or po.price_request_id
        prl = ln.get("source_line_no") if ln.get("source_line_no") is not None else ln.get("line_no")
        pid = ln.get("project_id") or (str(po.project_id) if po.project_id else None)
        if not linked or prl is None or not pid:
            continue
        prl = int(prl)
        key = (str(pid), prl)
        if key not in need_cache:
            project = await db.get(Project, UUID(str(pid)))
            if project is None:
                continue
            lines = {l["line_no"]: l for l in await job_lines(db, project)}
            need = lines[prl]["need"] if prl in lines else None
            if need is None:
                need_cache[key] = None
                continue
            need -= (await from_stock_by_line(db, [project.id])).get(prl, 0.0)
            # What earlier orders for the same line already brought in.
            earlier = (await db.scalars(select(SupplierPO).where(
                SupplierPO.id != po.id, SupplierPO.created_at < po.created_at,
                SupplierPO.status.not_in(("cancelled", "rejected", "draft", "pending_approval"))))).all()
            for o in earlier:
                rec = None
                for j, oln in enumerate(o.items or [], 1):
                    if not isinstance(oln, dict):
                        continue
                    opid = oln.get("project_id") or (str(o.project_id) if o.project_id else None)
                    onol = oln.get("source_line_no") if oln.get("source_line_no") is not None else oln.get("line_no")
                    if opid == str(pid) and onol is not None and int(onol) == prl \
                            and (oln.get("source_pr_id") or o.price_request_id):
                        rec = rec if rec is not None else await _receipted_quantities(db, o)
                        need -= float(rec.get(j) or 0)
            need_cache[key] = max(need, 0.0)
        need_left = need_cache[key]
        if need_left is None:
            continue
        received = float(got[i])
        kept = max(received - need_left, 0.0)
        need_cache[key] = max(need_left - received, 0.0)
        if kept <= EPS:
            continue
        unit = float(ln.get("unit_price") or ln.get("unit_cost") or 0)
        if idx is None:
            idx = ItemIndex((await db.scalars(select(InventoryItem))).all())
        item = idx.find(ln.get("sku"), ln.get("description"))
        out[await account_key(db, item)] += kept * unit * rate
    return {k: round(v, 2) for k, v in out.items() if v >= 0.005}


async def account_key(db: AsyncSession, item) -> str:
    """The item's stock/HPP account pair, as receiving keys it."""
    from app.services import item_accounts as ia
    from app.services.ledger import COGS_ACCOUNT, INVENTORY_ACCOUNT, _cogs_account, _usable
    acc = ia.resolved(item, await ia.defaults(db))
    inv = await _usable(db, acc["acc_inventory"], INVENTORY_ACCOUNT)
    cogs = await _usable(db, acc["acc_cogs"], None) or await _cogs_account(db) or COGS_ACCOUNT
    return f"{inv}|{cogs}"
