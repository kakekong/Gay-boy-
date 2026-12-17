"""Home pages for finance ("Money desk") and admin ("Paperwork desk").

Same shape as the buying desk: one function per desk builds every list in
full (`_finance_facts`, `_admin_facts`), and every figure on the page is
counted or totalled from one of those lists. The page shows the first rows of
each; `/detail` returns them all, so the page a tile opens has exactly the
rows that make up the tile.

The rules are the ones the existing screens use:

- Receivables: invoices in OUTSTANDING_INVOICE_STATUSES with money still
  owed after payments, aged by due date into the Rekap Piutang buckets.
- A delivery order is *released* when finance approves it (`approved_at`),
  the signed copy is *back* when admin uploads the proof (an attachment
  labelled `[proof]`), and finance *verifies* that proof (`verified_at`).
- A job is *ready to invoice* once it has a delivery order and no final or
  single invoice (a rejected one does not count: it is replaced).
- Work orders on the board are the open ones (`completed_at` empty) on jobs
  that have not been delivered, the same set the Operation board shows.
"""
from collections import defaultdict
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.role_dashboards import _today
from app.core.db import get_db
from app.core.permissions import Role, require
from app.models.attachment import Attachment
from app.models.commission import CommissionClaim
from app.models.crm import Customer
from app.models.customer_po import CustomerPO
from app.models.finance import OUTSTANDING_INVOICE_STATUSES, Invoice, Payment
from app.models.operation import DeliveryOrder, Project, WorkOrder
from app.models.user import User

router = APIRouter()

AGING = ["current", "1-30", "31-60", "61-90", "90+"]
WO_STAGES = ["receiving", "warehousing", "qc", "packaging", "delivery"]
DP_WAITING = ("pending_finance", "pending_payment_confirm")
NOT_ON_BOARD = ("delivered", "paid", "closed")
DONE_PROJECT = ("delivered", "invoiced", "paid", "closed")


def _bucket(days_overdue: int | None) -> str:
    if days_overdue is None or days_overdue <= 0:
        return "current"
    if days_overdue <= 30:
        return "1-30"
    if days_overdue <= 60:
        return "31-60"
    if days_overdue <= 90:
        return "61-90"
    return "90+"


def _age(a: datetime | date | None, today: date) -> int | None:
    if a is None:
        return None
    d = a.date() if isinstance(a, datetime) else a
    return max(0, (today - d).days)


def _month_bounds(today: date) -> tuple[date, date, date]:
    """First day of this month, of last month, and of next month."""
    start = today.replace(day=1)
    prev = (start.replace(year=start.year - 1, month=12) if start.month == 1
            else start.replace(month=start.month - 1))
    nxt = (start.replace(year=start.year + 1, month=1) if start.month == 12
           else start.replace(month=start.month + 1))
    return start, prev, nxt


def _total(rows: list[dict], key: str) -> float:
    return round(sum(float(r.get(key) or 0) for r in rows), 2)


async def _names(db: AsyncSession, model, ids, attr: str) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {r.id: getattr(r, attr) for r in (await db.scalars(
        select(model).where(model.id.in_(ids)))).all()}


async def _proof_ids(db: AsyncSession, do_ids) -> set:
    """Delivery orders that have the signed copy / shipping proof uploaded."""
    do_ids = list(do_ids)
    if not do_ids:
        return set()
    return set((await db.scalars(select(Attachment.owner_id).where(
        Attachment.owner_type == "delivery_order",
        Attachment.description == "[proof]",
        Attachment.owner_id.in_(do_ids)))).all())


async def _open_dos(db: AsyncSession) -> list[tuple[DeliveryOrder, Project]]:
    """Delivery orders not yet delivered, on jobs that still exist."""
    return list((await db.execute(
        select(DeliveryOrder, Project)
        .join(Project, DeliveryOrder.project_id == Project.id)
        .where(Project.is_deleted.is_(False), DeliveryOrder.status != "delivered")
        .order_by(DeliveryOrder.created_at.asc()))).all())


# ─── Finance ────────────────────────────────────────────────────────────────

