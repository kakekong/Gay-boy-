"""Finance reporting surface — the printable, period-aware financial reports.

Mounted at /finance/reports and gated to the finance line + management
(same audience as the rest of /finance). Everything here is read-only and
derives from the Chart of Accounts and the transaction journal:

  • transactions   — every journal line for the window (the audit trail)
  • cash           — cash held now + money in / out for the window
  • profit-loss    — income statement (all-time from balances, or a period)
  • balance-sheet  — assets vs liabilities + equity, as they stand now
  • assets         — asset breakdown
  • liabilities    — debt breakdown
  • by-salesperson — revenue + cash collected per sales rep
  • salesperson/{id} — one rep's financial report

Each report has matching export.pdf / export.xlsx endpoints that reuse the
shared tabular exporter.
"""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.deps import get_current_user
from app.core.permissions import Role, require
from app.models.account import Account
from app.models.crm import Customer
from app.models.finance import LedgerEntry
from app.models.quotation import Quotation, won_amount, won_share, won_value
from app.models.user import User
from app.services import financials as fin
from app.services import journal as journal_svc
from app.services.ledger import compute_amounts

router = APIRouter(
    dependencies=[Depends(require(Role.FINANCE, Role.ADMIN, Role.MANAGER, Role.DIRECTOR))]
)


def _today() -> date:
    from datetime import UTC, datetime
    return datetime.now(UTC).date()


def _window(
    period: str | None,
    frm: date | None,
    to: date | None,
) -> tuple[date, date, str]:
    return fin.resolve_period(period, frm, to, _today())


def _idr(n) -> str:
    return "Rp " + f"{int(round(float(n or 0))):,}".replace(",", ".")


# ─── Transactions (the journal) ──────────────────────────────────────────────
async def _r_transactions(
    db: AsyncSession, start: date, end: date,
    account_no: str | None = None, source_type: str | None = None,
    sales_pic_id: UUID | None = None, limit: int = 1000,
) -> dict:
    stmt = (
        select(LedgerEntry)
        .where(LedgerEntry.entry_date >= start, LedgerEntry.entry_date <= end)
        .order_by(LedgerEntry.entry_date.desc(), LedgerEntry.created_at.desc())
        .limit(max(1, min(limit, 5000)))
    )
    if account_no:
        stmt = stmt.where(LedgerEntry.account_no == account_no)
    if source_type:
        stmt = stmt.where(LedgerEntry.source_type == source_type)
    if sales_pic_id:
        stmt = stmt.where(LedgerEntry.sales_pic_id == sales_pic_id)
    rows = (await db.scalars(stmt)).all()

    total_in = sum(float(e.cash_delta) for e in rows if float(e.cash_delta) > 0)
    total_out = sum(float(e.cash_delta) for e in rows if float(e.cash_delta) < 0)
    return {
        "entries": [
            {
                "id": str(e.id), "entry_date": e.entry_date,
                "account_no": e.account_no, "account_name": e.account_name,
                "account_type": e.account_type, "amount": float(e.amount),
                "cash_delta": float(e.cash_delta), "source_type": e.source_type,
                "source_ref": e.source_ref, "memo": e.memo,
                "sales_pic_id": str(e.sales_pic_id) if e.sales_pic_id else None,
            } for e in rows
        ],
        "count": len(rows),
        "cash_in": total_in,
        "cash_out": -total_out,
    }


def _sections_transactions(p: dict) -> list[dict]:
    return [{
        "name": "Transactions",
        "headers": ["Date", "Account", "Name", "Type", "Amount", "Cash", "Source", "Ref", "Memo"],
        "rows": [[
            str(e["entry_date"]), e["account_no"], e["account_name"] or "",
            e["account_type"], _idr(e["amount"]),
            _idr(e["cash_delta"]) if e["cash_delta"] else "",
            e["source_type"], e["source_ref"] or "", (e["memo"] or "")[:60],
        ] for e in p["entries"]],
    }]


# ─── Cash ────────────────────────────────────────────────────────────────────
async def _r_cash(db: AsyncSession, start: date, end: date) -> dict:
    return await fin.cash_summary(db, start, end)


def _sections_cash(p: dict) -> list[dict]:
    return [
        {"name": "Cash summary", "headers": ["Metric", "Amount"], "rows": [
            ["Cash held (now)", _idr(p["total_held"])],
            ["Money in (period)", _idr(p["money_in"])],
            ["Money out (period)", _idr(p["money_out"])],
            ["Net cash flow", _idr(p["net_flow"])],
        ]},
        {"name": "Cash accounts", "headers": ["Account", "Name", "Balance"],
         "rows": [[h["account_no"], h["name"], _idr(h["balance"])] for h in p["held"]]},
    ]


# ─── Profit & Loss ───────────────────────────────────────────────────────────
async def _r_pnl(db: AsyncSession, start: date, end: date, period: str | None,
                 *, dated: bool = False) -> dict:
    # A specific period reads the dated journal; the bare default and "all"
    # show the all-time picture from balances so it's never empty on day
    # one, before the journal has accumulated history.
    #
    # `dated` is set when the caller gave an explicit from/to. Without it,
    # an explicit window with no `period` fell through to the all-time
    # figures while the response still carried the requested dates — a
    # report that said "January" and showed every January there had ever
    # been.
    if dated or (period and period != "all"):
        return await fin.pnl_from_journal(db, start, end)
    return await fin.pnl_from_balances(db)


def _sections_pnl(p: dict) -> list[dict]:
    t = p["totals"]
    secs = [{"name": "Profit & Loss", "headers": ["Metric", "Amount"], "rows": [
        ["Revenue", _idr(t["revenue"])],
        ["COGS", _idr(t["cogs"])],
        ["Gross profit", _idr(t["gross_profit"])],
        ["Operating expense", _idr(t["expense"])],
        ["Operating income", _idr(t["operating_income"])],
        ["Other income", _idr(t["other_income"])],
        ["Other expense", _idr(t["other_expense"])],
        ["Net income", _idr(t["net_income"])],
    ]}]
    for atype, accs in p["by_type"].items():
        secs.append({
            "name": atype[:31], "headers": ["Account", "Name", "Amount"],
            "rows": [[a["account_no"], a["name"], _idr(a["amount"])] for a in accs],
        })
    return secs


