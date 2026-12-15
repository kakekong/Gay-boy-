"""Home dashboards per role: the director's cockpit and purchasing's buying desk.

Each answers two questions for one person: what is waiting on *me*, and how
is my part of the business going. Every number links to the list behind it,
and every rule here is the same rule the list pages use, so a door that says
"6 quotations to approve" opens a page with six rows.

"Going cold" (director's team table) — a quotation the customer has (approved,
or the legacy "sent") with no real contact on its customer for 14+ days:

- The clock runs from the last *real* contact with the customer: an activity a
  person logged (calls, visits, WhatsApp in or out, follow-ups, notes), a new
  price request, or a customer PO. Automatic entries do not count — exporting
  the PDF writes an "export" activity, and a handover writes "assignment".
- With no contact since the quote was approved, it runs from the approval.
- Won / lost / superseded quotes are not watched; they leave at once.
- 14–29 days is "going cold", 30+ is "cold". Nothing is closed automatically.
"""
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.permissions import Role, require
from app.models.approval import ApprovalRequest
from app.models.crm import Activity, Customer
from app.models.customer_po import CustomerPO
from app.models.finance import OUTSTANDING_INVOICE_STATUSES, Invoice, Payment
from app.models.operation import Project, WorkOrder
from app.models.price_request import PriceRequest
from app.models.purchasing import Supplier, SupplierPO, SupplierPriceRequest
from app.models.quotation import Quotation
from app.models.sales_target import SalesTarget
from app.models.user import User

router = APIRouter()

# Activities the system writes by itself. They say nothing about whether
# anyone spoke to the customer, so they never reset the going-cold clock.
AUTO_ACTIVITY = ("export", "assignment", "purchase_request")
OPEN_QUOTE = ("approved", "sent")
GOING_COLD_DAYS = 14
COLD_DAYS = 30
DONE_PROJECT = ("delivered", "invoiced", "paid", "closed")
QUOTE_APPROVAL_TYPES = ("quotation", "discount", "quotation_edit")
STAGE_NAMES = {"production": "production", "qc": "QC", "packaging": "packaging"}


def _today() -> date:
    try:
        return datetime.now(ZoneInfo(settings.TIMEZONE)).date()
    except Exception:                                     # pragma: no cover
        return date.today()


def _months_back(today: date, n: int) -> list[str]:
    """The last `n` periods as YYYY-MM, oldest first, ending with this month."""
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def _days(a: datetime | None, now: datetime) -> int | None:
    if a is None:
        return None
    if a.tzinfo is None:
        a = a.replace(tzinfo=UTC)
    return max(0, (now - a).days)


# ─── Going cold ──────────────────────────────────────────────────────────────

async def last_contact_by_customer(db: AsyncSession, customer_ids) -> dict:
    """The latest real contact per customer (see module docstring)."""
    ids = list({c for c in customer_ids if c})
    if not ids:
        return {}
    out: dict = {}

    def bump(cid, at):
        if at is None:
            return
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        if cid not in out or at > out[cid]:
            out[cid] = at

    for cid, at in (await db.execute(
            select(Activity.customer_id, func.max(Activity.occurred_at))
            .where(Activity.customer_id.in_(ids), Activity.type.notin_(AUTO_ACTIVITY))
            .group_by(Activity.customer_id))).all():
        bump(cid, at)
    for cid, at in (await db.execute(
            select(PriceRequest.customer_id, func.max(PriceRequest.created_at))
            .where(PriceRequest.customer_id.in_(ids), PriceRequest.is_deleted.is_(False))
            .group_by(PriceRequest.customer_id))).all():
        bump(cid, at)
    for cid, at in (await db.execute(
            select(CustomerPO.customer_id, func.max(CustomerPO.created_at))
            .where(CustomerPO.customer_id.in_(ids))
            .group_by(CustomerPO.customer_id))).all():
        bump(cid, at)
    return out