async def _finance_facts(db: AsyncSession, today: date) -> dict:
    from app.api.v1.endpoints.finance import list_payables
    from app.services import financials as fin

    m_start, m_prev, m_next = _month_bounds(today)

    # Every invoice the desk talks about, in one read.
    invs = (await db.scalars(select(Invoice).where(Invoice.status.in_(
        (*OUTSTANDING_INVOICE_STATUSES, "pending_finance", "paid"))))).all()
    custs = {c.id: c for c in (await db.scalars(select(Customer).where(
        Customer.id.in_({i.customer_id for i in invs} or {None})))).all()}
    reps = await _names(db, User, {c.sales_pic_id for c in custs.values()}, "full_name")
    projs = await _names(db, Project, {i.project_id for i in invs}, "code")
    paid = dict((await db.execute(
        select(Payment.invoice_id, func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.invoice_id.in_([i.id for i in invs] or [None]))
        .group_by(Payment.invoice_id))).all())

    def inv_row(i: Invoice) -> dict:
        c = custs.get(i.customer_id)
        return {
            "id": str(i.id), "number": i.number, "link": f"/invoices/{i.id}",
            "customer": c.company_name if c else None,
            "rep": reps.get(c.sales_pic_id) if c else None,
            "project": projs.get(i.project_id),
            "type": i.type, "status": i.status,
            "issue_date": i.issue_date, "due_date": i.due_date,
            "total": float(i.total or 0), "paid": float(paid.get(i.id) or 0),
        }

    to_approve = []
    receivables = []
    faktur = []
    for i in sorted(invs, key=lambda x: (x.created_at or datetime.min.replace(tzinfo=UTC))):
        if i.status == "pending_finance":
            r = inv_row(i)
            r["days"] = _age(i.created_at, today)
            to_approve.append(r)
            continue
        if i.faktur_pajak_status == "pending":
            r = inv_row(i)
            r["days"] = _age(i.approved_at, today)
            faktur.append(r)
        if i.status in OUTSTANDING_INVOICE_STATUSES:
            out = round(float(i.total or 0) - float(paid.get(i.id) or 0), 2)
            if out <= 0.004:
                continue
            r = inv_row(i)
            over = (today - i.due_date).days if i.due_date else None
            r["outstanding"] = out
            r["days_overdue"] = over if (over or 0) > 0 else 0
            r["bucket"] = _bucket(over)
            receivables.append(r)
    receivables.sort(key=lambda r: (-r["days_overdue"], -r["outstanding"]))
    overdue = sorted([r for r in receivables if r["days_overdue"] > 30],
                     key=lambda r: -r["outstanding"])
    aging = {b: round(sum(r["outstanding"] for r in receivables if r["bucket"] == b), 2)
             for b in AGING}

    # Delivery orders: release the sheet, then verify the proof that comes back.
    dos = await _open_dos(db)
    proofs = await _proof_ids(db, [d.id for d, _ in dos])
    do_custs = await _names(db, Customer, {p.customer_id for _, p in dos}, "company_name")

    def do_row(d: DeliveryOrder, p: Project, since) -> dict:
        return {"id": str(d.id), "number": d.number, "link": f"/deliveries/{d.id}",
                "project": p.code, "project_id": str(p.id),
                "customer": do_custs.get(p.customer_id),
                "items": len(d.items or []), "days": _age(since, today)}

    to_release = [do_row(d, p, d.created_at) for d, p in dos if d.approved_at is None]
    to_verify = [do_row(d, p, d.updated_at) for d, p in dos
                 if d.approved_at is not None and d.id in proofs and d.verified_at is None]

    # Down-payment customer POs waiting on finance.
    pos = (await db.scalars(select(CustomerPO).where(CustomerPO.status.in_(DP_WAITING))
                            .order_by(CustomerPO.created_at.asc()))).all()
    po_custs = await _names(db, Customer, {p.customer_id for p in pos}, "company_name")
    dp = [{"id": str(p.id), "number": p.number, "link": f"/customer-pos/{p.id}",
           "customer": po_custs.get(p.customer_id), "total": float(p.total or 0),
           "status": p.status, "days": _age(p.created_at, today)} for p in pos]

    # Commission claims finance still has to act on (as the sidebar badge).
    claims = (await db.scalars(select(CommissionClaim).where(
        CommissionClaim.status.in_(("pending", "approved")))
        .order_by(CommissionClaim.created_at.asc()))).all()
    who = await _names(db, User, {c.beneficiary_id for c in claims}, "full_name")
    cproj = await _names(db, Project, {c.project_id for c in claims}, "code")
    commission = [{"id": str(c.id), "link": f"/projects/{c.project_id}",
                   "rep": who.get(c.beneficiary_id), "project": cproj.get(c.project_id),
                   "amount": float(c.amount or 0), "status": c.status,
                   "days": _age(c.created_at, today)} for c in claims]

    # Cash held now, per Cash & Bank account (the Kas & Bank figures).
    cash = await fin.cash_summary(db, m_start, today)
    cash_rows = [{"id": h["account_no"], "account_no": h["account_no"], "name": h["name"],
                  "balance": h["balance"], "link": f"/accounts/{h['account_no']}/ledger"}
                 for h in cash["held"]]

    # Money received this month and last, payment by payment.
    pays = (await db.execute(
        select(Payment, Invoice).join(Invoice, Payment.invoice_id == Invoice.id)
        .where(func.coalesce(Payment.paid_at, Payment.created_at) >= datetime.combine(m_prev, datetime.min.time(), UTC))
        .order_by(func.coalesce(Payment.paid_at, Payment.created_at).desc()))).all()
    pay_custs = await _names(db, Customer, {i.customer_id for _, i in pays}, "company_name")
    collected, collected_prev = [], []
    for pmt, i in pays:
        when = pmt.paid_at or pmt.created_at
        d = when.date() if isinstance(when, datetime) else when
        row = {"id": str(pmt.id), "number": i.number, "link": f"/invoices/{i.id}",
               "customer": pay_custs.get(i.customer_id), "amount": float(pmt.amount or 0),
               "date": d, "reference": pmt.reference}
        if m_start <= d < m_next:
            collected.append(row)
        elif m_prev <= d < m_start:
            collected_prev.append(row)

    # What we owe suppliers for goods received (the Hutang list).
    owed = await list_payables(show="owed", db=db)
    payables = [{"id": r["po_id"], "number": r["po_number"], "link": f"/purchase-orders/{r['po_id']}",
                 "supplier": r["supplier_name"], "outstanding": r["outstanding"],
                 "status": r["status"], "received_at": r.get("last_received_at"),
                 "supplier_invoices": len(r.get("supplier_invoices") or [])}
                for r in owed["items"] if r["outstanding"] > 0.004]
    payables.sort(key=lambda r: -r["outstanding"])

    return {
        "as_of": today, "period": f"{today:%Y-%m}",
        "to_approve": to_approve, "to_release": to_release, "to_verify": to_verify,
        "dp": dp, "commission": commission, "faktur": faktur,
        "receivables": receivables, "overdue": overdue, "aging": aging,
        "cash": cash_rows, "collected": collected, "collected_prev": collected_prev,
        "payables": payables,
    }