# ─── Balance sheet / Assets / Liabilities ────────────────────────────────────
async def _r_balance_sheet(db: AsyncSession) -> dict:
    return await fin.balance_sheet(db)


def _sections_balance_sheet(p: dict) -> list[dict]:
    a, lia, eq = p["assets"], p["liabilities"], p["equity"]
    summary = {"name": "Balance sheet", "headers": ["Section", "Amount"], "rows": [
        ["Total assets", _idr(a["total"])],
        ["Total liabilities", _idr(lia["total"])],
        ["Equity", _idr(eq["total"])],
        ["Laba/Rugi Tahun Berjalan", _idr(eq["current_earnings"])],
        ["Liabilities + equity", _idr(lia["total"] + eq["total_with_earnings"])],
    ]}
    secs = [summary]
    for label, blk in (("Assets", a), ("Liabilities", lia)):
        for atype, accs in blk["by_type"].items():
            secs.append({
                "name": f"{label}: {atype}"[:31],
                "headers": ["Account", "Name", "Balance"],
                "rows": [[x["account_no"], x["name"], _idr(x["amount"])] for x in accs],
            })
    if eq["by_type"].get("Equity"):
        secs.append({
            "name": "Equity",
            "headers": ["Account", "Name", "Balance"],
            "rows": [[x["account_no"], x["name"], _idr(x["amount"])]
                     for x in eq["by_type"]["Equity"]],
        })
    return secs


def _sections_assets(p: dict) -> list[dict]:
    a = p["assets"]
    secs = [{"name": "Assets total", "headers": ["Type", "Amount"],
             "rows": [[t, _idr(v)] for t, v in a["type_totals"].items()]
                     + [["TOTAL ASSETS", _idr(a["total"])]]}]
    for atype, accs in a["by_type"].items():
        secs.append({
            "name": atype[:31], "headers": ["Account", "Name", "Balance"],
            "rows": [[x["account_no"], x["name"], _idr(x["amount"])] for x in accs],
        })
    return secs


def _sections_liabilities(p: dict) -> list[dict]:
    lia = p["liabilities"]
    secs = [{"name": "Debt total", "headers": ["Type", "Amount"],
             "rows": [[t, _idr(v)] for t, v in lia["type_totals"].items()]
                     + [["TOTAL LIABILITIES", _idr(lia["total"])]]}]
    for atype, accs in lia["by_type"].items():
        secs.append({
            "name": atype[:31], "headers": ["Account", "Name", "Balance"],
            "rows": [[x["account_no"], x["name"], _idr(x["amount"])] for x in accs],
        })
    return secs


# ─── Per-salesperson ─────────────────────────────────────────────────────────
async def _sales_revenue_rows(
    db: AsyncSession, start: date, end: date, user_id: UUID | None = None,
) -> dict[UUID, dict]:
    """Won-quotation revenue per sales rep within the window (revenue =
    subtotal − discount, matching what posts to the ledger)."""
    stmt = select(Quotation).where(
        Quotation.status.in_(("won", "partially_won")),
        Quotation.created_at >= start,
        Quotation.created_at <= _end_of_day(end),
    )
    if user_id:
        stmt = stmt.where(Quotation.sales_pic_id == user_id)
    quotes = (await db.scalars(stmt)).all()
    agg: dict[UUID, dict] = {}
    for q in quotes:
        if not q.sales_pic_id:
            continue
        a = compute_amounts(q)
        share = won_share(q)        # only what was ordered, when partially won
        d = agg.setdefault(q.sales_pic_id, {"deals_won": 0, "revenue": 0.0, "total": 0.0})
        d["deals_won"] += 1
        d["revenue"] += a["revenue"] * share
        d["total"] += won_amount(q)
    return agg


def _end_of_day(d: date):
    from datetime import datetime, time
    return datetime.combine(d, time.max)


async def _cash_collected_by_sales(
    db: AsyncSession, start: date, end: date, user_id: UUID | None = None,
) -> dict[UUID, float]:
    stmt = (
        select(LedgerEntry.sales_pic_id, func.coalesce(func.sum(LedgerEntry.cash_delta), 0))
        .where(
            LedgerEntry.entry_date >= start, LedgerEntry.entry_date <= end,
            LedgerEntry.cash_delta > 0, LedgerEntry.sales_pic_id.is_not(None),
        )
        .group_by(LedgerEntry.sales_pic_id)
    )
    if user_id:
        stmt = stmt.where(LedgerEntry.sales_pic_id == user_id)
    rows = (await db.execute(stmt)).all()
    return {sid: float(v or 0) for sid, v in rows}


async def _r_by_salesperson(db: AsyncSession, start: date, end: date) -> dict:
    sales = (await db.scalars(
        select(User).where(User.is_active.is_(True), User.role == "sales")
        .order_by(User.full_name)
    )).all()
    revenue = await _sales_revenue_rows(db, start, end)
    cash = await _cash_collected_by_sales(db, start, end)
    rows = []
    for u in sales:
        r = revenue.get(u.id, {"deals_won": 0, "revenue": 0.0, "total": 0.0})
        rows.append({
            "user_id": str(u.id), "full_name": u.full_name,
            "deals_won": r["deals_won"], "revenue": r["revenue"],
            "won_total": r["total"], "cash_collected": cash.get(u.id, 0.0),
        })
    rows.sort(key=lambda x: -x["revenue"])
    return {"rows": rows}


def _sections_by_salesperson(p: dict) -> list[dict]:
    return [{
        "name": "By salesperson",
        "headers": ["Salesperson", "Deals won", "Revenue", "Won total", "Cash collected"],
        "rows": [[
            r["full_name"], r["deals_won"], _idr(r["revenue"]),
            _idr(r["won_total"]), _idr(r["cash_collected"]),
        ] for r in p["rows"]],
    }]