async def watched_quotes(db: AsyncSession, now: datetime) -> list[dict]:
    """Every open quotation with its days since real contact."""
    rows = (await db.execute(
        select(Quotation, Customer)
        .join(Customer, Customer.id == Quotation.customer_id)
        .where(Quotation.status.in_(OPEN_QUOTE), Quotation.is_deleted.is_(False),
               Customer.is_deleted.is_(False), Customer.is_active.is_(True))
    )).all()
    if not rows:
        return []
    qids = [q.id for q, _ in rows]
    approved_at = dict((await db.execute(
        select(ApprovalRequest.target_id, func.max(ApprovalRequest.decided_at))
        .where(ApprovalRequest.target_type.in_(QUOTE_APPROVAL_TYPES),
               ApprovalRequest.target_id.in_(qids),
               ApprovalRequest.status == "approved")
        .group_by(ApprovalRequest.target_id))).all())
    contact = await last_contact_by_customer(db, [c.id for _, c in rows])
    out = []
    for q, c in rows:
        start = approved_at.get(q.id) or q.created_at
        if start is not None and start.tzinfo is None:
            start = start.replace(tzinfo=UTC)
        last = contact.get(c.id)
        since = max(x for x in (start, last) if x is not None) if (start or last) else None
        days = _days(since, now) or 0
        out.append({
            "id": str(q.id), "number": q.number, "customer": c.company_name,
            "customer_id": str(c.id), "rep_id": str(c.sales_pic_id) if c.sales_pic_id else None,
            "total": float(q.total or 0), "days": days,
            "state": "cold" if days >= COLD_DAYS else "going_cold" if days >= GOING_COLD_DAYS else "warm",
        })
    return out


# ─── Director ────────────────────────────────────────────────────────────────
#
# Every figure on the cockpit is the total of a list, and the list is what the
# figure's own page shows. Both are worked out once, in `_director_facts`, so a
# tile that says "Rp 1,2 M won" opens a page whose rows add up to Rp 1,2 M.