def _finance_figures(f: dict) -> dict:
    """Every number on the money desk, each the count or total of its list."""
    return {
        "doors": {
            "to_approve": {"n": len(f["to_approve"]), "value": _total(f["to_approve"], "total")},
            "to_release": {"n": len(f["to_release"])},
            "to_verify": {"n": len(f["to_verify"])},
            "dp": {"n": len(f["dp"]), "value": _total(f["dp"], "total")},
            "commission": {"n": len(f["commission"]), "value": _total(f["commission"], "amount"),
                           "approved": sum(1 for c in f["commission"] if c["status"] == "approved")},
            "faktur": {"n": len(f["faktur"])},
        },
        "kpis": {
            "cash": _total(f["cash"], "balance"), "cash_accounts": len(f["cash"]),
            "receivables": _total(f["receivables"], "outstanding"),
            "receivables_n": len(f["receivables"]),
            "overdue": _total(f["overdue"], "outstanding"), "overdue_n": len(f["overdue"]),
            "collected": _total(f["collected"], "amount"), "collected_n": len(f["collected"]),
            "collected_prev": _total(f["collected_prev"], "amount"),
            "payables": _total(f["payables"], "outstanding"), "payables_n": len(f["payables"]),
        },
    }


FINANCE_LISTS = ("to_approve", "overdue", "payables", "to_release", "to_verify")