async def _r_salesperson(db: AsyncSession, start: date, end: date, user_id: UUID) -> dict:
    u = await db.get(User, user_id)
    if not u:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Salesperson not found")
    rev = (await _sales_revenue_rows(db, start, end, user_id)).get(
        user_id, {"deals_won": 0, "revenue": 0.0, "total": 0.0})
    cash = (await _cash_collected_by_sales(db, start, end, user_id)).get(user_id, 0.0)
    # Their journal lines in the window
    tx = await _r_transactions(db, start, end, sales_pic_id=user_id, limit=2000)
    # Their won quotations
    quotes = (await db.scalars(
        select(Quotation).where(
            Quotation.sales_pic_id == user_id, Quotation.status.in_(("won", "partially_won")),
            Quotation.created_at >= start, Quotation.created_at <= _end_of_day(end),
        ).order_by(Quotation.created_at.desc())
    )).all()
    cust_ids = {q.customer_id for q in quotes if q.customer_id}
    names: dict = {}
    if cust_ids:
        for c in (await db.scalars(select(Customer).where(Customer.id.in_(cust_ids)))).all():
            names[c.id] = c.company_name
    return {
        "user": {"id": str(u.id), "full_name": u.full_name},
        "summary": {
            "deals_won": rev["deals_won"], "revenue": rev["revenue"],
            "won_total": rev["total"], "cash_collected": cash,
        },
        "quotations": [
            {"number": q.number, "customer_name": names.get(q.customer_id),
             "total": won_amount(q), "revenue": compute_amounts(q)["revenue"] * won_share(q),
             "status": q.status}
            for q in quotes
        ],
        "transactions": tx["entries"],
    }


def _sections_salesperson(p: dict) -> list[dict]:
    s = p["summary"]
    return [
        {"name": "Summary", "headers": ["Metric", "Amount"], "rows": [
            ["Salesperson", p["user"]["full_name"]],
            ["Deals won", s["deals_won"]],
            ["Revenue", _idr(s["revenue"])],
            ["Won total (incl. tax)", _idr(s["won_total"])],
            ["Cash collected", _idr(s["cash_collected"])],
        ]},
        {"name": "Won quotations",
         "headers": ["Quotation", "Customer", "Revenue", "Total"],
         "rows": [[q["number"], q["customer_name"] or "—", _idr(q["revenue"]),
                   _idr(q["total"])] for q in p["quotations"]]},
        {"name": "Transactions",
         "headers": ["Date", "Account", "Amount", "Cash", "Source", "Ref"],
         "rows": [[str(e["entry_date"]), e["account_name"] or e["account_no"],
                   _idr(e["amount"]), _idr(e["cash_delta"]) if e["cash_delta"] else "",
                   e["source_type"], e["source_ref"] or ""]
                  for e in p["transactions"]]},
    ]


# ─── JSON endpoints ──────────────────────────────────────────────────────────
@router.get("/transactions")
async def transactions(
    period: str | None = None,
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    account_no: str | None = None, source_type: str | None = None,
    sales_pic_id: UUID | None = None, limit: int = 1000,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    start, end, label = _window(period, frm, to)
    p = await _r_transactions(db, start, end, account_no, source_type, sales_pic_id, limit)
    return {"period": label, "start": start, "end": end, **p}


@router.get("/cash")
async def cash(
    period: str | None = None,
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    db: AsyncSession = Depends(get_db), u: User = Depends(get_current_user),
):
    start, end, label = _window(period, frm, to)
    return {
        "period": label, "start": start, "end": end,
        # Correcting the cash figure is bookkeeping, so it is finance's and
        # the director's. The panel asks rather than deciding from the role
        # itself, so there is one rule and the screen cannot drift from it.
        "may_adjust": Role(u.role) in (Role.FINANCE, Role.DIRECTOR),
        "counter_account_no": CASH_COUNTER_DEFAULT,
        **await _r_cash(db, start, end),
    }


# The account a cash correction balances against by default. Saying the cash
# figure was wrong is saying the starting point was wrong, and that is what
# the opening-balance equity account is for — the same one the chart of
# accounts balances against when it is first written down.
CASH_COUNTER_DEFAULT = journal_svc.OPENING_EQUITY


class CashAdjustIn(BaseModel):
    account_no: str
    new_balance: float
    memo: str | None = None
    counter_account_no: str | None = None
    as_of: date | None = None


@router.post("/cash/adjust", status_code=201)
async def adjust_cash(
    payload: CashAdjustIn,
    db: AsyncSession = Depends(get_db),
    me: User = Depends(require(Role.FINANCE, Role.DIRECTOR)),
):
    """Set what a cash or bank account actually holds.

    The cash figure on the dashboard is not a number anybody typed — it is
    the sum of the Cash & Bank balances, and each of those is the sum of
    everything ever posted to it. So "make it editable" cannot mean writing
    over the total: the ledger that explains it would stay where it was, and
    the next report run would contradict the screen.

    What it means instead is this: say what the account really holds, and the
    difference is posted as an ordinary journal entry — the cash account on
    one side, opening-balance equity (or an account you name) on the other.
    Balanced, dated, numbered, and visible in the general journal like
    everything else, so six months later the account ledger can explain why
    the figure moved rather than showing a balance nothing accounts for.

    Which makes this reversible in the ordinary way, too: the entry it writes
    can be reversed from the journal if the correction was itself wrong.
    """
    from app.services.journal import JournalError

    acc = await db.scalar(
        select(Account).where(Account.account_no == payload.account_no.strip())
    )
    if not acc:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"No account {payload.account_no}.")
    if acc.account_type not in fin.CASH_TYPES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"{acc.account_no} {acc.name} is not a cash or bank account — "
            "this corrects what is held, not what is owed or owned. Use the "
            "general journal for anything else.",
        )
    if acc.is_parent:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"{acc.account_no} is a heading — it is the sum of the accounts "
            "under it. Correct one of those.",
        )

    current = round(float(acc.balance or 0), 2)
    target = round(float(payload.new_balance or 0), 2)
    delta = round(target - current, 2)
    if abs(delta) < 0.01:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{acc.name} already holds that — nothing to correct.",
        )

    counter_no = (payload.counter_account_no or CASH_COUNTER_DEFAULT).strip()
    counter = await db.scalar(
        select(Account).where(Account.account_no == counter_no)
    )
    if not counter:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"No account {counter_no} to balance against.")
    if counter.account_type in fin.CASH_TYPES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Both sides are cash accounts, which is money moving between two "
            "of ours — that is a transfer, on the Cash & bank page, not a "
            "correction.",
        )

    memo = (payload.memo or "").strip() or (
        f"Cash correction — {acc.name} set to {_idr(target)}"
    )
    when = payload.as_of or _today()
    up = delta > 0
    rows = [
        {"account_no": acc.account_no,
         "debit": abs(delta) if up else 0, "credit": 0 if up else abs(delta),
         "memo": memo},
        {"account_no": counter.account_no,
         "debit": 0 if up else abs(delta), "credit": abs(delta) if up else 0,
         "memo": memo},
    ]
    try:
        entry = await journal_svc.create_entry(
            db, entry_date=when, rows=rows, memo=memo,
            source_type="adjustment", source_ref=acc.account_no,
            created_by=me.id, post=True, posted_by=me.id,
        )
    except JournalError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e

    from app.core.audit import record as audit_record
    await audit_record(
        db, actor=me, action="adjust_cash", entity="account", entity_id=acc.id,
        before={"account_no": acc.account_no, "balance": current},
        after={"balance": target, "delta": delta, "journal": entry.number,
               "counter_account_no": counter.account_no, "memo": memo},
    )

    total_held = float(await db.scalar(
        select(func.coalesce(func.sum(Account.balance), 0)).where(
            Account.account_type.in_(fin.CASH_TYPES),
            Account.is_parent.is_(False),
        )
    ) or 0)
    return {
        "ok": True,
        "account_no": acc.account_no, "account_name": acc.name,
        "previous_balance": current, "new_balance": round(float(acc.balance or 0), 2),
        "delta": delta,
        "counter_account_no": counter.account_no,
        "counter_account_name": counter.name,
        "journal_number": entry.number, "journal_id": str(entry.id),
        "entry_date": when,
        "total_held": total_held,
    }