async def _director_facts(db: AsyncSession, now: datetime, today: date) -> dict:
    month_start = today.replace(day=1)
    periods = _months_back(today, 6)
    this_period = periods[-1]
    days_in_month = ((month_start + timedelta(days=32)).replace(day=1) - month_start).days

    customers = {c.id: c for c in (await db.scalars(select(Customer))).all()}
    reps = (await db.scalars(select(User).where(User.role == "sales", User.is_active.is_(True))
                             .order_by(User.full_name))).all()
    user_names = dict((await db.execute(select(User.id, User.full_name))).all())

    def cust(cid):
        c = customers.get(cid)
        return c.company_name if c else None

    def rep_of(cid):
        c = customers.get(cid)
        return c.sales_pic_id if c else None

    def rep_fields(cid) -> dict:
        r = rep_of(cid)
        return {"rep_id": str(r) if r else None, "rep": user_names.get(r) if r else None}

    # ── Won: jobs by the month of their customer PO ──
    projects = (await db.scalars(select(Project).where(Project.is_deleted.is_(False)))).all()
    won = []
    for p in projects:
        d = p.po_date or (p.created_at.date() if p.created_at else today)
        per = f"{d.year:04d}-{d.month:02d}"
        if per in periods:
            won.append({"id": str(p.id), "code": p.code, "customer": cust(p.customer_id),
                        "customer_id": str(p.customer_id) if p.customer_id else None,
                        **rep_fields(p.customer_id), "value": float(p.po_value or 0),
                        "date": d, "period": per, "status": p.status, "link": f"/projects/{p.id}"})
    won.sort(key=lambda r: (r["date"], r["code"] or ""), reverse=True)

    targets = (await db.execute(
        select(SalesTarget.user_id, SalesTarget.period, SalesTarget.target_amount)
        .where(SalesTarget.period.in_(periods)))).all()
    target_by_period: dict = defaultdict(float)
    target_by_rep: dict = {}
    target_by_rep_period: dict = defaultdict(float)
    for uid, per, amt in targets:
        target_by_period[per] += float(amt or 0)
        target_by_rep_period[(str(uid), per)] += float(amt or 0)
        if per == this_period:
            target_by_rep[str(uid)] = float(amt or 0)

    # ── Pipeline: open quotations with the customer ──
    quotes = await watched_quotes(db, now)
    for q in quotes:
        q["rep"] = user_names.get(UUID(q["rep_id"])) if q["rep_id"] else None
        q["link"] = f"/quotations/{q['id']}"
    quotes.sort(key=lambda q: -q["days"])

    # ── Win rate: jobs won vs quotes lost, decided in the window ──
    async def decided(since: datetime, until: datetime) -> list[dict]:
        out = []
        for p in projects:
            ca = p.created_at if (p.created_at is None or p.created_at.tzinfo) else p.created_at.replace(tzinfo=UTC)
            if ca and since <= ca < until:
                out.append({"id": str(p.id), "outcome": "won", "label": p.code, "customer": cust(p.customer_id),
                            **rep_fields(p.customer_id), "value": float(p.po_value or 0),
                            "date": ca, "reason": None, "link": f"/projects/{p.id}"})
        lost = (await db.scalars(select(Quotation).where(
            Quotation.status == "lost", Quotation.is_deleted.is_(False),
            Quotation.lost_at >= since, Quotation.lost_at < until))).all()
        for q in lost:
            out.append({"id": str(q.id), "outcome": "lost", "label": q.number, "customer": cust(q.customer_id),
                        **rep_fields(q.customer_id), "value": float(q.total or 0),
                        "date": q.lost_at, "reason": q.lost_reason, "link": f"/quotations/{q.id}"})
        out.sort(key=lambda r: r["date"], reverse=True)
        return out

    decided_now = await decided(now - timedelta(days=90), now)
    decided_prev = await decided(now - timedelta(days=180), now - timedelta(days=90))

    # ── Cash collected: this month so far vs the same days last month ──
    lm_start = (month_start - timedelta(days=1)).replace(day=1)
    lm_until = lm_start + timedelta(days=today.day)

    def _at(d: date) -> datetime:
        return datetime(d.year, d.month, d.day, tzinfo=UTC)

    async def payments(a: date, b: date) -> list[dict]:
        rows = (await db.execute(
            select(Payment, Invoice).join(Invoice, Invoice.id == Payment.invoice_id)
            .where(Payment.paid_at >= _at(a), Payment.paid_at < _at(b))
            .order_by(Payment.paid_at.desc()))).all()
        return [{"id": str(pay.id), "invoice": inv.number, "invoice_id": str(inv.id),
                 "customer": cust(inv.customer_id), **rep_fields(inv.customer_id),
                 "amount": float(pay.amount or 0), "date": pay.paid_at, "method": pay.method,
                 "reversal": bool(pay.reverses_payment_id), "link": f"/invoices/{inv.id}"} for pay, inv in rows]

    cash = await payments(month_start, today + timedelta(days=1))
    cash_prev = sum(r["amount"] for r in await payments(lm_start, lm_until))

    # ── Overdue receivables: unpaid invoices more than 30 days past due ──
    paid_by_inv = dict((await db.execute(
        select(Payment.invoice_id, func.sum(Payment.amount)).group_by(Payment.invoice_id))).all())
    overdue = []
    for inv in (await db.scalars(select(Invoice).where(
            Invoice.status.in_(OUTSTANDING_INVOICE_STATUSES),
            Invoice.due_date.isnot(None), Invoice.due_date < today - timedelta(days=30)))).all():
        left = float(inv.total or 0) - float(paid_by_inv.get(inv.id) or 0)
        if left > 0.5:
            overdue.append({"id": str(inv.id), "invoice": inv.number, "customer": cust(inv.customer_id),
                            **rep_fields(inv.customer_id), "total": float(inv.total or 0), "left": left,
                            "due_date": inv.due_date, "days_overdue": (today - inv.due_date).days,
                            "link": f"/invoices/{inv.id}"})
    overdue.sort(key=lambda r: -r["left"])

    # ── Projects at risk ──
    open_pos = (await db.scalars(select(SupplierPO).where(
        SupplierPO.status.in_(("open", "pending_approval")), SupplierPO.eta.isnot(None)))).all()
    eta_by_project: dict = {}
    for po in open_pos:
        for pid in {str(po.project_id)} | {str(x) for x in (po.project_ids or [])}:
            if pid and pid != "None" and (pid not in eta_by_project or po.eta > eta_by_project[pid][0]):
                eta_by_project[pid] = (po.eta, po.number, str(po.id))
    at_risk = []
    for p in projects:
        if p.status in DONE_PROJECT or p.customer_received_at:
            continue
        promised = p.target_delivery or p.est_delivery_date
        if not promised:
            continue
        eta = eta_by_project.get(str(p.id))
        base = {"id": str(p.id), "code": p.code, "customer": cust(p.customer_id),
                **rep_fields(p.customer_id), "status": p.status, "promised": promised,
                "value": float(p.po_value or 0), "eta": eta[0] if eta else None,
                "supplier_po": eta[1] if eta else None,
                "supplier_po_link": f"/purchase-orders/{eta[2]}" if eta else None,
                "link": f"/projects/{p.id}"}
        if promised < today:
            late = (today - promised).days
            at_risk.append({**base, "level": "late", "days_late": late,
                            "why": f"Promised {promised:%d %b}, now {late} days late"})
        elif eta and eta[0] > promised:
            at_risk.append({**base, "level": "at_risk", "days_late": None,
                            "why": f"Promised {promised:%d %b} · supplier ETA {eta[0]:%d %b} ({eta[1]})"})
    at_risk.sort(key=lambda r: (r["level"] != "late", r["promised"]))

    return {
        "periods": periods, "this_period": this_period, "days_left": days_in_month - today.day,
        "reps": reps, "won": won, "target_by_period": target_by_period, "target_by_rep": target_by_rep,
        "target_by_rep_period": target_by_rep_period,
        "quotes": quotes, "decided": decided_now, "decided_prev": decided_prev,
        "cash": cash, "cash_prev": cash_prev, "overdue": overdue, "at_risk": at_risk,
    }


