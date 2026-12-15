"""The salesperson's home page, "My day".

It reads top to bottom in the order of a salesperson's day: who to contact
today, how the month is going, everything still in flight, and what happens
after the sale. Every figure is worked out by the same code as the director's
cockpit (`_director_facts`), so a salesperson sees exactly the numbers the
director sees on their line, before anyone else does.

Today's follow-ups — one row per customer, for any of four reasons:

- quotes going cold: with the customer, no real contact for 14+ days
  (the cockpit's rule — see role_dashboards);
- a follow-up reminder of yours due today or overdue;
- a price request with its sell price set and no quotation made yet;
- an unpaid invoice due within 7 days, or overdue.

A customer you have logged contact with today drops off the list until
tomorrow (logging contact also closes that day's follow-up reminders and
resets the going-cold clock).
"""
import re
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import false, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.role_dashboards import (
    AUTO_ACTIVITY, COLD_DAYS, DONE_PROJECT, GOING_COLD_DAYS, _days, _director_facts, _team_row, _today,
)
from app.core.config import settings
from app.core.db import get_db
from app.core.permissions import Role, require
from app.core.stage_tasks import parse_stage_task_kind
from app.models.crm import Activity, Customer, CustomerSitePart, Reminder
from app.models.finance import OUTSTANDING_INVOICE_STATUSES, Invoice, Payment
from app.models.operation import Project
from app.models.price_request import PriceRequest
from app.models.quotation import Quotation
from app.models.user import User
from app.services.reminders import CONTACT_KINDS

router = APIRouter()

# How far along a job is, by its stage — for the progress bar on "My jobs".
STAGE_PROGRESS = {"new": 5, "purchasing": 15, "drawing": 25, "drawing_approved": 35,
                  "production": 55, "qc": 70, "packaging": 85}
REPLACE_WINDOW_DAYS = 21
INVOICE_WINDOW_DAYS = 7
SEVERITY = {"red": 0, "amber": 1, "brand": 2, "ink": 3}


def parse_life_months(text: str | None) -> float | None:
    """'12 months', '1 year', '6 bulan', '2 thn', '8 minggu' → months."""
    if not text:
        return None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*([a-zA-Z]*)", text.strip())
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    unit = m.group(2).lower()
    if unit.startswith(("y", "tah", "th")):
        return n * 12
    if unit.startswith(("w", "ming", "mg")):
        return n / 4.345
    if unit.startswith(("d", "har", "hr")):
        return n / 30.44
    return n  # months by default: "12", "12 months", "12 bulan", "12 bln"


def add_months(d: date, months: float) -> date:
    return d + timedelta(days=round(months * 30.44))


def working_days_left(today: date) -> int:
    """Monday–Friday after today, to the end of the month."""
    end = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    n, d = 0, today + timedelta(days=1)
    while d < end:
        if d.weekday() < 5:
            n += 1
        d += timedelta(days=1)
    return n