@router.get("/profit-loss")
async def profit_loss(
    period: str | None = None,
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    start, end, label = _window(period, frm, to)
    d = await _r_pnl(db, start, end, period, dated=bool(frm or to))
    return {"period": label if d["source"] == "journal" else "All time",
            "start": start, "end": end, **d}


@router.get("/balance-sheet")
async def balance_sheet_ep(
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    return {"as_of": _today(), **await _r_balance_sheet(db)}


@router.get("/assets")
async def assets(
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    return {"as_of": _today(), **await _r_balance_sheet(db)}


@router.get("/liabilities")
async def liabilities(
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    return {"as_of": _today(), **await _r_balance_sheet(db)}


@router.get("/by-salesperson")
async def by_salesperson(
    period: str | None = None,
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    start, end, label = _window(period, frm, to)
    return {"period": label, "start": start, "end": end,
            **await _r_by_salesperson(db, start, end)}


@router.get("/salesperson/{user_id}")
async def salesperson(
    user_id: UUID, period: str | None = None,
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    start, end, label = _window(period, frm, to)
    return {"period": label, "start": start, "end": end,
            **await _r_salesperson(db, start, end, user_id)}


# ─── Exports ─────────────────────────────────────────────────────────────────
_LABELS = {
    "transactions": "Transactions journal",
    "cash": "Cash report",
    "profit-loss": "Profit & Loss",
    "balance-sheet": "Balance Sheet",
    "assets": "Assets",
    "liabilities": "Debt & Liabilities",
    "by-salesperson": "Financials by salesperson",
}


async def _build_sections(
    report: str, db: AsyncSession, start: date, end: date,
    period: str | None, user_id: UUID | None, dated: bool = False,
) -> tuple[str, list[dict]]:
    if report == "transactions":
        return _LABELS[report], _sections_transactions(await _r_transactions(db, start, end))
    if report == "cash":
        return _LABELS[report], _sections_cash(await _r_cash(db, start, end))
    if report == "profit-loss":
        return _LABELS[report], _sections_pnl(
            await _r_pnl(db, start, end, period, dated=dated))
    if report == "balance-sheet":
        return _LABELS[report], _sections_balance_sheet(await _r_balance_sheet(db))
    if report == "assets":
        return _LABELS[report], _sections_assets(await _r_balance_sheet(db))
    if report == "liabilities":
        return _LABELS[report], _sections_liabilities(await _r_balance_sheet(db))
    if report == "by-salesperson":
        return _LABELS[report], _sections_by_salesperson(await _r_by_salesperson(db, start, end))
    if report == "salesperson" and user_id:
        p = await _r_salesperson(db, start, end, user_id)
        return f"Financials — {p['user']['full_name']}", _sections_salesperson(p)
    raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown report '{report}'")


async def _export(
    ext: str, report: str, db: AsyncSession, start: date, end: date,
    label: str, period: str | None, user_id: UUID | None, dated: bool = False,
) -> Response:
    # `dated` travels with the window so a printed report shows the same
    # figures the screen did — see _r_pnl.
    title, sections = await _build_sections(report, db, start, end, period,
                                            user_id, dated)
    full_title = f"{title} · {label}"
    from app.services.tabular_export import render_pdf, render_xlsx
    if ext == "pdf":
        data, media = render_pdf(full_title, sections), "application/pdf"
    else:
        data = render_xlsx(full_title, sections)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    safe = report.replace("/", "-")
    return Response(content=data, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="finance-{safe}.{ext}"'})


# Exports live under /export/<report>.<ext> so the report name can't be
# mistaken for a {user_id} on the /salesperson/{user_id} route.
@router.get("/export/{report}.pdf")
async def export_pdf(
    report: str, period: str | None = None,
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    user_id: UUID | None = None,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    start, end, label = _window(period, frm, to)
    return await _export("pdf", report, db, start, end, label, period,
                         user_id, bool(frm or to))


@router.get("/export/{report}.xlsx")
async def export_xlsx(
    report: str, period: str | None = None,
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    user_id: UUID | None = None,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    start, end, label = _window(period, frm, to)
    return await _export("xlsx", report, db, start, end, label, period,
                         user_id, bool(frm or to))


# ─── Daftar Laporan ──────────────────────────────────────────────────────────
# The catalogue itself, and the six variants of the profit report that all
# come off one engine. Building them separately would mean six chances for
# the same account to be classified two different ways — and the first time
# the quarterly report disagreed with the monthly one, nobody would know
# which was right.

from app.services import reports_multi as multi  # noqa: E402

CATALOGUE = [
    {"key": "pnl", "group": "Laba Rugi",
     "name": "Laba Rugi (Standar)", "name_en": "Profit & Loss (standard)",
     "path": "/finance/reports/profit-loss", "params": ["period", "from", "to"],
     "about": "One period, account by account."},
    {"key": "pnl-monthly", "group": "Laba Rugi",
     "name": "Laba Rugi Multi Periode", "name_en": "P&L, month by month",
     "path": "/finance/reports/pnl-columns?basis=monthly",
     "params": ["year", "months"],
     "about": "Every month of a year side by side, so a trend is visible "
              "rather than inferred."},
    {"key": "pnl-quarterly", "group": "Laba Rugi",
     "name": "Laba Rugi per Kuartal", "name_en": "P&L by quarter",
     "path": "/finance/reports/pnl-columns?basis=quarterly", "params": ["year"],
     "about": "Four columns, one year."},
    {"key": "pnl-yearly", "group": "Laba Rugi",
     "name": "Laba Rugi Multi Tahun", "name_en": "P&L, year on year",
     "path": "/finance/reports/pnl-columns?basis=yearly",
     "params": ["year", "years"],
     "about": "Several years side by side."},
    {"key": "pnl-compare", "group": "Laba Rugi",
     "name": "Laba Rugi Perbandingan Periode",
     "name_en": "P&L, period against period",
     "path": "/finance/reports/pnl-columns?basis=compare",
     "params": ["year", "month"],
     "about": "This period against the one before it, with the difference."},
    {"key": "pnl-budget", "group": "Laba Rugi",
     "name": "Laba Rugi Perbandingan Anggaran",
     "name_en": "P&L against budget",
     "path": "/finance/reports/pnl-budget", "params": ["year", "month"],
     "about": "Actual against what was planned, on the same basis Monitor "
              "Anggaran uses."},
    {"key": "balance-sheet", "group": "Neraca",
     "name": "Neraca (Standar)", "name_en": "Balance sheet (standard)",
     "path": "/finance/reports/balance-sheet", "params": [],
     "about": "Where we stand right now."},
    {"key": "balance-sheet-at", "group": "Neraca",
     "name": "Neraca per Tanggal", "name_en": "Balance sheet as at a date",
     "path": "/finance/reports/balance-sheet-at", "params": ["on", "compare_to"],
     "about": "As at any date, or two dates side by side — walked from the "
              "journal, because a running balance cannot answer 'as at March'."},
    {"key": "cash-flow", "group": "Arus Kas",
     "name": "Arus Kas (Tidak Langsung)",
     "name_en": "Cash flow (indirect)",
     "path": "/finance/reports/cash-flow-indirect", "params": ["year", "month"],
     "about": "From net income to the change in the bank, and whether the "
              "two agree."},
    {"key": "cash-projection", "group": "Arus Kas",
     "name": "Proyeksi Arus Kas (Komitmen)",
     "name_en": "Cash projection (from commitments)",
     "path": "/finance/reports/cash-projection?basis=commitments",
     "params": ["months"],
     "about": "From invoices already issued and not yet paid. Conservative: "
              "it projects nothing that has not been agreed."},
    {"key": "cash-projection-budget", "group": "Arus Kas",
     "name": "Proyeksi Arus Kas (Anggaran)",
     "name_en": "Cash projection (from budget)",
     "path": "/finance/reports/cash-projection?basis=budget",
     "params": ["months"],
     "about": "From the plan rather than from obligations — it covers months "
              "no invoice exists for yet."},
    {"key": "purchase-recap", "group": "Rekap",
     "name": "Rekap Pembelian", "name_en": "Purchases recap",
     "path": "/finance/reports/purchase-recap", "params": ["year", "month"], "history": True,
     "roles": ["finance", "manager", "director"],
     "about": "The month's approved purchasing POs, by supplier, in rupiah."},
    {"key": "sales-recap", "group": "Rekap",
     "name": "Rekap Penjualan", "name_en": "Sales recap",
     "path": "/finance/reports/sales-recap", "params": ["year", "month"], "history": True,
     "about": "The month's issued invoices, by customer: DPP, PPN, total and "
              "what is paid."},
    {"key": "payables-recap", "group": "Rekap",
     "name": "Rekap Hutang", "name_en": "Payables recap",
     "path": "/finance/reports/payables-recap", "params": [], "history": True,
     "roles": ["finance", "manager", "director"],
     "about": "What we owe each supplier today — received and not yet paid, "
              "and for how long."},
    {"key": "receivables-recap", "group": "Rekap",
     "name": "Rekap Piutang", "name_en": "Receivables recap",
     "path": "/finance/reports/receivables-recap", "params": [], "history": True,
     "about": "What each customer owes us today, how far past due, and the "
              "aging buckets."},
    {"key": "sales-detail", "group": "Penjualan",
     "name": "Rincian Penjualan Bersih Barang per Pelanggan",
     "name_en": "Net sales of goods per customer",
     "path": "/finance/reports/sales-detail", "params": ["from", "to"],
     "page": "/finance/sales-detail",
     "roles": ["finance", "manager", "director"],
     "about": "Per customer, per item, invoice by invoice: quantity, net sales, "
              "HPP and gross profit — the Accurate report, from this system's invoices."},
    {"key": "general-ledger", "group": "Buku Besar",
     "name": "Buku Besar", "name_en": "General ledger",
     "path": "/finance/reports/general-ledger", "params": ["year", "month"],
     "roles": ["finance", "manager", "director"],
     "about": "Every account for the month: opening, each line, debit, credit "
              "and closing — the same as each account's own ledger."},
]


@router.get("/catalogue")
async def catalogue(u: User = Depends(get_current_user)):
    """Daftar Laporan — what can be run, and what each one is for. A report
    that names its roles is listed only to them."""
    mine = [r for r in CATALOGUE if not r.get("roles") or u.role in r["roles"]]
    return {"reports": mine,
            "groups": list(dict.fromkeys(r["group"] for r in mine))}


@router.get("/pnl-columns")
async def pnl_columns(
    basis: str = "monthly",
    year: int | None = None,
    month: int | None = None,
    months: int = 12,
    years: int = 3,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    """The profit report over several spans at once.

    Four shapes, one engine: by month, by quarter, by year, and this period
    against the one before it.
    """
    year = year or _today().year
    if basis == "quarterly":
        spans = multi.quarter_spans(year)
    elif basis == "yearly":
        span_years = list(range(year - max(1, min(years, 10)) + 1, year + 1))
        spans = multi.year_spans(span_years)
    elif basis == "compare":
        month = month or _today().month
        prev_year, prev_month = (year, month - 1) if month > 1 else (year - 1, 12)
        spans = (multi.month_spans(prev_year, [prev_month])
                 + multi.month_spans(year, [month]))
    else:
        basis = "monthly"
        spans = multi.month_spans(year, list(range(1, max(1, min(months, 12)) + 1)))

    data = await multi.pnl_columns(db, spans)
    if basis == "compare" and len(data["columns"]) == 2:
        # The reason to run this rather than two reports: the difference,
        # worked out once rather than by eye.
        for section in data["sections"]:
            for row in section["accounts"]:
                row["change"] = round(row["values"][1] - row["values"][0], 2)
            section["change"] = round(section["totals"][1] - section["totals"][0], 2)
        data["change"] = {
            k: round(data["column_totals"][1][k] - data["column_totals"][0][k], 2)
            for k in data["column_totals"][0]
        }
    return {"basis": basis, "year": year, **data}


@router.get("/pnl-budget")
async def pnl_budget(
    year: int | None = None, month: int | None = None,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    """Laba Rugi Perbandingan Anggaran."""
    return await multi.pnl_vs_budget(db, year=year or _today().year, month=month)


@router.get("/balance-sheet-at")
async def balance_sheet_at(
    on: date | None = None, compare_to: date | None = None,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    """Neraca per Tanggal, optionally beside a second date."""
    return await multi.balance_sheet_at(db, on or _today(), compare_to)


@router.get("/cash-flow-indirect")
async def cash_flow_indirect(
    year: int | None = None, month: int | None = None,
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    """Arus Kas (tidak langsung), with its own reconciliation."""
    today = _today()
    if frm and to:
        start, end = frm, to
    elif month:
        year = year or today.year
        start, end = date(year, month, 1), multi.month_end(year, month)
    else:
        year = year or today.year
        start, end = date(year, 1, 1), date(year, 12, 31)
    return await multi.cash_flow_indirect(db, start, end)


@router.get("/cash-projection")
async def cash_projection(
    basis: str = "commitments", months: int = 6,
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    """Proyeksi Arus Kas, from obligations or from the plan."""
    if basis not in ("commitments", "budget"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "basis is 'commitments' or 'budget'.")
    return await multi.cash_projection(db, months=months, basis=basis)


# ─── Rekap & Buku Besar ──────────────────────────────────────────────────────
# Asked for by finance: four recaps (purchases, sales, what we owe, what we
# are owed) and the general ledger, in the same catalogue as the rest.
#
# Purchases, payables and the general ledger carry what we pay suppliers —
# admin, who can open the catalogue for the sales side, is kept off them as
# everywhere else.

def _month(year: int | None, month: int | None) -> tuple[date, date, str]:
    today = _office_today()
    y, m = year or today.year, month or today.month
    if not 1 <= m <= 12:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "month must be 1–12")
    start = date(y, m, 1)
    end = date(y + (m == 12), m % 12 + 1, 1)
    return start, end, f"{y}-{m:02d}"


def _office_today() -> date:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.core.config import settings
    return datetime.now(ZoneInfo(settings.TIMEZONE or "Asia/Jakarta")).date()


def _no_admin(user: User) -> None:
    if Role(user.role) == Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Supplier costs are finance's and management's.")


def _aging_bucket(days_overdue: int | None) -> str:
    if days_overdue is None or days_overdue <= 0:
        return "current"
    if days_overdue <= 30:
        return "1-30"
    if days_overdue <= 60:
        return "31-60"
    if days_overdue <= 90:
        return "61-90"
    return "90+"


AGING = ["current", "1-30", "31-60", "61-90", "90+"]


def _span(year: int | None, month: int | None, all_time: bool):
    """A month, or — `all` — the whole history, with no bounds."""
    if all_time:
        return None, None, "All time"
    return _month(year, month)


def _by_month(rows: list[dict], value: str) -> list[dict]:
    """The rows of a whole-history recap added up month by month, newest first."""
    months: dict[str, dict] = {}
    for r in rows:
        d = r["date"]
        key = d.strftime("%Y-%m") if d else "—"
        m = months.setdefault(key, {"period": key, "count": 0, "total": 0.0})
        m["count"] += 1
        m["total"] += r[value] or 0
    for m in months.values():
        m["total"] = round(m["total"], 2)
    return sorted(months.values(), key=lambda m: m["period"], reverse=True)


@router.get("/purchase-recap")
async def purchase_recap(
    year: int | None = None, month: int | None = None,
    all: bool = Query(False, description="the whole history, every month"),
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user),
):
    """Rekap Pembelian: the purchasing POs of a month, by supplier, in rupiah.

    Approved orders only — one waiting for the director isn't a purchase yet,
    a cancelled one never was. A foreign order with no rate is listed but
    can't be added up in rupiah, and is counted so the total says so.
    `all`: every month there has been, with a month-by-month total."""
    _no_admin(user)
    from app.models.operation import Project
    from app.models.purchasing import Supplier, SupplierPO
    from app.services.ledger import po_value_idr

    start, end, label = _span(year, month, all)
    day = func.coalesce(SupplierPO.po_date, func.date(SupplierPO.created_at))
    stmt = select(SupplierPO).where(
        SupplierPO.status.not_in(("pending_approval", "cancelled", "rejected", "draft")))
    if not all:
        stmt = stmt.where(day >= start, day < end)
    pos = (await db.scalars(stmt.order_by(day.asc(), SupplierPO.number.asc()))).all()
    sups = {s.id: s.name for s in (await db.scalars(select(Supplier).where(
        Supplier.id.in_({p.supplier_id for p in pos if p.supplier_id}))))} if pos else {}
    projs = {p.id: p.code for p in (await db.scalars(select(Project).where(
        Project.id.in_({p.project_id for p in pos if p.project_id}))))} if pos else {}

    groups: dict = {}
    total = 0.0
    no_rate = 0
    for p in pos:
        idr = po_value_idr(p)
        name = sups.get(p.supplier_id) or "—"
        g = groups.setdefault(name, {"supplier": name, "count": 0, "total_idr": 0.0,
                                     "rows": []})
        g["count"] += 1
        g["total_idr"] += idr or 0
        total += idr or 0
        no_rate += idr is None
        g["rows"].append({
            "po_id": str(p.id), "number": p.number,
            "date": p.po_date or (p.created_at.date() if p.created_at else None),
            "project": projs.get(p.project_id), "currency": (p.currency or "IDR").upper(),
            "total": float(p.total or 0),
            "fx_rate": float(p.fx_rate) if p.fx_rate else None,
            "total_idr": idr, "received_idr": float(p.payable_amount or 0),
            "status": p.status,
        })
    out = sorted(groups.values(), key=lambda g: -g["total_idr"])
    for g in out:
        g["total_idr"] = round(g["total_idr"], 2)
    return {"period": label, "start": start, "end": end, "all": all, "groups": out,
            "count": len(pos), "total_idr": round(total, 2), "without_rate": no_rate,
            "months": _by_month([r for g in out for r in g["rows"]], "total_idr")}


SALES_STATUSES = ("approved", "issued", "partial", "overdue", "paid")


@router.get("/sales-recap")
async def sales_recap(
    year: int | None = None, month: int | None = None,
    all: bool = Query(False, description="the whole history, every month"),
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    """Rekap Penjualan: the invoices issued in a month, by customer — DPP,
    PPN and total, and how much of each is paid. Drafts and invoices still
    waiting on finance aren't sales yet. `all`: every month there has been,
    with a month-by-month total."""
    from app.models.finance import Invoice, Payment
    from app.models.operation import Project

    start, end, label = _span(year, month, all)
    stmt = select(Invoice).where(Invoice.status.in_(SALES_STATUSES))
    if not all:
        stmt = stmt.where(Invoice.issue_date >= start, Invoice.issue_date < end)
    invs = (await db.scalars(
        stmt.order_by(Invoice.issue_date.asc(), Invoice.number.asc()))).all()
    ids = [i.id for i in invs]
    paid = dict((await db.execute(
        select(Payment.invoice_id, func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.invoice_id.in_(ids)).group_by(Payment.invoice_id))).all()) if ids else {}
    custs = {c.id: c.company_name for c in (await db.scalars(select(Customer).where(
        Customer.id.in_({i.customer_id for i in invs}))))} if invs else {}
    projs = {p.id: p.code for p in (await db.scalars(select(Project).where(
        Project.id.in_({i.project_id for i in invs if i.project_id}))))} if invs else {}

    groups: dict = {}
    tot = {"amount": 0.0, "tax": 0.0, "total": 0.0, "paid": 0.0}
    for i in invs:
        name = custs.get(i.customer_id) or "—"
        g = groups.setdefault(name, {"customer": name, "count": 0, "amount": 0.0,
                                     "tax": 0.0, "total": 0.0, "paid": 0.0, "rows": []})
        row = {"invoice_id": str(i.id), "number": i.number, "date": i.issue_date,
               "due_date": i.due_date, "project": projs.get(i.project_id),
               "amount": float(i.amount or 0), "tax": float(i.tax_amount or 0),
               "total": float(i.total or 0), "paid": float(paid.get(i.id) or 0),
               "status": i.status}
        g["rows"].append(row)
        g["count"] += 1
        for k in ("amount", "tax", "total", "paid"):
            g[k] += row[k]
            tot[k] += row[k]
    out = sorted(groups.values(), key=lambda g: -g["total"])
    for g in out:
        for k in ("amount", "tax", "total", "paid"):
            g[k] = round(g[k], 2)
    return {"period": label, "start": start, "end": end, "all": all, "groups": out,
            "count": len(invs), **{k: round(v, 2) for k, v in tot.items()},
            "months": _by_month([r for g in out for r in g["rows"]], "total")}


def _sales_detail_window(frm: date | None, to: date | None) -> tuple[date, date]:
    today = date.today()
    start = frm or today.replace(day=1)
    end = to or today
    if end < start:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "“To” is before “from”.")
    return start, end


@router.get("/sales-detail")
async def sales_detail(
    frm: date | None = Query(None, alias="from"), to: date | None = None,
    customer_id: UUID | None = None, q: str | None = None,
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user),
):
    """Rincian Penjualan Bersih Barang per Pelanggan: per customer, per item,
    each invoice line — quantity, net sales, HPP, gross profit
    (services/sales_detail). This month to date unless a window is given."""
    _no_admin(user)
    from app.services.sales_detail import build
    start, end = _sales_detail_window(frm, to)
    return await build(db, start, end, customer_id=customer_id, q=q)


@router.get("/sales-detail/export.{ext}")
async def sales_detail_export(
    ext: str, frm: date | None = Query(None, alias="from"), to: date | None = None,
    customer_id: UUID | None = None, q: str | None = None,
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user),
):
    """The same report as a PDF or an Excel sheet, laid out as Accurate prints it."""
    _no_admin(user)
    if ext not in ("pdf", "xlsx"):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    from app.services.sales_detail import build
    from app.services.sales_detail_export import render_pdf, render_xlsx
    start, end = _sales_detail_window(frm, to)
    data = await build(db, start, end, customer_id=customer_id, q=q)
    if ext == "pdf":
        body, media = render_pdf(data), "application/pdf"
    else:
        body = render_xlsx(data)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    name = f"penjualan-per-pelanggan-{start.isoformat()}-{end.isoformat()}.{ext}"
    return Response(content=body, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/payables-recap")
async def payables_recap(
    all: bool = Query(False, description="every order, paid ones too, with what was paid"),
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user),
):
    """Rekap Hutang: what we owe each supplier today — goods received and not
    yet paid, order by order, with how long it has been owed. The same
    figures as Finance › Payables, added up per supplier.

    `all`: the whole history — every purchasing PO, settled ones included,
    with each payment made on it."""
    _no_admin(user)
    from app.api.v1.endpoints.finance import list_payables

    today = _office_today()
    book = await list_payables(show="all" if all else "owed", db=db)
    groups: dict = {}
    total = received_all = paid_all = 0.0
    for r in book["items"]:
        out = float(r["outstanding"] or 0)
        if out <= 0.004 and not all:
            continue
        name = r["supplier_name"] or "—"
        g = groups.setdefault(name, {"supplier": name, "count": 0, "outstanding": 0.0,
                                     "received": 0.0, "paid": 0.0, "rows": []})
        last = r.get("last_received_at")
        days = (today - last).days if last and out > 0.004 else None
        g["rows"].append({
            "po_id": r["po_id"], "number": r["po_number"], "po_date": r["po_date"],
            "order_idr": r.get("order_total_idr"),
            "received_idr": r["received_value"], "paid": r["paid"], "outstanding": out,
            "last_received_at": last, "days_owed": days, "status": r["status"],
            "payments": [{"date": p["paid_at"], "amount": p["amount"],
                          "bank": p.get("bank_name"), "reference": p.get("reference")}
                         for p in r.get("payments") or []],
        })
        g["count"] += 1
        g["outstanding"] += out
        g["received"] += float(r["received_value"] or 0)
        g["paid"] += float(r["paid"] or 0)
        total += out
        received_all += float(r["received_value"] or 0)
        paid_all += float(r["paid"] or 0)
    out = sorted(groups.values(), key=lambda g: (-g["outstanding"], -g["received"]))
    for g in out:
        for k in ("outstanding", "received", "paid"):
            g[k] = round(g[k], 2)
        if all:
            g["rows"].sort(key=lambda x: str(x["po_date"] or ""), reverse=True)
        else:
            g["rows"].sort(key=lambda x: -(x["days_owed"] or 0))
    return {"as_of": today, "all": all, "groups": out, "outstanding": round(total, 2),
            "received": round(received_all, 2), "paid": round(paid_all, 2),
            "count": sum(g["count"] for g in out)}


@router.get("/receivables-recap")
async def receivables_recap(
    all: bool = Query(False, description="every invoice, paid ones too, with what was paid"),
    db: AsyncSession = Depends(get_db), _u: User = Depends(get_current_user),
):
    """Rekap Piutang: what each customer owes us today — every unpaid or
    part-paid invoice, how far past due it is, and the aging buckets, per
    customer and in total.

    `all`: the whole history — every invoice issued, paid ones included,
    with each payment received on it. The aging still counts only what is
    owed."""
    from app.models.finance import OUTSTANDING_INVOICE_STATUSES, Invoice, Payment
    from app.models.operation import Project

    today = _office_today()
    invs = (await db.scalars(
        select(Invoice).where(Invoice.status.in_(
            SALES_STATUSES if all else OUTSTANDING_INVOICE_STATUSES))
        .order_by(Invoice.due_date.asc().nullslast(), Invoice.number.asc())
    )).all()
    ids = [i.id for i in invs]
    paid = dict((await db.execute(
        select(Payment.invoice_id, func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.invoice_id.in_(ids)).group_by(Payment.invoice_id))).all()) if ids else {}
    pays: dict = {}
    if all and ids:
        for p in (await db.scalars(select(Payment).where(Payment.invoice_id.in_(ids))
                                   .order_by(Payment.created_at.asc()))).all():
            pays.setdefault(p.invoice_id, []).append({
                "date": p.paid_at or p.created_at,
                "amount": float(p.amount or 0), "reference": p.reference})
    custs = {c.id: c.company_name for c in (await db.scalars(select(Customer).where(
        Customer.id.in_({i.customer_id for i in invs}))))} if invs else {}
    projs = {p.id: p.code for p in (await db.scalars(select(Project).where(
        Project.id.in_({i.project_id for i in invs if i.project_id}))))} if invs else {}

    groups: dict = {}
    buckets = dict.fromkeys(AGING, 0.0)
    total = billed = paid_all = 0.0
    for i in invs:
        out = round(float(i.total or 0) - float(paid.get(i.id) or 0), 2)
        if out <= 0.004 and not all:
            continue
        owed = out > 0.004
        overdue = (today - i.due_date).days if i.due_date and owed else None
        b = _aging_bucket(overdue)
        name = custs.get(i.customer_id) or "—"
        g = groups.setdefault(name, {"customer": name, "count": 0, "outstanding": 0.0,
                                     "total": 0.0, "paid": 0.0,
                                     "buckets": dict.fromkeys(AGING, 0.0), "rows": []})
        g["rows"].append({
            "invoice_id": str(i.id), "number": i.number, "date": i.issue_date,
            "due_date": i.due_date, "project": projs.get(i.project_id),
            "total": float(i.total or 0), "paid": float(paid.get(i.id) or 0),
            "outstanding": max(out, 0.0),
            "days_overdue": overdue if (overdue or 0) > 0 else 0,
            "bucket": b if owed else None, "status": i.status,
            "payments": pays.get(i.id, []),
        })
        g["count"] += 1
        g["total"] += float(i.total or 0)
        g["paid"] += float(paid.get(i.id) or 0)
        billed += float(i.total or 0)
        paid_all += float(paid.get(i.id) or 0)
        if owed:
            g["outstanding"] += out
            g["buckets"][b] += out
            buckets[b] += out
            total += out
    out = sorted(groups.values(), key=lambda g: (-g["outstanding"], -g["total"]))
    for g in out:
        for k in ("outstanding", "total", "paid"):
            g[k] = round(g[k], 2)
        g["buckets"] = {k: round(v, 2) for k, v in g["buckets"].items()}
        if all:
            g["rows"].sort(key=lambda x: str(x["date"] or ""), reverse=True)
    return {"as_of": today, "all": all, "groups": out, "outstanding": round(total, 2),
            "total": round(billed, 2), "paid": round(paid_all, 2),
            "buckets": {k: round(v, 2) for k, v in buckets.items()},
            "count": sum(g["count"] for g in out)}


@router.get("/general-ledger")
async def general_ledger(
    year: int | None = None, month: int | None = None,
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user),
):
    """Buku Besar: every account for a month — opening, each line, debit,
    credit, closing. Read exactly as each account's own ledger page reads it
    (services/account_history), so the two always agree; an account with no
    balance and nothing in the month is left out."""
    _no_admin(user)
    from app.services.account_history import account_events, walk

    start, end, label = _month(year, month)
    accounts = (await db.scalars(
        select(Account).where(Account.is_parent.is_(False))
        .order_by(Account.account_no.asc()))).all()
    events = await account_events(db, accounts)
    rows = []
    tot_d = tot_c = 0.0
    for a in accounts:
        w = walk(events[a.account_no], start, end, 300)
        if not w["items"] and abs(w["opening_balance"]) < 0.005:
            continue
        rows.append({"account_no": a.account_no, "name": a.name,
                     "account_type": a.account_type, **w})
        tot_d += w["total_debit"]
        tot_c += w["total_credit"]
    return {"period": label, "start": start, "end": end, "accounts": rows,
            "total_debit": round(tot_d, 2), "total_credit": round(tot_c, 2)}