def _rate(rows: list[dict]) -> int | None:
    w = len([r for r in rows if r["outcome"] == "won"])
    return round(100 * w / len(rows)) if rows else None


def _headline(f: dict, rep_id: str | None = None) -> dict:
    """The cockpit's figures, worked out from the lists (optionally one rep's)."""
    def mine(rows):
        return rows if rep_id is None else [r for r in rows if r["rep_id"] == rep_id]

    won = mine(f["won"])
    won_by_period = {p: sum(r["value"] for r in won if r["period"] == p) for p in f["periods"]}
    won_month = won_by_period[f["this_period"]]
    target = (f["target_by_rep"].get(rep_id) if rep_id
              else f["target_by_period"].get(f["this_period"], 0.0))
    quotes = mine(f["quotes"])
    cold = [q for q in quotes if q["days"] >= GOING_COLD_DAYS]
    decided, decided_prev = mine(f["decided"]), mine(f["decided_prev"])
    cash, overdue, at_risk = mine(f["cash"]), mine(f["overdue"]), mine(f["at_risk"])
    return {
        "won_month": won_month, "target_month": target or 0.0,
        "target_pct": round(100 * won_month / target) if target else None,
        "days_left": f["days_left"],
        "won_spark": [won_by_period[p] for p in f["periods"]],
        "won_jobs": len([r for r in won if r["period"] == f["this_period"]]),
        "pipeline": sum(q["total"] for q in quotes), "pipeline_quotes": len(quotes),
        "win_rate": _rate(decided), "win_rate_prev": _rate(decided_prev), "decided": len(decided),
        "wins": len([r for r in decided if r["outcome"] == "won"]),
        "cash_mtd": sum(r["amount"] for r in cash), "cash_prev_same_days": f["cash_prev"] if rep_id is None else None,
        "overdue": sum(r["left"] for r in overdue),
        "overdue_customers": len({r["customer"] for r in overdue}),
        "going_cold": len(cold), "going_cold_value": sum(q["total"] for q in cold),
        "cold": len([q for q in cold if q["days"] >= COLD_DAYS]),
        "at_risk": len(at_risk), "late": len([r for r in at_risk if r["level"] == "late"]),
    }


def _team_row(f: dict, rep: User) -> dict:
    h = _headline(f, str(rep.id))
    return {
        "id": str(rep.id), "name": rep.full_name, "won_mtd": h["won_month"],
        "target": f["target_by_rep"].get(str(rep.id)), "target_pct": h["target_pct"],
        "pipeline": h["pipeline"], "open_quotes": h["pipeline_quotes"], "win_rate": h["win_rate"],
        "going_cold": h["going_cold"], "going_cold_value": h["going_cold_value"], "cold": h["cold"],
    }


