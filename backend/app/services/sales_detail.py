"""Rincian Penjualan Bersih Barang per Pelanggan — net sales of goods, per
customer, per item, line by line, with the cost of what was sold.

Finance's report from Accurate, rebuilt on this system's own documents:

* **A sale** is an invoice line. An invoice counts once it is issued —
  approved by finance onward (the statuses `SALES_STATUSES` names); drafts
  and invoices still waiting on finance are not sales yet. Its lines are the
  ones it prints: those typed on it, else the customer PO's (as
  `invoice_lines.auto_lines` gives them).
* **Net sales** (Nilai Penjualan) is what the line bills before PPN, after
  the invoice's discount: the lines are scaled to the invoice's DPP
  (`amount`), so they add up to exactly what was invoiced.
* **Down-payment invoices** bill a share of a job, not goods. They are not
  item sales — the goods are sold when the final invoice is issued — so they
  stay out, as they do in Accurate.
* **HPP** (Harga Pokok Penjualan) per line is what the item cost us, per
  unit, times the quantity sold. In order of preference:
    1. what the job's own supplier POs paid for that item (rupiah, at the
       order's rate) — the real cost of the goods sold;
    2. the item's cost on its stock card;
    3. purchasing's costing on the price request.
  Each line says which it used, and a line with none of them is flagged
  rather than shown as costing nothing.
* **Laba kotor** = net sales − HPP.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

SALES_STATUSES = ("approved", "issued", "partial", "overdue", "paid")
COST_SOURCES = {"po": "supplier PO", "item": "stock card", "pr": "price request"}


def _r(x: float) -> float:
    return round(float(x or 0), 2)


async def _invoice_lines(db: AsyncSession, inv) -> list[dict]:
    if inv.items:
        rows = [dict(r) for r in inv.items if isinstance(r, dict)]
    else:
        from app.services.invoice_lines import auto_lines
        rows, _ = await auto_lines(db, inv)
    out = []
    for r in rows:
        try:
            qty = float(r.get("qty") or 0)
            price = float(r.get("unit_price") or 0)
        except (TypeError, ValueError):
            continue
        desc = str(r.get("description") or "").strip()
        if not desc and not qty:
            continue
        out.append({"description": desc or "—", "sku": (str(r.get("sku") or "").strip() or None),
                    "qty": qty, "uom": r.get("uom"), "unit_price": price,
                    "line_no": r.get("line_no")})
    return out


async def _po_costs(db: AsyncSession, project_ids: set) -> dict:
    """Per project: what its supplier POs paid per item, in rupiah —
    {project_id: {"sku": {sku: [qty, idr, names, pos]}, "name": {loose name: [...]}}}.
    `names` are the loose names of the lines pooled under the key and `pos`
    the orders they came from: a SKU carried by lines for two different
    parts is ambiguous, and must not average their prices together."""
    from app.models.purchasing import SupplierPO
    from app.services.stock_sync import loose_key
    def bucket():
        return [0.0, 0.0, set(), set()]
    out: dict = defaultdict(lambda: {"sku": defaultdict(bucket), "name": defaultdict(bucket)})
    if not project_ids:
        return out
    ids = list(project_ids)
    conds = [SupplierPO.project_id.in_(ids)]
    for pid in ids:
        conds.append(SupplierPO.project_ids.contains([str(pid)]))
    pos = (await db.scalars(select(SupplierPO).where(
        or_(*conds), SupplierPO.status.not_in(("cancelled", "rejected", "draft", "pending_approval"))
    ))).all()
    for po in pos:
        cur = (po.currency or "IDR").upper()
        rate = 1.0 if cur == "IDR" else (float(po.fx_rate) if po.fx_rate else None)
        if rate is None:
            continue                         # a foreign order with no rate can't be costed in rupiah
        for ln in (po.items or []):
            if not isinstance(ln, dict):
                continue
            pid = ln.get("project_id") or (str(po.project_id) if po.project_id else None)
            if not pid or pid not in {str(x) for x in project_ids}:
                continue
            try:
                qty = float(ln.get("qty") or 0)
                price = float(ln.get("unit_price") or 0)
            except (TypeError, ValueError):
                continue
            if qty <= 0 or price <= 0:
                continue
            idr = qty * price * rate
            book = out[pid]
            key = loose_key(ln.get("description") or ln.get("name"))
            if ln.get("sku"):
                b = book["sku"][str(ln["sku"]).strip().upper()]
                b[0] += qty; b[1] += idr; b[2].add(key); b[3].add(po.number)
            if key:
                b = book["name"][key]
                b[0] += qty; b[1] += idr; b[2].add(key); b[3].add(po.number)
    return out


async def _pr_costs(db: AsyncSession, projects: dict) -> dict:
    """Per project: purchasing's costing on its price request, per unit —
    {project_id: {"sku": {sku: unit}, "name": {loose name: unit}}}."""
    from app.models.price_request import PriceRequest
    from app.services.stock_sync import loose_key
    out: dict = {}
    pr_ids = {p.price_request_id for p in projects.values() if p.price_request_id}
    prs = {p.id: p for p in (await db.scalars(select(PriceRequest).where(
        PriceRequest.id.in_(pr_ids))))} if pr_ids else {}
    for pid, proj in projects.items():
        pr = prs.get(proj.price_request_id)
        if not pr:
            continue
        book = {"sku": {}, "name": {}}
        for it in (pr.items or []):
            try:
                cost = float(it.get("cost_price") or 0)
            except (TypeError, ValueError):
                continue
            if cost <= 0:
                continue
            if it.get("sku"):
                book["sku"][str(it["sku"]).strip().upper()] = cost
            k = loose_key(it.get("description"))
            if k:
                book["name"][k] = cost
        out[str(pid)] = book
    return out


async def build(db: AsyncSession, start: date, end: date, *,
                customer_id=None, q: str | None = None) -> dict:
    """The report for invoices issued from `start` to `end` (both included)."""
    from app.models.crm import Customer
    from app.models.finance import Invoice
    from app.models.inventory import InventoryItem
    from app.models.operation import Project
    from app.services.stock_sync import ItemIndex, loose_key

    stmt = select(Invoice).where(Invoice.status.in_(SALES_STATUSES),
                                 Invoice.type != "dp",
                                 Invoice.issue_date >= start, Invoice.issue_date <= end)
    if customer_id:
        stmt = stmt.where(Invoice.customer_id == customer_id)
    invs = (await db.scalars(stmt.order_by(Invoice.issue_date.asc(), Invoice.number.asc()))).all()

    custs = {c.id: c for c in (await db.scalars(select(Customer).where(
        Customer.id.in_({i.customer_id for i in invs}))))} if invs else {}
    projects = {str(p.id): p for p in (await db.scalars(select(Project).where(
        Project.id.in_({i.project_id for i in invs if i.project_id}))))} if invs else {}
    po_cost = await _po_costs(db, {p.id for p in projects.values()})
    pr_cost = await _pr_costs(db, projects)
    items = (await db.scalars(select(InventoryItem))).all()
    idx = ItemIndex(items)
    from app.models.customer_po import CustomerPO
    cpo_nos = {c.id: c.number for c in (await db.scalars(select(CustomerPO).where(
        CustomerPO.id.in_({i.customer_po_id for i in invs if i.customer_po_id}))))} if invs else {}

    # Every word typed must appear somewhere in the item's code or name.
    words = [w for w in (q or "").lower().split() if w]
    by_cust: dict = {}
    uncosted = 0
    for inv in invs:
        lines = await _invoice_lines(db, inv)
        gross = sum(l["qty"] * l["unit_price"] for l in lines)
        billed = float(inv.amount or 0)
        # Scale the lines to what the invoice bills before PPN, so a discount
        # comes off each line in proportion and the lines add up to the DPP.
        factor = (billed / gross) if gross > 0 else 0.0
        if not lines or gross <= 0:
            lines = [{"description": "(no item lines)", "sku": None, "qty": 0.0, "uom": None,
                      "unit_price": 0.0, "line_no": None, "_whole": billed}]
        pid = str(inv.project_id) if inv.project_id else None
        proj = projects.get(pid) if pid else None
        cust = custs.get(inv.customer_id)
        ck = str(inv.customer_id)
        c = by_cust.setdefault(ck, {
            "customer_id": ck,
            "code": (cust.external_code or cust.sku_code) if cust else None,
            "name": cust.company_name if cust else "—",
            "items": {}, "qty": 0.0, "sales": 0.0, "cost": 0.0, "profit": 0.0,
        })
        for ln in lines:
            # The SKU first, the name when there is no SKU or it names nothing.
            # (Old documents carrying codes from before a reorganize are
            # brought up to date by sku_codes.sync_document_codes.)
            item = idx.find(ln["sku"], ln["description"]) if (ln["sku"] or ln["description"]) else None
            code = (item.sku if item else None) or ln["sku"]
            name = (item.name if item else None) or ln["description"]
            hay = f"{code or ''} {name} {ln['description']}".lower()
            if words and not all(w in hay for w in words):
                continue
            sales = ln.get("_whole", ln["qty"] * ln["unit_price"] * factor)
            # HPP per unit: the job's own supplier POs, else the stock card,
            # else the price request's costing.
            unit, source, refs = None, None, []
            book = po_cost.get(pid) if pid else None
            # By SKU, then by name. A SKU carried by supplier PO lines for two
            # different parts is ambiguous — their prices aren't averaged;
            # the name decides instead.
            for key, kind in ((str(code or "").upper(), "sku"), (str(ln["sku"] or "").upper(), "sku"),
                              (loose_key(ln["description"]), "name"), (loose_key(name), "name")):
                if not (book and key and key in book[kind] and book[kind][key][0] > 0):
                    continue
                qn, idr, names, pos = book[kind][key]
                if kind == "sku" and len(names - {""}) > 1:
                    continue
                unit, source, refs = idr / qn, "po", sorted(pos)
                break
            if unit is None and item is not None and float(item.unit_cost or 0) > 0:
                cur = (item.cost_currency or "IDR").upper()
                rate = 1.0 if cur == "IDR" else (float(item.cost_fx_rate) if item.cost_fx_rate else None)
                if rate is not None:
                    unit, source = float(item.unit_cost) * rate, "item"
            if unit is None and pid in pr_cost:
                pb = pr_cost[pid]
                for key, kind in ((str(code or "").upper(), "sku"), (loose_key(ln["description"]), "name")):
                    if key and key in pb[kind]:
                        unit, source = pb[kind][key], "pr"
                        break
            cost = (unit or 0.0) * ln["qty"]
            if unit is None and ln["qty"] > 0:
                uncosted += 1
            ik = code or f"~{loose_key(name)}"
            it = c["items"].setdefault(ik, {"code": code, "name": name, "rows": [],
                                            "qty": 0.0, "sales": 0.0, "cost": 0.0, "profit": 0.0})
            note = " · ".join(x for x in (
                proj.code if proj else None, cpo_nos.get(inv.customer_po_id),
                ln["description"] if ln["description"] != name else None) if x)
            row = {"invoice_id": str(inv.id), "number": inv.number, "date": inv.issue_date,
                   "note": note or None, "type": "Faktur Penjualan",
                   "qty": ln["qty"], "uom": ln["uom"], "sales": _r(sales), "cost": _r(cost),
                   "profit": _r(sales - cost), "cost_source": source,
                   # The supplier POs the cost came from, to check it against.
                   "cost_ref": refs,
                   "unit_cost": _r(unit) if unit is not None else None}
            it["rows"].append(row)
            for k in ("qty", "sales", "cost", "profit"):
                it[k] += row[k]
                c[k] += row[k]

    customers = []
    tot = {"qty": 0.0, "sales": 0.0, "cost": 0.0, "profit": 0.0}
    for c in sorted(by_cust.values(), key=lambda x: (x["code"] or "~", x["name"])):
        its = sorted(c["items"].values(), key=lambda x: (x["code"] or "~", x["name"]))
        if not its:
            continue
        for it in its:
            for k in ("qty", "sales", "cost", "profit"):
                it[k] = _r(it[k])
        for k in ("qty", "sales", "cost", "profit"):
            c[k] = _r(c[k]); tot[k] += c[k]
        c["items"] = its
        customers.append(c)
    margin = (tot["profit"] / tot["sales"] * 100) if tot["sales"] else None
    return {"from": start, "to": end, "customers": customers,
            "totals": {k: _r(v) for k, v in tot.items()},
            "margin_pct": round(margin, 1) if margin is not None else None,
            "uncosted_lines": uncosted, "invoices": len(invs)}