@router.get("/sales")
async def sales_home(
    db: AsyncSession = Depends(get_db),
    me: User = Depends(require(Role.SALES, Role.DIRECTOR, Role.MANAGER)),
    rep: UUID | None = Query(None, description="Director/manager: whose day to show"),
):
    """Everything on My day, each list in full (the page shows the first rows)."""
    if Role(me.role) == Role.SALES or rep is None:
        if Role(me.role) != Role.SALES:
            raise HTTPException(400, "Name the salesperson with ?rep=")
        person = me
    else:
        person = await db.get(User, rep)
        if not person or person.role != "sales":
            raise HTTPException(404, "Salesperson not found")
    rid = str(person.id)

    now = datetime.now(UTC)
    today = _today()
    tz = ZoneInfo(settings.TIMEZONE or "Asia/Jakarta")
    start_of_today = datetime.combine(today, time.min, tzinfo=tz)
    end_of_today = start_of_today + timedelta(days=1)

    # The cockpit's own lists, narrowed to this person: the figures match their
    # line in the director's sales-team table by construction.
    f = await _director_facts(db, now, today)
    line = _team_row(f, person)
    mine = lambda rows: [r for r in rows if r.get("rep_id") == rid]  # noqa: E731
    won_month = [r for r in mine(f["won"]) if r["period"] == f["this_period"]]
    with_customer = mine(f["quotes"])
    going_cold = [q for q in with_customer if q["days"] >= GOING_COLD_DAYS]

    customers = {c.id: c for c in (await db.scalars(select(Customer).where(
        Customer.sales_pic_id == person.id, Customer.is_deleted.is_(False)))).all()}
    cids = list(customers)

    def contact_of(c: Customer) -> dict:
        return {"customer_id": str(c.id), "customer": c.company_name, "pic": c.pic_name,
                "phone": c.phone or c.whatsapp, "whatsapp": c.whatsapp or c.phone}

    # ── Target ──
    target = line["target"] or 0.0
    won_total = line["won_mtd"]
    gap = max(0.0, target - won_total) if target else 0.0
    gap_quote = None
    if gap > 0:
        covering = sorted((q for q in with_customer if q["total"] >= gap), key=lambda q: q["total"])
        if covering:
            gap_quote = covering[0]

    # ── Pipeline: price requests and quotations before they reach the customer ──
    prs = (await db.scalars(select(PriceRequest).where(
        PriceRequest.customer_id.in_(cids) if cids else false(), PriceRequest.is_deleted.is_(False),
        PriceRequest.status.in_(("pending_purchasing", "pending_director", "approved")),
        PriceRequest.quotation_id.is_(None)).order_by(PriceRequest.created_at.asc()))).all()
    pr_label = {"pending_purchasing": "With purchasing", "pending_director": "Sell price with director",
                "approved": "Ready to quote"}
    requests = [{"id": str(p.id), "number": p.number, "customer": customers[p.customer_id].company_name,
                 "customer_id": str(p.customer_id), "status": p.status, "state": pr_label[p.status],
                 "lines": len(p.items or []), "days": _days(p.approved_at if p.status == "approved" else p.created_at, now),
                 "link": f"/price-requests?open={p.id}"} for p in prs]

    async def quotes_in(status: str) -> list[dict]:
        rows = (await db.scalars(select(Quotation).where(
            Quotation.customer_id.in_(cids) if cids else false(), Quotation.status == status,
            Quotation.is_deleted.is_(False)).order_by(Quotation.updated_at.asc()))).all()
        return [{"id": str(q.id), "number": q.number, "customer": customers[q.customer_id].company_name,
                 "total": float(q.total or 0), "days": _days(q.updated_at, now),
                 "link": f"/quotations/{q.id}"} for q in rows]
    drafts = await quotes_in("draft")
    awaiting = await quotes_in("pending_approval")

    # ── Jobs in progress ──
    promised_late = {r["id"]: r for r in mine(f["at_risk"])}
    projects = (await db.scalars(select(Project).where(
        Project.customer_id.in_(cids) if cids else false(), Project.is_deleted.is_(False),
        Project.status.notin_(DONE_PROJECT)))).all()
    jobs = []
    for p in projects:
        risk = promised_late.get(str(p.id))
        jobs.append({"id": str(p.id), "code": p.code, "customer": customers[p.customer_id].company_name,
                     "status": p.status, "progress": STAGE_PROGRESS.get(p.status, 10),
                     "promised": p.target_delivery or p.est_delivery_date,
                     "late_days": risk["days_late"] if risk and risk["level"] == "late" else None,
                     "supplier_late": bool(risk and risk["level"] == "at_risk"),
                     "value": float(p.po_value or 0), "link": f"/projects/{p.id}"})
    jobs.sort(key=lambda j: (j["late_days"] is None, not j["supplier_late"], -j["progress"]))

    # ── Commission: the same three figures as My commission ──
    from app.api.v1.endpoints.commissions import commission_summary
    cs = await commission_summary(db=db, me=me, user_id=person.id, year=None)
    commission = {k: cs["totals"][k] for k in ("claimable", "claimable_jobs", "pending", "pending_claims",
                                                "approved", "approved_claims")}

    # ── Parts due for replacement ──
    replacements = []
    if cids:
        for sp in (await db.scalars(select(CustomerSitePart).where(
                CustomerSitePart.customer_id.in_(cids), CustomerSitePart.last_change.isnot(None)))).all():
            months = parse_life_months(sp.life_time)
            if not months:
                continue
            due = add_months(sp.last_change, months)
            if due > today + timedelta(days=REPLACE_WINDOW_DAYS):
                continue
            c = customers[sp.customer_id]
            replacements.append({"id": str(sp.id), "part": sp.part, "station": sp.station,
                                 "customer": c.company_name, "customer_id": str(c.id),
                                 "life": sp.life_time, "last_change": sp.last_change, "due": due,
                                 "days_to_due": (due - today).days,
                                 "link": f"/price-requests?customer={c.id}"})
    replacements.sort(key=lambda r: r["due"])

    # ── Today's follow-ups ──
    contacted_today = set()
    if cids:
        contacted_today = {cid for (cid,) in (await db.execute(
            select(Activity.customer_id).where(
                Activity.customer_id.in_(cids), Activity.type.notin_(AUTO_ACTIVITY),
                Activity.occurred_at >= start_of_today).distinct())).all()}
    reasons: dict = defaultdict(list)
    for q in going_cold:
        reasons[UUID(q["customer_id"])].append(q)
    rows: dict = {}

    def row_for(cid) -> dict:
        if cid not in rows:
            rows[cid] = {**contact_of(customers[cid]), "reasons": [], "level": "ink", "days": 0,
                         "link": f"/customers/{cid}"}
        return rows[cid]

    def add(cid, kind: str, level: str, days: int, **extra):
        r = row_for(cid)
        r["reasons"].append({"kind": kind, "level": level, "days": days, **extra})
        if SEVERITY[level] < SEVERITY[r["level"]] or (level == r["level"] and days > r["days"]):
            r["level"], r["days"] = level, days

    for cid, qs in reasons.items():
        if cid not in customers:
            continue
        silent = max(q["days"] for q in qs)
        add(cid, "going_cold", "red", silent, n=len(qs), value=sum(q["total"] for q in qs),
            quotes=[q["number"] for q in qs])
    for rm in (await db.scalars(select(Reminder).where(
            Reminder.user_id == person.id, Reminder.status == "pending",
            Reminder.kind.in_(CONTACT_KINDS), Reminder.customer_id.isnot(None),
            Reminder.due_at < end_of_today))).all():
        if rm.customer_id not in customers or parse_stage_task_kind(rm.kind):
            continue
        due = rm.due_at if rm.due_at.tzinfo else rm.due_at.replace(tzinfo=UTC)
        overdue = (start_of_today - due).days + 1 if due < start_of_today else 0
        add(rm.customer_id, "reminder", "red" if overdue else "amber", overdue,
            message=rm.message, reminder_id=str(rm.id))
    for pr in requests:
        if pr["status"] == "approved":
            add(UUID(pr["customer_id"]), "ready_to_quote", "brand", pr["days"] or 0,
                number=pr["number"], request_id=pr["id"])
    if cids:
        paid = dict((await db.execute(select(Payment.invoice_id, func.sum(Payment.amount))
                                      .group_by(Payment.invoice_id))).all())
        for inv in (await db.scalars(select(Invoice).where(
                Invoice.customer_id.in_(cids), Invoice.status.in_(OUTSTANDING_INVOICE_STATUSES),
                Invoice.due_date.isnot(None),
                Invoice.due_date <= today + timedelta(days=INVOICE_WINDOW_DAYS)))).all():
            left = float(inv.total or 0) - float(paid.get(inv.id) or 0)
            if left <= 0.5:
                continue
            late = (today - inv.due_date).days
            add(inv.customer_id, "invoice", "red" if late > 0 else "ink", max(late, 0),
                number=inv.number, due=inv.due_date, left=left, in_days=-late)
    followups = [r for cid, r in rows.items() if cid not in contacted_today]
    for r in followups:
        r["reasons"].sort(key=lambda x: (SEVERITY[x["level"]], -x["days"]))
    followups.sort(key=lambda r: (SEVERITY[r["level"]], -r["days"]))
    done_today = len(contacted_today)  # customers you (or anyone) logged contact with today

    # ── The note: one sentence, the most useful one ──
    note = None
    if gap_quote:
        cold_same = [q for q in going_cold if q["customer_id"] == gap_quote["customer_id"]]
        if gap_quote in going_cold and cold_same:
            note = {"kind": "gap_quote_cold", "customer": gap_quote["customer"], "n": len(cold_same),
                    "value": sum(q["total"] for q in cold_same), "days": gap_quote["days"],
                    "quote": gap_quote["number"], "quote_value": gap_quote["total"],
                    "link": f"/quotations/{gap_quote['id']}"}
        else:
            note = {"kind": "gap_quote", "customer": gap_quote["customer"], "quote": gap_quote["number"],
                    "quote_value": gap_quote["total"], "link": f"/quotations/{gap_quote['id']}"}
    if not note:
        waiting = [r for r in requests if r["status"] == "approved" and (r["days"] or 0) >= 2]
        if waiting:
            w = max(waiting, key=lambda r: r["days"] or 0)
            note = {"kind": "priced_no_quote", "customer": w["customer"], "number": w["number"],
                    "days": w["days"], "link": w["link"]}
    if not note and cids:
        year_ago = today - timedelta(days=365)
        orders = defaultdict(int)
        for p in (await db.scalars(select(Project).where(
                Project.customer_id.in_(cids), Project.is_deleted.is_(False)))).all():
            d = p.po_date or (p.created_at.date() if p.created_at else today)
            if d >= year_ago:
                orders[p.customer_id] += 1
        from app.api.v1.endpoints.role_dashboards import last_contact_by_customer
        contact = await last_contact_by_customer(db, [c for c, n in orders.items() if n >= 3])
        quiet = [(cid, orders[cid], _days(at, now)) for cid, at in contact.items() if _days(at, now) >= 60]
        if quiet:
            cid, n, d = max(quiet, key=lambda x: x[1])
            note = {"kind": "quiet_repeat", "customer": customers[cid].company_name, "orders": n,
                    "days": d, "link": f"/customers/{cid}"}

    return {
        "as_of": today, "person": {"id": rid, "name": person.full_name},
        "line": line,
        "target": {"won": won_total, "target": target or None, "pct": line["target_pct"],
                   "gap": gap, "gap_quote": gap_quote, "days_left": working_days_left(today)},
        "followups": followups, "done_today": done_today,
        "stages": {
            "requests": {"n": len(requests), "ready": len([r for r in requests if r["status"] == "approved"])},
            "drafts": {"n": len(drafts), "value": sum(q["total"] for q in drafts)},
            "awaiting": {"n": len(awaiting), "value": sum(q["total"] for q in awaiting)},
            "with_customer": {"n": len(with_customer), "value": sum(q["total"] for q in with_customer),
                              "going_cold": len(going_cold)},
            "won": {"n": len(won_month), "value": won_total},
        },
        "requests": requests, "drafts": drafts, "awaiting": awaiting,
        "with_customer": with_customer, "going_cold": going_cold, "won": won_month,
        "going_cold_value": sum(q["total"] for q in going_cold),
        "cold": len([q for q in going_cold if q["days"] >= COLD_DAYS]),
        "jobs": jobs, "commission": commission, "replacements": replacements,
        "note": note,
    }