@router.get("/director")
async def director_dashboard(
    db: AsyncSession = Depends(get_db),
    me: User = Depends(require(Role.DIRECTOR, Role.MANAGER)),
    limit: int = Query(8, ge=1, le=1000, description="Rows per list"),
):
    from app.api.v1.endpoints.approvals import inbox

    now = datetime.now(UTC)
    today = _today()

    # ── Waiting on you ──
    items = await inbox(db=db, user=me) or []
    quote_items = [i for i in items if i["target_type"] in QUOTE_APPROVAL_TYPES]
    other_items = [i for i in items if i["target_type"] not in QUOTE_APPROVAL_TYPES]
    to_price = (await db.execute(
        select(PriceRequest, Customer)
        .join(Customer, Customer.id == PriceRequest.customer_id, isouter=True)
        .where(PriceRequest.status == "pending_director", PriceRequest.is_deleted.is_(False))
        .order_by(PriceRequest.updated_at.asc()))).all()

    def age(at):
        return _days(at, now)

    waiting = []
    for i in items:
        t = i["target_type"]
        link = (f"/quotations/{i['target_id']}" if t in QUOTE_APPROVAL_TYPES + ("quotation_won",)
                else "/approvals")
        total = (i.get("payload") or {}).get("total")
        waiting.append({
            "kind": t, "label": i.get("target_label") or t.replace("_", " "),
            "what": _approval_what(t, i), "total": float(total) if isinstance(total, (int, float)) else None,
            "since": i["created_at"], "days": age(i["created_at"]), "link": link,
        })
    for pr, c in to_price:
        waiting.append({
            "kind": "price_request", "label": pr.number,
            "what": f"Set sell price · {len(pr.items or [])} line{'s' if len(pr.items or []) != 1 else ''}"
                    + (f" · {c.company_name}" if c else ""),
            "total": None, "since": pr.priced_at or pr.updated_at,
            "days": age(pr.priced_at or pr.updated_at), "link": f"/price-requests?open={pr.id}",
        })
    waiting.sort(key=lambda w: w["since"] or now)

    f = await _director_facts(db, now, today)
    k = _headline(f)
    team = [_team_row(f, r) for r in f["reps"]]
    team.sort(key=lambda t: (-t["won_mtd"], -t["pipeline"]))

    # ── Notes worked out from the data ──
    notes = []
    worst = max(team, key=lambda t: (t["cold"], t["going_cold"]), default=None)
    if worst and worst["going_cold"] >= 3:
        notes.append({"kind": "cold_rep", "id": worst["id"], "name": worst["name"], "n": worst["going_cold"],
                      "cold": worst["cold"], "value": worst["going_cold_value"]})
    if f["overdue"]:
        top = f["overdue"][0]
        notes.append({"kind": "overdue", "value": k["overdue"], "customers": k["overdue_customers"],
                      "top": top["customer"], "top_value": top["left"]})

    return {
        "as_of": today,
        "doors": {
            "quotes_to_approve": {"n": len(quote_items),
                                  "oldest_days": age(quote_items[0]["created_at"]) if quote_items else None},
            "prices_to_set": {"n": len(to_price),
                              "oldest_days": age(to_price[0][0].priced_at or to_price[0][0].updated_at) if to_price else None},
            "other_approvals": {"n": len(other_items),
                                "kinds": sorted({i["target_type"] for i in other_items})},
            "projects_at_risk": {"n": k["at_risk"], "late": k["late"]},
        },
        "kpis": k,
        "won_vs_target": [{"period": p, "won": k["won_spark"][i],
                           "target": f["target_by_period"].get(p, 0.0)} for i, p in enumerate(f["periods"])],
        "waiting": waiting[:limit], "waiting_total": len(waiting),
        "team": team,
        "at_risk": f["at_risk"][:limit],
        "notes": notes,
    }


@router.get("/director/detail")
async def director_detail(
    db: AsyncSession = Depends(get_db),
    me: User = Depends(require(Role.DIRECTOR, Role.MANAGER)),
    rep: UUID | None = Query(None, description="Only this salesperson's customers"),
):
    """The rows behind every cockpit figure — the same rows the figures add up.

    With `rep`, everything is narrowed to that salesperson's customers and the
    headline matches their line in the sales-team table.
    """
    now = datetime.now(UTC)
    today = _today()
    f = await _director_facts(db, now, today)
    rep_id = str(rep) if rep else None
    person = None
    if rep_id:
        u = await db.get(User, rep)
        if not u:
            raise HTTPException(404, "Salesperson not found")
        person = _team_row(f, u)

    def mine(rows):
        return rows if rep_id is None else [r for r in rows if r["rep_id"] == rep_id]

    return {
        "as_of": today, "periods": f["periods"], "this_period": f["this_period"],
        "rep": person,
        "headline": _headline(f, rep_id),
        "targets": [f["target_by_rep_period"].get((rep_id, p), 0.0) if rep_id
                    else f["target_by_period"].get(p, 0.0) for p in f["periods"]],
        "won": mine(f["won"]),
        "pipeline": mine(f["quotes"]),
        "decided": mine(f["decided"]),
        "cash": mine(f["cash"]),
        "overdue": mine(f["overdue"]),
        "at_risk": mine(f["at_risk"]),
    }