@router.get("/finance")
async def finance_dashboard(
    db: AsyncSession = Depends(get_db),
    _me: User = Depends(require(Role.FINANCE, Role.DIRECTOR, Role.MANAGER)),
    limit: int = Query(6, ge=1, le=1000, description="Rows per list"),
):
    f = await _finance_facts(db, _today())
    out = {"as_of": f["as_of"], "period": f["period"], "aging": f["aging"],
           **_finance_figures(f)}
    for k in FINANCE_LISTS:
        out[k] = f[k][:limit]
        out[f"{k}_total"] = len(f[k])
    return out


@router.get("/finance/detail")
async def finance_detail(
    db: AsyncSession = Depends(get_db),
    _me: User = Depends(require(Role.FINANCE, Role.DIRECTOR, Role.MANAGER)),
):
    """Every list behind the money desk, in full, with the same figures."""
    f = await _finance_facts(db, _today())
    return {**f, **_finance_figures(f)}


# ─── Admin ──────────────────────────────────────────────────────────────────

async def _admin_facts(db: AsyncSession, today: date) -> dict:
    m_start, _m_prev, m_next = _month_bounds(today)

    projects = (await db.scalars(select(Project).where(Project.is_deleted.is_(False)))).all()
    by_id = {p.id: p for p in projects}
    cust = await _names(db, Customer, {p.customer_id for p in projects}, "company_name")

    all_dos = (await db.scalars(select(DeliveryOrder).where(
        DeliveryOrder.project_id.in_(list(by_id) or [None]))
        .order_by(DeliveryOrder.created_at.asc()))).all()
    dos_by_project: dict = defaultdict(list)
    for d in all_dos:
        dos_by_project[d.project_id].append(d)
    billed = set((await db.scalars(select(Invoice.project_id).where(
        Invoice.project_id.is_not(None), Invoice.type.in_(("final", "single")),
        Invoice.status != "rejected"))).all())

    def job(p: Project) -> dict:
        return {"project": p.code, "project_id": str(p.id), "customer": cust.get(p.customer_id),
                "status": p.status, "value": float(p.po_value or 0)}

    # QC passed, nothing raised to ship it on yet.
    to_ship = [{**job(p), "id": str(p.id), "link": f"/projects/{p.id}",
                "days": _age(p.qc_passed_at, today)}
               for p in projects
               if p.qc_decision == "pass" and p.status not in DONE_PROJECT
               and not dos_by_project.get(p.id)]
    to_ship.sort(key=lambda r: -(r["days"] or 0))

    # Shipped on a delivery order, not billed yet.
    to_invoice = []
    for p in projects:
        dl = dos_by_project.get(p.id)
        if not dl or p.id in billed:
            continue
        first = dl[0]
        to_invoice.append({**job(p), "id": str(p.id), "link": f"/projects/{p.id}",
                           "do_number": first.number, "days": _age(first.created_at, today),
                           "delivered": all(d.status == "delivered" for d in dl)})
    to_invoice.sort(key=lambda r: -(r["days"] or 0))

    open_dos = [d for d in all_dos if d.status != "delivered"]
    proofs = await _proof_ids(db, [d.id for d in open_dos])

    def do_row(d: DeliveryOrder, since) -> dict:
        p = by_id[d.project_id]
        return {"id": str(d.id), "number": d.number, "link": f"/deliveries/{d.id}",
                "project": p.code, "project_id": str(p.id), "customer": cust.get(p.customer_id),
                "courier": d.courier, "days": _age(since, today)}

    # Released and sent, signed copy not back.
    proof_due = sorted([do_row(d, d.approved_at) for d in open_dos
                        if d.approved_at is not None and d.id not in proofs],
                       key=lambda r: -(r["days"] or 0))

    # Waiting on finance: the sheet to release, the proof to verify, the
    # invoice to approve.
    with_finance = (
        [{**do_row(d, d.created_at), "kind": "release"} for d in open_dos if d.approved_at is None]
        + [{**do_row(d, d.updated_at), "kind": "verify"} for d in open_dos
           if d.approved_at is not None and d.id in proofs and d.verified_at is None])
    pend = (await db.scalars(select(Invoice).where(Invoice.status == "pending_finance")
                             .order_by(Invoice.created_at.asc()))).all()
    cust |= await _names(db, Customer, {i.customer_id for i in pend} - set(cust), "company_name")
    for i in pend:
        p = by_id.get(i.project_id)
        with_finance.append({
            "id": str(i.id), "number": i.number, "link": f"/invoices/{i.id}",
            "project": p.code if p else None, "project_id": str(p.id) if p else None,
            "customer": cust.get(i.customer_id),
            "kind": "invoice", "total": float(i.total or 0), "days": _age(i.created_at, today)})
    with_finance.sort(key=lambda r: -(r["days"] or 0))

    # The operation board: open work orders by stage.
    wos = (await db.scalars(select(WorkOrder).where(
        WorkOrder.completed_at.is_(None),
        WorkOrder.project_id.in_([p.id for p in projects if p.status not in NOT_ON_BOARD] or [None]))
        .order_by(WorkOrder.created_at.asc()))).all()
    work_orders = [{
        "id": str(w.id), "code": w.code, "stage": w.stage,
        "link": f"/projects/{w.project_id}",
        **job(by_id[w.project_id]),
        "target": by_id[w.project_id].target_delivery,
        "days": _age(w.started_at or w.created_at, today),
    } for w in wos]

    # This month's output: delivery orders delivered, invoices issued.
    delivered = sorted([do_row(d, d.delivered_at) | {"date": d.delivered_at}
                        for d in all_dos if d.status == "delivered" and d.delivered_at
                        and m_start <= d.delivered_at.date() < m_next],
                       key=lambda r: r["date"], reverse=True)
    issued = (await db.scalars(select(Invoice).where(
        Invoice.issue_date >= m_start, Invoice.issue_date < m_next,
        Invoice.status != "rejected").order_by(Invoice.issue_date.desc()))).all()
    icust = await _names(db, Customer, {i.customer_id for i in issued}, "company_name")
    invoiced = [{"id": str(i.id), "number": i.number, "link": f"/invoices/{i.id}",
                 "customer": icust.get(i.customer_id),
                 "project": by_id[i.project_id].code if i.project_id in by_id else None,
                 "type": i.type, "status": i.status, "date": i.issue_date,
                 "total": float(i.total or 0)} for i in issued]

    return {
        "as_of": today, "period": f"{today:%Y-%m}",
        "to_ship": to_ship, "to_invoice": to_invoice, "proof_due": proof_due,
        "with_finance": with_finance, "work_orders": work_orders,
        "delivered": delivered, "invoiced": invoiced,
    }