def _approval_what(t: str, i: dict) -> str:
    reason = (i.get("reason") or "").strip()
    names = {
        "quotation": "Quotation", "discount": "Quotation discount", "quotation_edit": "Quotation edit",
        "quotation_won": "Mark won", "customer": "Stage move", "followup": "Follow-up",
        "customer_po": "Customer PO", "purchase_request": "Purchase request",
        "supplier_po": "Supplier PO", "delivery_order": "Delivery order release",
        "project": "Shipping", "inventory_item": "New stock items",
        "price_request_revision": "Price request revision",
    }
    base = names.get(t, t.replace("_", " ").capitalize())
    return f"{base} · {reason[:70]}" if reason and t not in QUOTE_APPROVAL_TYPES else base



# ─── Purchasing ──────────────────────────────────────────────────────────────

PRE_PRODUCTION = ("new", "purchasing", "drawing", "drawing_approved")
WAREHOUSE_STAGES = ("production", "qc", "packaging")


async def _purchasing_facts(db: AsyncSession, me: User) -> dict:
    """Every list on the buying desk, in full. The tiles are their counts and
    totals, so a tile and the page it opens always agree."""
    from app.api.v1.endpoints.operation import _can_see_project_customer, _logistics
    from app.services.stock_use import job_source

    now = datetime.now(UTC)
    today = _today()
    names = dict((await db.execute(select(User.id, User.full_name))).all())
    sup_names = dict((await db.execute(select(Supplier.id, Supplier.name))).all())
    # Purchasing is customer-blind (same rule as the project and PO screens):
    # they must not be able to map a customer to a supplier. Project codes
    # only; the director and manager see the names.
    show_customer = _can_see_project_customer(me)

    # ── Price requests to cost. Purchasing costs without the customer's name
    # (the price-request page hides it from them too); the rep is shown. ──
    to_cost = (await db.scalars(select(PriceRequest).where(
        PriceRequest.status == "pending_purchasing", PriceRequest.is_deleted.is_(False))
        .order_by(PriceRequest.created_at.asc()))).all()
    to_cost_rows = [{
        "id": str(pr.id), "number": pr.number, "rep": names.get(pr.sales_pic_id),
        "lines": len(pr.items or []), "days": _days(pr.created_at, now),
        "hours": int((now - (pr.created_at if pr.created_at.tzinfo else pr.created_at.replace(tzinfo=UTC))).total_seconds() // 3600),
        "link": f"/price-requests?open={pr.id}",
    } for pr in to_cost]

    # ── Supplier quotes asked for, not answered ──
    awaited = (await db.scalars(select(SupplierPriceRequest).where(
        SupplierPriceRequest.status == "sent").order_by(SupplierPriceRequest.sent_at.asc()))).all()
    awaited_rows = [{
        "id": str(s.id), "number": s.number, "supplier": sup_names.get(s.supplier_id),
        "days": _days(s.sent_at or s.created_at, now),
        "link": f"/purchasing/price-requests/{s.id}",
    } for s in awaited]

    # ── Projects and their supplier POs / work orders ──
    projects = (await db.scalars(select(Project).where(Project.is_deleted.is_(False)))).all()
    cust_names = (dict((await db.execute(select(Customer.id, Customer.company_name))).all())
                  if show_customer else {})
    pos = (await db.scalars(select(SupplierPO).where(SupplierPO.status != "cancelled"))).all()
    pos_by_project: dict = defaultdict(list)
    for po in pos:
        for pid in {str(po.project_id)} | {str(x) for x in (po.project_ids or [])}:
            if pid and pid != "None":
                pos_by_project[pid].append(po)
    wos = (await db.scalars(select(WorkOrder))).all()
    wos_by_project: dict = defaultdict(list)
    for wo in wos:
        wos_by_project[str(wo.project_id)].append(wo)

    # Which jobs take anything from our shelf at all. Most take nothing, and for
    # those the per-job stock check (several queries each) can be skipped.
    from app.models.inventory import StockAllocation
    with_stock = {str(x) for x in (await db.scalars(
        select(StockAllocation.project_id).where(
            StockAllocation.project_id.isnot(None), StockAllocation.qty > 0,
            StockAllocation.status != "released").distinct())).all()}

    jobs_to_order, missing_wo = [], []
    for p in projects:
        pid = str(p.id)
        base = {"id": pid, "code": p.code, "customer": cust_names.get(p.customer_id),
                "status": p.status, "link": f"/projects/{pid}"}
        if p.status in WAREHOUSE_STAGES and not wos_by_project.get(pid):
            missing_wo.append({**base, "level": "red", "why": f"At {STAGE_NAMES.get(p.status, p.status)}, no work order",
                               "action": "Create WO"})
            continue
        if p.status not in PRE_PRODUCTION or p.delivery_confirmed_at:
            continue
        source = await job_source(db, p) if pid in with_stock else None
        has_po = bool(pos_by_project.get(pid))
        if not has_po and source != "stock":
            jobs_to_order.append({**base, "days": _days(p.created_at, now),
                                  "why": "Part from stock, rest to order" if source == "mixed" else "No supplier PO yet"})
            continue
        blockers = []
        if not p.est_delivery_date:
            blockers.append("no estimated delivery date")
        lg = await _logistics(db, p)
        if not lg.get("docs_approved"):
            open_docs = [r["label"] for r in lg.get("required_docs") or [] if r.get("status") != "approved"]
            blockers.append("import documents not approved" + (f" ({', '.join(open_docs[:3])})" if open_docs else ""))
        if blockers:
            missing_wo.append({**base, "level": "grey", "why": "Blocked: " + "; ".join(blockers),
                               "action": "Open"})
        else:
            missing_wo.append({**base, "level": "amber",
                               "why": "Ready: stock job, confirm to create the pick list" if source == "stock"
                               else "Ready: supplier PO placed, delivery not confirmed",
                               "action": "Confirm delivery"})
    order = {"red": 0, "amber": 1, "grey": 2}
    missing_wo.sort(key=lambda r: order[r["level"]])

    # ── Pick from stock: open pick-list work orders ──
    picks = [w for w in wos if w.stage == "warehousing" and not w.completed_at]
    proj_by_id = {str(p.id): p for p in projects}
    pick_rows = [{"id": str(w.id), "code": w.code,
                  "project": proj_by_id.get(str(w.project_id)).code if proj_by_id.get(str(w.project_id)) else None,
                  "customer": cust_names.get(proj_by_id[str(w.project_id)].customer_id)
                  if str(w.project_id) in proj_by_id else None,
                  "days": _days(w.created_at, now), "link": f"/projects/{w.project_id}"} for w in picks]
    pick_rows.sort(key=lambda r: -(r["days"] or 0))

    # ── Open supplier POs and what's arriving ──
    open_pos = [po for po in pos if po.status in ("open", "pending_approval")]

    def idr(po: SupplierPO) -> float:
        rate = float(po.fx_rate or 1) if (po.currency or "IDR") != "IDR" else 1.0
        return float(po.total or 0) * rate

    def linked_codes(po: SupplierPO) -> list[str]:
        pids = [x for x in {str(po.project_id)} | {str(x) for x in (po.project_ids or [])} if x and x != "None"]
        return [proj_by_id[x].code for x in pids if x in proj_by_id] or ["stock"]

    open_po_rows = sorted(({
        "id": str(po.id), "number": po.number, "supplier": sup_names.get(po.supplier_id),
        "status": po.status, "projects": linked_codes(po), "eta": po.eta,
        "currency": po.currency or "IDR", "total": float(po.total or 0), "value_idr": idr(po),
        "days": _days(po.created_at, now), "link": f"/purchase-orders/{po.id}",
    } for po in open_pos), key=lambda r: (r["eta"] is None, r["eta"] or today))

    shipments = []
    for po in open_pos:
        if po.eta and po.eta > today + timedelta(days=21):
            continue
        pids = [x for x in {str(po.project_id)} | {str(x) for x in (po.project_ids or [])} if x and x != "None"]
        linked = [proj_by_id[x] for x in pids if x in proj_by_id]
        promised = min((p.target_delivery or p.est_delivery_date for p in linked
                        if (p.target_delivery or p.est_delivery_date)), default=None)
        if po.eta is None:
            level, note = "grey", "No ETA from the supplier"
        elif po.eta < today:
            level, note = "red", f"ETA passed {(today - po.eta).days} d ago"
        elif promised and po.eta > promised:
            level, note = "red", f"Late {(po.eta - promised).days} d vs job due {promised:%d %b}"
        else:
            level, note = "green", "On time"
        shipments.append({
            "id": str(po.id), "number": po.number, "supplier": sup_names.get(po.supplier_id),
            "projects": [p.code for p in linked] or ["stock"], "eta": po.eta,
            "level": level, "note": note, "link": f"/purchase-orders/{po.id}",
        })
    rank = {"red": 0, "grey": 1, "green": 2}
    shipments.sort(key=lambda s: (rank[s["level"]], s["eta"] or today))
    week = [s for s in shipments if s["eta"] and today <= s["eta"] <= today + timedelta(days=7)]

    # ── Cost turnaround: request → costed, last 30 days vs the 30 before ──
    async def costed(a: datetime, b: datetime) -> list[dict]:
        rows = (await db.scalars(select(PriceRequest).where(
            PriceRequest.priced_at >= a, PriceRequest.priced_at < b)
            .order_by(PriceRequest.priced_at.desc()))).all()
        out = []
        for pr in rows:
            ca, pa = pr.created_at, pr.priced_at
            if not ca or not pa:
                continue
            ca = ca if ca.tzinfo else ca.replace(tzinfo=UTC)
            pa = pa if pa.tzinfo else pa.replace(tzinfo=UTC)
            if pa < ca:
                continue
            out.append({"id": str(pr.id), "number": pr.number, "rep": names.get(pr.sales_pic_id),
                        "lines": len(pr.items or []), "requested": ca, "costed": pa,
                        "days_taken": round((pa - ca).total_seconds() / 86400, 3),
                        "link": f"/price-requests?open={pr.id}"})
        return out

    def avg(rows: list[dict]):
        return round(sum(r["days_taken"] for r in rows) / len(rows), 3) if rows else None
    turnaround_rows = await costed(now - timedelta(days=30), now)
    t_now = avg(turnaround_rows)
    t_prev = avg(await costed(now - timedelta(days=60), now - timedelta(days=30)))

    return {
        "as_of": today, "show_customer": show_customer,
        "doors": {
            "to_cost": {"n": len(to_cost_rows), "oldest_days": to_cost_rows[0]["days"] if to_cost_rows else None},
            "quotes_awaited": {"n": len(awaited_rows),
                               "overdue": len([a for a in awaited_rows if (a["days"] or 0) >= 5])},
            "jobs_to_order": {"n": len(jobs_to_order)},
            "missing_wo": {"n": len(missing_wo), "red": len([m for m in missing_wo if m["level"] == "red"]),
                           "ready": len([m for m in missing_wo if m["level"] == "amber"])},
            "picks": {"n": len(pick_rows)},
        },
        "kpis": {
            "turnaround_days": t_now, "turnaround_prev": t_prev, "turnaround_n": len(turnaround_rows),
            "open_pos": len(open_po_rows), "open_pos_value": sum(r["value_idr"] for r in open_po_rows),
            "arriving_week": len(week), "arriving_week_late": len([s for s in week if s["level"] == "red"]),
        },
        "to_cost": to_cost_rows,
        "missing_wo": missing_wo,
        "jobs_to_order": jobs_to_order,
        "shipments": shipments,
        "arriving_week": week,
        "awaited": awaited_rows,
        "picks": pick_rows,
        "open_pos": open_po_rows,
        "turnaround": turnaround_rows,
    }


LISTS_ON_DESK = ("to_cost", "missing_wo", "jobs_to_order", "shipments", "awaited", "picks")


@router.get("/purchasing")
async def purchasing_dashboard(
    db: AsyncSession = Depends(get_db),
    me: User = Depends(require(Role.PURCHASING, Role.DIRECTOR, Role.MANAGER)),
    limit: int = Query(8, ge=1, le=1000, description="Rows per list"),
):
    f = await _purchasing_facts(db, me)
    out = {k: f[k] for k in ("as_of", "doors", "kpis")}
    for k in LISTS_ON_DESK:
        out[k] = f[k][:limit]
        out[f"{k}_total"] = len(f[k])
    return out


@router.get("/purchasing/detail")
async def purchasing_detail(
    db: AsyncSession = Depends(get_db),
    me: User = Depends(require(Role.PURCHASING, Role.DIRECTOR, Role.MANAGER)),
):
    """The rows behind every buying-desk figure, in full. Purchasing stays
    customer-blind here exactly as on the desk."""
    return await _purchasing_facts(db, me)