def _admin_figures(f: dict) -> dict:
    board = {s: [w for w in f["work_orders"] if w["stage"] == s] for s in WO_STAGES}
    return {
        "doors": {
            "to_ship": {"n": len(f["to_ship"])},
            "to_invoice": {"n": len(f["to_invoice"]), "value": _total(f["to_invoice"], "value")},
            "proof_due": {"n": len(f["proof_due"]),
                          "oldest_days": max((r["days"] or 0 for r in f["proof_due"]), default=None)},
            "with_finance": {"n": len(f["with_finance"])},
        },
        "kpis": {
            "work_orders": len(f["work_orders"]),
            "delivered": len(f["delivered"]),
            "invoiced": _total(f["invoiced"], "total"), "invoiced_n": len(f["invoiced"]),
        },
        "board": [{"stage": s, "n": len(board[s]), "rows": board[s][:5]} for s in WO_STAGES],
    }


ADMIN_LISTS = ("to_ship", "to_invoice", "proof_due", "with_finance")


@router.get("/admin")
async def admin_dashboard(
    db: AsyncSession = Depends(get_db),
    _me: User = Depends(require(Role.ADMIN, Role.DIRECTOR, Role.MANAGER)),
    limit: int = Query(6, ge=1, le=1000, description="Rows per list"),
):
    f = await _admin_facts(db, _today())
    out = {"as_of": f["as_of"], "period": f["period"], **_admin_figures(f)}
    for k in ADMIN_LISTS:
        out[k] = f[k][:limit]
        out[f"{k}_total"] = len(f[k])
    return out


@router.get("/admin/detail")
async def admin_detail(
    db: AsyncSession = Depends(get_db),
    _me: User = Depends(require(Role.ADMIN, Role.DIRECTOR, Role.MANAGER)),
):
    """Every list behind the paperwork desk, in full, with the same figures."""
    f = await _admin_facts(db, _today())
    return {**f, **_admin_figures(f)}
