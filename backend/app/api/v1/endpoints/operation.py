"""Operation: projects, work orders, drawings, deliveries."""

import re
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from fastapi import (
    APIRouter, Depends, File, Form, HTTPException, UploadFile, status,
)
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.approval import file_or_revise, request_approval
from app.core.db import get_db
from app.core.deps import get_current_user
from app.core.permissions import Role, require_min, staff_except
from app.models.attachment import Attachment
from app.models.crm import Customer, CustomerContact
from app.models.finance import Invoice
from app.models.operation import (
    DeliveryOrder, Drawing, Project, WorkOrder, advance_project_status,
)
from app.models.purchasing import PurchaseRequest
from app.models.quotation import Quotation
from app.models.user import User
from app.services import storage

# Operations data (projects, work orders, deliveries) is internal-only.
# External portal users (customer/supplier) get their scoped views via the
# portal router, never the raw operation endpoints. require_min(SALES) admits
# every internal employee (sales tier and up) and blocks the tier-0 externals.
# Closed to HR — jobs, drawings and deliveries aren't people work.
router = APIRouter(dependencies=[Depends(staff_except(Role.HR))])


def _can_see_project_money(user: User) -> bool:
    """Whether this user may see a project's deal economics.

    Purchasing works the procurement side — items requested, suppliers,
    goods receipt, QC — and has no business reason to see PO value,
    margins, or invoice amounts. Everyone else (sales on their own
    customers, admin, finance, manager, director) may. We blank the
    numbers to None rather than dropping the keys so the API shape stays
    stable for the frontend.
    """
    return Role(user.role) != Role.PURCHASING


def _can_see_project_cost(user: User) -> bool:
    """Whether this user may see what the goods cost us.

    Purchasing obviously may — it is their number. **Admin may not.** They run
    the customer side of a job: drawings for the customer, logistics, delivery,
    invoicing. What we paid the vendor is not part of any of that, and it is
    the one figure that maps a customer to a supplier's price.

    The margin fields go with it rather than being gated separately, because a
    margin next to a PO value *is* the cost — subtract one from the other.
    """
    return Role(user.role) not in (Role.ADMIN,)


def _drawing_attachment_id(file_url: str | None) -> str | None:
    """The attachment UUID behind a drawing's download URL, if any.

    Drawings store a URL rather than a foreign key, so this is how the
    frontend gets an id it can hand to the in-page preview modal.
    """
    m = re.search(r"/attachments/([0-9a-fA-F-]{36})/download", file_url or "")
    return m.group(1) if m else None


def _drawing_row(d, deciders: dict, atts: dict | None = None) -> dict:
    # Preview needs an attachment id and a filename: the modal infers the MIME
    # type from the extension when the stored content_type is generic. A
    # drawing filed as a link has no file to preview — the page opens the URL.
    att_id = _drawing_attachment_id(d.file_url)
    att = (atts or {}).get(att_id)
    return {
        "id": str(d.id), "revision": d.revision, "file_url": d.file_url,
        "attachment_id": att_id,
        "file_name": att.filename if att else None,
        "file_content_type": att.content_type if att else None,
        "external_url": att.external_url if att else None,
        "is_link": bool(att and att.external_url),
        "kind": d.kind, "status": d.status, "notes": d.notes,
        "source_drawing_id": str(d.source_drawing_id) if d.source_drawing_id else None,
        "customer_decision_at": d.customer_decision_at,
        "decided_at": d.decided_at,
        "decided_by": str(d.decided_by) if d.decided_by else None,
        "decided_by_name": deciders.get(d.decided_by) if d.decided_by else None,
        "uploaded_by": str(d.uploaded_by) if d.uploaded_by else None,
        "uploaded_by_name": deciders.get(d.uploaded_by) if d.uploaded_by else None,
        "created_at": d.created_at,
    }


def _can_see_project_customer(user: User) -> bool:
    """Whether this user may see the customer identity behind a project.

    Same customer-blindness rule as the PO screens — purchasing shouldn't
    map customer ↔ supplier. Blank the name (surface a neutral code
    fallback client-side) but keep the API shape.
    """
    return Role(user.role) != Role.PURCHASING


@router.get("/projects")
async def list_projects(db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_user)):
    stmt = (
        select(Project)
        .where(Project.is_deleted.is_(False))
        .order_by(Project.created_at.desc())
    )
    # Sales only sees projects belonging to their own customers
    if Role(user.role) == Role.SALES:
        stmt = stmt.join(Customer, Project.customer_id == Customer.id).where(
            Customer.sales_pic_id == user.id
        )
    rows = (await db.scalars(stmt)).all()
    # Batch-load customer records so the list can show the customer name and
    # the customer's sales rep in a single trip (the previous version had to
    # N+1 to render the sales-rep column and just skipped it).
    cust_ids = {p.customer_id for p in rows if p.customer_id}
    customers_by_id: dict = {}
    if cust_ids:
        for c in (await db.scalars(
            select(Customer).where(Customer.id.in_(cust_ids))
        )).all():
            customers_by_id[c.id] = c
    sales_ids = {
        c.sales_pic_id for c in customers_by_id.values() if c.sales_pic_id
    }
    sales_by_id: dict = {}
    if sales_ids:
        for u in (await db.scalars(
            select(User).where(User.id.in_(sales_ids))
        )).all():
            sales_by_id[u.id] = u.full_name
    show_money = _can_see_project_money(user)
    # A margin is the sell price minus the cost, so it needs both
    # permissions — showing it to someone barred from either half
    # hands them the half they were barred from.
    show_margin = show_money and _can_see_project_cost(user)
    show_customer = _can_see_project_customer(user)
    out = []
    for p in rows:
        cust = customers_by_id.get(p.customer_id)
        rep_id = cust.sales_pic_id if cust else None
        out.append({
            "id": str(p.id), "code": p.code,
            # Purchasing sees a neutral "Order {code}" placeholder — the
            # customer identity + the sales rep are both hidden so no
            # customer ↔ supplier map can be inferred.
            "customer_id": str(p.customer_id) if show_customer else None,
            "customer_name": (cust.company_name if cust else None)
                             if show_customer else f"Order {p.code}",
            "sales_pic_id": str(rep_id) if (rep_id and show_customer) else None,
            "sales_pic_name": sales_by_id.get(rep_id) if (rep_id and show_customer) else None,
            "status": p.status,
            "po_value": float(p.po_value) if show_money else None,
            "target_delivery": p.target_delivery, "actual_delivery": p.actual_delivery,
            "margin_estimate": float(p.margin_estimate) if show_margin else None,
            "margin_actual": float(p.margin_actual) if show_margin else None,
        })
    return out


@router.get("/projects/{project_id}")
async def get_project(project_id: UUID,
                      db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_user)):
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    customer = await db.get(Customer, p.customer_id) if p.customer_id else None
    quotation = await db.get(Quotation, p.quotation_id) if p.quotation_id else None
    if Role(user.role) == Role.SALES and (
        not customer or customer.sales_pic_id != user.id
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    show_money = _can_see_project_money(user)
    # A margin is the sell price minus the cost, so it needs both
    # permissions — showing it to someone barred from either half
    # hands them the half they were barred from.
    show_margin = show_money and _can_see_project_cost(user)
    show_customer = _can_see_project_customer(user)
    return {
        "id": str(p.id), "code": p.code, "status": p.status,
        # The customer's own PO number, copied onto the job. It names the
        # customer as surely as the company field does — half of them read
        # "PO/ADARO/2026/…" — so it goes wherever the name goes.
        "po_number": p.po_number if show_customer else None,
        "po_date": p.po_date,
        "po_value": float(p.po_value or 0) if show_money else None,
        "start_date": p.start_date,
        "target_delivery": p.target_delivery,
        "actual_delivery": p.actual_delivery,
        "margin_estimate": float(p.margin_estimate or 0) if show_margin else None,
        "margin_actual": float(p.margin_actual or 0) if show_margin else None,
        # Shipping timeline + import flags — exposed so the timeline editor
        # can pre-fill the form instead of making purchasing retype every save.
        "is_import": bool(p.is_import),
        "origin_location": p.origin_location,
        "est_ship_from_origin": p.est_ship_from_origin,
        "act_ship_from_origin": p.act_ship_from_origin,
        "est_arrive_our_warehouse": p.est_arrive_our_warehouse,
        "act_arrive_our_warehouse": p.act_arrive_our_warehouse,
        "est_arrive_customer": p.est_arrive_customer,
        "act_arrive_customer": p.act_arrive_customer,
        # Purchasing gets a neutral placeholder — no customer identity leaks.
        "customer": (
            {
                "id": str(customer.id), "company_name": customer.company_name,
                "industry": customer.industry, "stage": customer.stage,
            } if (customer and show_customer)
            else ({"id": None, "company_name": f"Order {p.code}",
                   "industry": None, "stage": None} if customer else None)
        ),
        "quotation": {
            "id": str(quotation.id), "number": quotation.number,
            "status": quotation.status,
            "total": float(quotation.total or 0) if show_money else None,
        } if quotation else None,
        "created_at": p.created_at,
    }


@router.get("/projects/{project_id}/full")
async def project_full(project_id: UUID,
                       db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_user)):
    """Project + all related records, used by the project detail page."""
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")

    customer = await db.get(Customer, p.customer_id) if p.customer_id else None
    # Sales may only open their OWN customers' projects — the same scope
    # get_project enforces. Without this, /full (what the detail page actually
    # calls) leaked another rep's margins, invoices and supplier POs.
    if Role(user.role) == Role.SALES and (
        not customer or customer.sales_pic_id != user.id
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    quotation = await db.get(Quotation, p.quotation_id) if p.quotation_id else None

    work_orders = (await db.scalars(
        select(WorkOrder).where(WorkOrder.project_id == project_id)
        .order_by(WorkOrder.created_at.asc())
    )).all()
    deliveries = (await db.scalars(
        select(DeliveryOrder).where(DeliveryOrder.project_id == project_id)
        .order_by(DeliveryOrder.split_index.asc())
    )).all()
    invoices = (await db.scalars(
        select(Invoice).where(Invoice.project_id == project_id)
        .order_by(Invoice.issue_date.asc().nullslast())
    )).all()
    drawings = (await db.scalars(
        select(Drawing).where(Drawing.project_id == project_id)
        .order_by(Drawing.revision.desc())
    )).all()
    # User-id set for any name we render alongside a drawing/delivery action.
    # Must run AFTER drawings + deliveries are loaded.
    drawing_user_ids = {d.decided_by for d in drawings if d.decided_by} | {
        d.uploaded_by for d in drawings if d.uploaded_by
    } | {
        do.verified_by for do in deliveries if do.verified_by
    } | {
        do.approved_by for do in deliveries if do.approved_by
    }
    deciders: dict[UUID, str] = {}
    if drawing_user_ids:
        for u in (await db.scalars(select(User).where(User.id.in_(drawing_user_ids)))).all():
            deciders[u.id] = u.full_name

    # Batch-load the attachment behind each drawing so every row can carry the
    # id + filename the in-page preview needs. Must run AFTER drawings.
    drawing_atts: dict[str, Attachment] = {}
    _d_att_ids = {
        _drawing_attachment_id(d.file_url) for d in drawings
    } - {None}
    if _d_att_ids:
        for a in (await db.scalars(
            select(Attachment).where(Attachment.id.in_(
                [UUID(x) for x in _d_att_ids]
            ))
        )).all():
            drawing_atts[str(a.id)] = a

    # Batch-load invoice + delivery-order attachments so we can surface View
    # links on the project page without N+1 lookups. Must run AFTER invoices +
    # deliveries are loaded.
    from app.models.finance import Payment
    from app.models.payment_claim import PaymentClaim
    inv_files: dict[UUID, list[dict]] = {}
    do_files: dict[UUID, list[dict]] = {}
    # Payment claims + verified payments for each invoice — lets admin see
    # progress toward 'paid' on the project page and record new ones inline.
    claims_by_inv: dict[UUID, list[dict]] = {}
    paid_by_inv: dict[UUID, float] = {}
    inv_ids = [i.id for i in invoices]
    do_ids = [d.id for d in deliveries]
    if inv_ids:
        for a in (await db.scalars(
            select(Attachment).where(
                Attachment.owner_type == "invoice",
                Attachment.owner_id.in_(inv_ids),
            ).order_by(Attachment.created_at.asc())
        )).all():
            inv_files.setdefault(a.owner_id, []).append({
                "id": str(a.id), "filename": a.filename,
                "content_type": a.content_type,
                "kind": (a.description or "").strip("[]").split("]")[0] or None,
                "download_url": f"/api/v1/attachments/{a.id}/download",
            })
    if do_ids:
        for a in (await db.scalars(
            select(Attachment).where(
                Attachment.owner_type == "delivery_order",
                Attachment.owner_id.in_(do_ids),
            ).order_by(Attachment.created_at.asc())
        )).all():
            do_files.setdefault(a.owner_id, []).append({
                "id": str(a.id), "filename": a.filename,
                "content_type": a.content_type,
                "download_url": f"/api/v1/attachments/{a.id}/download",
            })
    do_approvals = await _do_approval_state(db, do_ids)

    if inv_ids:
        for c in (await db.scalars(
            select(PaymentClaim).where(PaymentClaim.invoice_id.in_(inv_ids))
            .order_by(PaymentClaim.created_at.asc())
        )).all():
            claims_by_inv.setdefault(c.invoice_id, []).append({
                "id": str(c.id), "amount": float(c.amount or 0),
                "paid_at": c.paid_at, "method": c.method,
                "reference": c.reference, "notes": c.notes,
                "status": c.status,
            })
        for row in (await db.execute(
            select(Payment.invoice_id, func.coalesce(func.sum(Payment.amount), 0))
            .where(Payment.invoice_id.in_(inv_ids))
            .group_by(Payment.invoice_id)
        )).all():
            paid_by_inv[row[0]] = float(row[1] or 0)
    # Customer PO that spawned this project — for the traceability chain
    # from quotation → PO → project so the header links back one step.
    from app.models.customer_po import CustomerPO
    customer_po = (await db.scalars(
        select(CustomerPO).where(CustomerPO.project_id == project_id)
        .order_by(CustomerPO.created_at.desc()).limit(1)
    )).first()

    purchase_requests = (await db.scalars(
        select(PurchaseRequest).where(PurchaseRequest.project_id == project_id)
        .order_by(PurchaseRequest.created_at.desc())
    )).all()
    from app.models.purchasing import Supplier, SupplierPO
    # Every order serving the job — its own, and one shared with other jobs
    # (named in `project_ids`). Only its own used to show, so a job covered by
    # a shared order read as having no supplier PO at all, while receiving
    # and payables counted it.
    from app.services.receiving import pos_for_project
    supplier_pos = sorted(await pos_for_project(db, project_id),
                          key=lambda x: x.created_at or datetime.min.replace(tzinfo=UTC),
                          reverse=True)
    supplier_name_by_id: dict[UUID, str] = {}
    if supplier_pos:
        sup_ids = {p.supplier_id for p in supplier_pos if p.supplier_id}
        if sup_ids:
            for s in (await db.scalars(
                select(Supplier).where(Supplier.id.in_(sup_ids))
            )).all():
                supplier_name_by_id[s.id] = s.name

    show_money = _can_see_project_money(user)
    # A margin is the sell price minus the cost, so it needs both
    # permissions — showing it to someone barred from either half
    # hands them the half they were barred from.
    show_margin = show_money and _can_see_project_cost(user)
    show_cost = _can_see_project_cost(user)
    _role = Role(user.role)
    # The customer side of the job: the customer's own PO, the invoice raised
    # against it, the delivery order that ships it. Purchasing buys — they do
    # not bill and they do not deliver to the customer — and a customer PO
    # number or a faktur pajak number names the customer in all but words,
    # which is the one thing this role is deliberately kept away from. Their
    # half of the job is untouched: the price request, the supplier orders and
    # their shipments, the drawings, the work orders, the dates.
    show_customer_docs = _can_see_project_customer(user)
    # The approved price request behind this project — so purchasing can see
    # exactly what to source. The selling price is gated to money-viewers
    # (hidden from purchasing); the buying cost to cost-viewers (hidden from
    # admin, who work the customer side and invoice against the sell price).
    price_request = None
    if p.price_request_id:
        from app.models.price_request import PriceRequest
        pr = await db.get(PriceRequest, p.price_request_id)
        if pr:
            pr_items = []
            for it in (pr.items or []):
                row = {
                    "line_no": it.get("line_no"), "description": it.get("description"),
                    "qty": it.get("qty"), "uom": it.get("uom"), "spec": it.get("spec"),
                }
                # Sales now see this card (they arrange the order), but not
                # what the goods cost us — as on a price request.
                if show_cost and Role(user.role) != Role.SALES:
                    row["cost_price"] = it.get("cost_price")
                if show_money:
                    row["sell_price"] = it.get("sell_price")
                pr_items.append(row)
            # Listed in the order set on this project, when one was; a line
            # added to the request since goes at the end, in its own order.
            order = [int(x) for x in (p.item_order or []) if str(x).lstrip("-").isdigit()]
            pos = {ln: i for i, ln in enumerate(order)}
            pr_items = [r for _, r in sorted(
                enumerate(pr_items),
                key=lambda ir: (pos.get(ir[1]["line_no"], len(order)), ir[0]))]
            # Lines the customer's PO didn't order: kept on the card, marked,
            # so purchasing doesn't source them (see services/ordered_lines).
            # This project's own batch: what its customer PO orders, line by
            # line and how much (a quotation ordered in batches has a project
            # per batch). Without one, every line the deal ordered.
            from app.services.ordered_lines import is_ordered, ordered_line_nos, project_po_lines
            _mine = await project_po_lines(db, p)
            _ordered = set(_mine) if _mine is not None else await ordered_line_nos(db, pr.id)
            for r in pr_items:
                r["ordered"] = is_ordered(r.get("line_no"), _ordered)
                if _mine is not None and r.get("line_no") in _mine \
                        and abs(_mine[r["line_no"]] - float(r.get("qty") or 0)) > 1e-6:
                    r["ordered_qty"] = _mine[r["line_no"]]
            price_request = {"id": str(pr.id), "number": pr.number,
                             "items": pr_items,
                             "custom_order": bool(order),
                             "not_ordered": sum(1 for r in pr_items if not r["ordered"])}
            # Does the order on this page still say what the deal says?
            #
            # The card reads the request live, so it is right whenever the
            # request is. What it cannot see on its own is the quotation the
            # deal was actually negotiated on — and an order placed before
            # quotation edits started reaching the request can be sitting
            # here describing something nobody agreed to any more. So it
            # asks, and says so, with the button to pull it across.
            if show_money:
                from app.services.price_request_sync import (
                    diff_against_quotation, quotation_for_request,
                )
                quote = await quotation_for_request(db, pr)
                if quote is not None:
                    drift = diff_against_quotation(pr, quote)
                    price_request["quotation_id"] = str(quote.id)
                    price_request["quotation_number"] = quote.number
                    price_request["quotation_status"] = quote.status
                    price_request["drift"] = drift
    # Sales rep in charge (the customer's account owner) so the detail page can
    # show who owns the deal.
    sales_rep = None
    if customer and customer.sales_pic_id:
        rep = await db.get(User, customer.sales_pic_id)
        if rep:
            sales_rep = {"id": str(rep.id), "name": rep.full_name}

    return {
        "project": {
            "id": str(p.id), "code": p.code, "status": p.status,
            # Same rule as the list: the customer's PO number is the customer.
            "po_number": p.po_number if show_customer_docs else None,
            "po_date": p.po_date,
            "po_value": float(p.po_value or 0) if show_money else None,
            "start_date": p.start_date,
            "target_delivery": p.target_delivery,
            "actual_delivery": p.actual_delivery,
            "margin_estimate": float(p.margin_estimate or 0) if show_margin else None,
            "margin_actual": float(p.margin_actual or 0) if show_margin else None,
            "qc_decision": p.qc_decision,
            "qc_passed_at": p.qc_passed_at,
            "qc_findings": (p.meta or {}).get("qc_findings"),
            "customer_received_at": p.customer_received_at,
            "created_at": p.created_at,
            # So the drawings card can say "skipped, by the director, because
            # …" instead of showing an empty shelf that reads as work missing.
            **_skip_payload(p),
            # And "asked, waiting for the director" — without it the row
            # offered the same button again after a reload, as if nothing had
            # been sent.
            "drawing_skip_pending": await _skip_pending(db, p.id),
            # Where the goods come from — "stock", "mixed" or None. Not for
            # sales, who isn't told what we have on the shelf.
            **({} if _role in (Role.SALES, Role.CUSTOMER, Role.SUPPLIER) else {
                "stock_source": await _job_source(db, p),
                "stock_qc_decision": (p.meta or {}).get("stock_qc_decision"),
                "stock_qc_passed_at": (p.meta or {}).get("stock_qc_passed_at"),
                "stock_qc_findings": (p.meta or {}).get("stock_qc_findings"),
                "stock_first_dos": (p.meta or {}).get("stock_first_dos") or [],
            }),
        },
        "price_request": price_request,
        # Null for anyone outside procurement and finance, which is how the
        # page knows to drop the card. Finance gets it read-only.
        "logistics": (await _logistics(db, p)) if _role in _LOGISTICS_VIEW_ROLES else None,
        "invoices": [] if not show_customer_docs else [
            {
                "id": str(inv.id), "number": inv.number, "status": inv.status,
                "type": inv.type, "termin_index": inv.termin_index,
                "issue_date": inv.issue_date, "due_date": inv.due_date,
                "amount": float(inv.amount or 0) if show_money else None,
                "tax_amount": float(inv.tax_amount or 0) if show_money else None,
                "total": float(inv.total or 0) if show_money else None,
                "faktur_pajak_no": inv.faktur_pajak_no,
                "faktur_pajak_status": inv.faktur_pajak_status,
                "approved_at": inv.approved_at,
                "notes": inv.notes,
                "files": inv_files.get(inv.id, []),
                "paid_amount": paid_by_inv.get(inv.id, 0.0) if show_money else None,
                "outstanding": (
                    max(0.0, float(inv.total or 0) - paid_by_inv.get(inv.id, 0.0))
                    if show_money else None
                ),
                "claims": claims_by_inv.get(inv.id, []),
            } for inv in invoices
        ],
        "sales_pic_id": sales_rep["id"] if (sales_rep and _can_see_project_customer(user)) else None,
        "sales_pic_name": sales_rep["name"] if (sales_rep and _can_see_project_customer(user)) else None,
        "customer": (
            {
                "id": str(customer.id), "company_name": customer.company_name,
                "industry": customer.industry, "stage": customer.stage,
            } if (customer and _can_see_project_customer(user))
            else ({"id": None, "company_name": f"Order {p.code}",
                   "industry": None, "stage": None} if customer else None)
        ),
        "quotation": {
            "id": str(quotation.id), "number": quotation.number,
            "status": quotation.status,
            "total": float(quotation.total or 0) if show_money else None,
        } if quotation else None,
        "customer_po": {
            "id": str(customer_po.id), "number": customer_po.number,
            "status": customer_po.status,
            "po_date": customer_po.po_date,
        } if (customer_po and show_customer_docs) else None,
        "work_orders": [
            {
                "id": str(w.id), "code": w.code, "stage": w.stage, "notes": w.notes,
                "started_at": w.started_at, "completed_at": w.completed_at,
            } for w in work_orders
        ],
        # Two lists, filtered by what this role may open. `drawings` keeps its
        # old name and carries the customer's — the ones sales, admin and the
        # customer portal were always looking at — so nothing that reads it
        # starts showing vendor sheets to the wrong people if it is missed.
        "drawings": [_drawing_row(d, deciders, drawing_atts) for d in drawings
                     if d.kind == "customer" and _may_see_drawing(_role, "customer")],
        "supplier_drawings": [_drawing_row(d, deciders, drawing_atts) for d in drawings
                              if d.kind == "supplier"
                              and _may_see_drawing(_role, "supplier")],
        "may_upload_drawing": {
            k: _may_upload_drawing(_role, k) for k in DRAWING_KINDS
        },
        "deliveries": [] if not show_customer_docs else [
            {
                "id": str(do.id), "number": do.number, "split_index": do.split_index,
                "courier": do.courier, "tracking_no": do.tracking_no,
                "delivered_at": do.delivered_at, "status": do.status,
                "items": do.items,
                "files": do_files.get(do.id, []),
                "verified_at": do.verified_at,
                "verified_by": str(do.verified_by) if do.verified_by else None,
                "verified_by_name": deciders.get(do.verified_by) if do.verified_by else None,
                # Finance's release of the sheet itself — what the page
                # keys "print this" off, and what freezes the row.
                "approved_at": do.approved_at,
                "approved_by": str(do.approved_by) if do.approved_by else None,
                "approved_by_name": (deciders.get(do.approved_by)
                                     if do.approved_by else None),
                # Where the release stands with finance: pending in their
                # inbox, or sent back with a reason the desk has to read
                # before it corrects the sheet and asks again.
                "approval": do_approvals.get(do.id),
                "remarks": do.remarks,
                "ship_to": do.ship_to, "attention": do.attention,
                "packages": list(do.packages or []),
            } for do in deliveries
        ],
        "purchase_requests": [
            {
                "id": str(pr.id), "number": pr.number, "status": pr.status,
                "items": pr.items, "created_at": pr.created_at,
            } for pr in purchase_requests
        ],
        # The orders placed with vendors for this job. Empty for admin — they
        # are barred from the supplier PO screens, and a card here listing the
        # vendor and its number would hand back everything those screens hold.
        # The shipments card is what they get instead: the dates, not the
        # vendor.
        "supplier_pos": [] if not show_cost else [
            {
                "id": str(p.id), "number": p.number, "status": p.status,
                "supplier_id": str(p.supplier_id) if p.supplier_id else None,
                "supplier_name": supplier_name_by_id.get(p.supplier_id),
                # One order for several jobs: its total is all of them.
                "shared": len({str(x) for x in (p.project_ids or []) if x}) > 1,
                "po_date": p.po_date,
                "quoted_lead_days": p.quoted_lead_days,
                "total": float(p.total or 0) if show_money else None,
                # The total is in the vendor's currency — a yuan order printed
                # as "Rp 127.273" understates it by the whole exchange rate.
                # The rate travels with it so the page can show both.
                "currency": (p.currency or "IDR").upper(),
                "fx_rate": (float(p.fx_rate) if p.fx_rate is not None else None)
                           if show_money else None,
                "items": p.items,
                "created_at": p.created_at,
            } for p in supplier_pos
        ],
    }


# ─── Mutations ───────────────────────────────────────────────────────────────

class ProjectPatch(BaseModel):
    status: str | None = None
    po_number: str | None = None
    start_date: str | None = None
    target_delivery: str | None = None
    actual_delivery: str | None = None
    margin_estimate: float | None = None
    margin_actual: float | None = None
    # Shipping timeline
    est_ship_from_origin: str | None = None
    act_ship_from_origin: str | None = None
    est_arrive_our_warehouse: str | None = None
    act_arrive_our_warehouse: str | None = None
    est_arrive_customer: str | None = None
    act_arrive_customer: str | None = None
    origin_location: str | None = None
    is_import: bool | None = None


DATE_FIELDS_PROTECTED = {
    "start_date", "target_delivery", "actual_delivery",
    "est_ship_from_origin", "act_ship_from_origin",
    "est_arrive_our_warehouse", "act_arrive_our_warehouse",
    "est_arrive_customer", "act_arrive_customer",
}
# Shipping / delivery dates that customers see — changes are director-gated.
SHIPPING_FIELDS = {
    "target_delivery", "actual_delivery",
    "est_ship_from_origin", "act_ship_from_origin",
    "est_arrive_our_warehouse", "act_arrive_our_warehouse",
    "est_arrive_customer", "act_arrive_customer",
}


def _apply_project_changes(p: Project, data: dict) -> None:
    # exclude_unset alone isn't enough: the frontend often sends an explicit
    # null for the date fields it isn't editing. Drop those nulls for date
    # columns so we never wipe an existing date by accident.
    for k, v in data.items():
        if v is None and k in DATE_FIELDS_PROTECTED:
            continue
        if not hasattr(p, k):
            continue
        # Date columns need real date objects under asyncpg — coerce ISO
        # strings (which arrive from the approval payload as JSON strings,
        # and from the PATCH schema as `str | None`).
        if k in DATE_FIELDS_PROTECTED and isinstance(v, str):
            try:
                v = date.fromisoformat(v)
            except ValueError as e:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"{k} must be a YYYY-MM-DD date",
                ) from e
        setattr(p, k, v)


@router.patch("/projects/{project_id}")
async def update_project(project_id: UUID,
                         payload: ProjectPatch,
                         db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_user)):
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    # Sales may only edit their OWN customers' projects (mirrors get_project).
    if Role(user.role) == Role.SALES:
        _cust = await db.get(Customer, p.customer_id) if p.customer_id else None
        if not _cust or _cust.sales_pic_id != user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN)
    data = payload.model_dump(exclude_unset=True)
    # The project status is driven by real events (advance_project_status),
    # never by a dropdown — writing it here would skip stages or move the
    # pipeline backwards. Only the director may force it as an escape hatch.
    if "status" in data and Role(user.role) != Role.DIRECTOR:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Project status follows the workflow — it can't be set directly.",
        )

    # Per-role shipping-leg ownership. Manager + director stay unrestricted
    # (they're the fallback for anything that goes sideways in ops).
    # - Purchasing books the origin leg: Est. + Actual shipped-from-origin,
    #   plus the is_import / origin_location metadata.
    # - Admin owns both arrival legs end to end: estimated AND actual
    #   arrival at our warehouse + at the customer's site. Nothing else
    #   on the shipping strip.
    # Attempting to write outside your lane returns a 403 so the API
    # matches the disabled fields in the UI.
    _PURCHASING_SHIPPING = {"est_ship_from_origin", "act_ship_from_origin"}
    _PURCHASING_META = {"is_import", "origin_location"}
    _ADMIN_SHIPPING = {
        "est_arrive_our_warehouse", "act_arrive_our_warehouse",
        "est_arrive_customer", "act_arrive_customer",
    }
    user_role = Role(user.role)
    if user_role == Role.SALES:
        # Sales has no lane on the shipping strip at all — not even a queued
        # one. Every date here is a promise about physical goods that sales is
        # not the one moving: purchasing books the origin leg, admin owns both
        # arrival legs, and the customer-facing target/actual delivery is the
        # director's. Letting a rep *propose* a date was worse than useless —
        # it looked like an edit to them, and arrived in the director's inbox
        # as a decision about a shipment the requester has no visibility of.
        bad = sorted(k for k in data
                     if k in SHIPPING_FIELDS or k in {"is_import", "origin_location"})
        if bad:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Delivery and shipping dates aren't sales' to set — "
                f"ask purchasing (origin) or admin (arrival). Got {bad}.",
            )
    if user_role == Role.PURCHASING:
        allowed = _PURCHASING_SHIPPING | _PURCHASING_META
        gated_keys = SHIPPING_FIELDS | {"is_import", "origin_location"}
        bad = sorted(k for k in data if k in gated_keys and k not in allowed)
        if bad:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Purchasing may only edit {sorted(allowed)} on the shipping "
                f"strip — got {bad}.",
            )
    elif user_role == Role.ADMIN:
        gated_keys = SHIPPING_FIELDS | {"is_import", "origin_location"}
        bad = sorted(k for k in data if k in gated_keys and k not in _ADMIN_SHIPPING)
        if bad:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Admin may only edit {sorted(_ADMIN_SHIPPING)} on the "
                f"shipping strip — got {bad}.",
            )

    # Changing a shipping/delivery date is director-gated: a non-director's
    # edit is filed for approval (with the whole patch) and applied only when
    # the director signs off. Director edits apply immediately.
    touches_shipping = any(k in SHIPPING_FIELDS for k in data)
    if touches_shipping and Role(user.role) != Role.DIRECTOR:
        # Don't queue a null that would only clear a protected date.
        queued = {k: v for k, v in data.items()
                  if not (v is None and k in DATE_FIELDS_PROTECTED)}
        # A date somebody is still settling gets edited more than once, so
        # this revises the request already waiting rather than stacking
        # another indistinguishable row. The reason names the dates and what
        # they become, not the field names that happen to hold them.
        def _pretty(k: str) -> str:
            return k.replace("est_", "est. ").replace("act_", "actual ").replace("_", " ")
        moved = ", ".join(
            f"{_pretty(k)} {getattr(p, k, None) or '—'} → {v or '—'}"
            for k, v in sorted(queued.items())
        ) or "no visible change"
        await file_or_revise(
            db,
            target_type="project",
            target_id=p.id,
            requested_by=user.id,
            required_role=Role.DIRECTOR,
            reason=f"Shipping update for {p.code}: {moved}",
            changes=queued,
        )
        return {"ok": True, "id": str(p.id), "pending_approval": True}

    _apply_project_changes(p, data)
    return {"ok": True, "id": str(p.id), "pending_approval": False}


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Soft-delete a project. Director-only escape hatch for cleaning up
    stale records (typically test data or projects created before a
    workflow reorder). The row stays in the DB with is_deleted=True so
    the historical PO / quotation / invoice chain isn't orphaned — the
    list endpoint already filters is_deleted=False.
    """
    if Role(user.role) != Role.DIRECTOR:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the director can delete a project.",
        )
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if p.is_deleted:
        return None
    p.is_deleted = True
    p.deleted_at = datetime.now(UTC)
    # Unlink from the customer PO so a director can re-file the same PO
    # later without a duplicate-project constraint clash.
    from app.models.customer_po import CustomerPO
    for po in (await db.scalars(
        select(CustomerPO).where(CustomerPO.project_id == project_id)
    )).all():
        po.project_id = None
    await db.flush()
    from app.core.audit import record as audit_record
    await audit_record(
        db, actor=user, action="delete", entity="project",
        entity_id=p.id,
        before={"code": p.code, "status": p.status,
                "customer_id": str(p.customer_id) if p.customer_id else None},
    )
    return None


# ─── Post-drawing logistics (purchasing) ─────────────────────────────────────
# Which import documents each delivery mode requires. Two weeks before the
# estimated delivery, purchasing must have these collected.
DOC_LABELS = {
    "invoice": "Invoice",
    "packing_list": "Packing list",
    "form_e": "Form E",
    "bill_of_lading": "Bill of Lading",
    "agent": "Agent details",
}
# Anything else that came with the shipment — a certificate, a photo, the
# freight agent's email — in every delivery mode. Optional: it holds as many
# files as are filed, needs no approval, and never blocks the delivery.
OTHER_DOCS = "other"
REQUIRED_DOCS = {
    # Goods bought locally, or bought abroad through an agent, only ever come
    # with the two commercial documents. The customs paperwork — Form E, the
    # bill of lading, the agent's own details — is the agent's problem in the
    # one case and doesn't exist in the other, so asking for it here only
    # blocks a delivery on a document nobody is ever going to produce.
    "local":         ["invoice", "packing_list"],
    "direct_import": ["invoice", "packing_list", "form_e", "bill_of_lading"],
    "agent":         ["invoice", "packing_list"],
}
# Import paperwork is procurement's file: purchasing collects it, the director
# signs it off. It used to be open to admin and manager as well, which put a
# customs pack on the screen of the two roles that never chase one.
_LOGISTICS_ROLES = {Role.PURCHASING, Role.DIRECTOR}
# Finance reads the card and opens the documents — the import duties and
# freight it books are against the customs pack — but collects, uploads and
# approves nothing. Admin does not see it.
_LOGISTICS_VIEW_ROLES = _LOGISTICS_ROLES | {Role.FINANCE}
# Who adds to and takes off "Others": finance as well — it is where the
# freight invoice and the duty slip they pay against go.
_OTHER_DOCS_ROLES = _LOGISTICS_ROLES | {Role.FINANCE}
DOCS_DUE_WINDOW_DAYS = 14

# ── Drawings, and who they belong to ─────────────────────────────────────────
#
# Two documents, not one pile. The **supplier drawing** is what the vendor sent
# us — it is procurement's side of the job and names the vendor. The **customer
# drawing** is what we put in front of the customer for approval, and it is
# *drawn up from* the supplier's rather than being the same sheet forwarded on.
#
# So the two have different authors and different readers, and the walls are
# the same ones the rest of the app already keeps:
#
#   * **Sales** see and file the customer drawing — they are often the ones
#     the customer hands it to, and the order they raised is where they go
#     looking for it. Only on their own customers' jobs, and never the
#     supplier's at all — that is the vendor relationship, which sales is kept
#     out of. (Sales were made readers only for a while; it left the drawing
#     card missing from their project page, with no way to file what the
#     customer had just sent them.)
#   * **Purchasing** sees the supplier drawing; the customer drawing carries
#     the customer, and purchasing stays blind to it.
#   * **Admin** works the customer side — they file the customer drawing and
#     see only that.
#   * **Manager / director** see both, which is what makes the handoff
#     possible: they take the supplier drawing and produce the customer one
#     from it.
#
# **Purchasing files the supplier's drawing.** It briefly sat with the
# director instead, "for right now"; it belongs with the people who deal with
# the vendor, which is where it is now. Management keep the ability so the
# handoff still works when purchasing is out.
DRAWING_KINDS = ("customer", "supplier")

_DRAWING_UPLOAD_ROLES: dict[str, set[Role]] = {
    "customer": {Role.SALES, Role.ADMIN, Role.MANAGER, Role.DIRECTOR},
    "supplier": {Role.PURCHASING, Role.MANAGER, Role.DIRECTOR},
}
# The portal roles belong in here too, and not as an afterthought: the whole
# point of the customer drawing is that the customer opens and approves it, and
# the supplier drawing is the vendor's own upload. These sets are consulted
# when a *file* is fetched (`attachments.py`), which is the one path both
# portals reach — the operation router itself never admits them.
_DRAWING_VIEW_ROLES: dict[str, set[Role]] = {
    "customer": {Role.SALES, Role.ADMIN, Role.MANAGER, Role.DIRECTOR,
                 Role.FINANCE, Role.CUSTOMER},
    "supplier": {Role.PURCHASING, Role.MANAGER, Role.DIRECTOR, Role.SUPPLIER},
}
_DRAWING_APPROVE_ROLES = {Role.DIRECTOR, Role.MANAGER, Role.ADMIN}


def _may_upload_drawing(role: Role, kind: str) -> bool:
    return role in _DRAWING_UPLOAD_ROLES.get(kind, set())


def _may_see_drawing(role: Role, kind: str) -> bool:
    return role in _DRAWING_VIEW_ROLES.get(kind or "customer", set())


# ── One document set per supplier ────────────────────────────────────────────
#
# A job bought from two vendors ships twice: each vendor sends its own
# commercial invoice and packing list, and an imported shipment carries its own
# Form E and bill of lading. One checklist per project held a single invoice
# slot, so the second vendor's invoice could only be filed by replacing the
# first one's.
#
# So the checklist is per supplier. The vendors are the ones with a live PO on
# the job (single-job or shared; cancelled and rejected orders don't ship).
# Each has its own delivery mode — one vendor local, the other imported, is an
# ordinary job — and its own set of documents, stored in `Project.import_docs`
# under `"<doc>@<supplier_id>"`.
#
# Documents filed before this existed sit under the bare `"<doc>"` key. They
# belong to the *lead* supplier (the first one ordered from), which on every
# job that had them was the only one; a job with no supplier PO yet keeps
# filing under the bare key, and those carry over the same way.

_DEAD_PO = ("cancelled", "rejected")


def _doc_base(key: str) -> str:
    """'invoice@<uuid>' → 'invoice'."""
    return (key or "").split("@", 1)[0]


def _doc_supplier(key: str) -> str | None:
    """'invoice@<uuid>' → '<uuid>'; a bare key has none."""
    return key.split("@", 1)[1] if "@" in (key or "") else None


async def _logistics_groups(db: AsyncSession, p: Project) -> list[dict]:
    """The vendors shipping into this job, first-ordered first."""
    from app.models.purchasing import Supplier
    from app.services.receiving import pos_for_project
    pos = [x for x in await pos_for_project(db, p.id)
           if x.supplier_id and (x.status or "") not in _DEAD_PO]
    pos.sort(key=lambda x: x.created_at or datetime.min.replace(tzinfo=UTC))
    order: list = []
    numbers: dict = {}
    for x in pos:
        if x.supplier_id not in order:
            order.append(x.supplier_id)
        numbers.setdefault(x.supplier_id, []).append(x.number)
    names = {s.id: s.name for s in (await db.scalars(
        select(Supplier).where(Supplier.id.in_(order))))} if order else {}
    return [{"supplier_id": str(sid), "supplier_name": names.get(sid),
             "po_numbers": numbers.get(sid, [])} for sid in order]


def _doc_slot(docs: dict, key: str, sid: str | None, lead: str | None) -> str:
    """Where this supplier's copy of `key` is stored (see the note above)."""
    if sid is None:
        return key
    composite = f"{key}@{sid}"
    if composite in docs:
        return composite
    if sid == lead and key in docs:
        return key
    return composite


def _resolve_supplier(groups: list[dict], supplier_id) -> str | None:
    """The group a request names. None means the lead — what a caller that
    predates per-supplier documents is talking about."""
    lead = groups[0]["supplier_id"] if groups else None
    if supplier_id in (None, ""):
        return lead
    sid = str(supplier_id)
    if sid not in {g["supplier_id"] for g in groups}:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "That supplier has no live purchase order on this project.")
    return sid


def _logistics_payload(p: Project, groups: list[dict] | None = None,
                       stock_only: bool = False) -> dict:
    docs = p.import_docs or {}
    overrides = p.supplier_delivery_modes or {}
    lead = groups[0]["supplier_id"] if groups else None
    # A job wholly from our stock has no supplier, so no supplier documents:
    # nobody is ever going to send an invoice or packing list for goods
    # already on our shelf (services/stock_use.job_source).
    sets = [] if stock_only else (
        groups or [{"supplier_id": None, "supplier_name": None, "po_numbers": []}])
    out_groups, rows = [], []
    for g in sets:
        sid = g["supplier_id"]
        mode = (overrides.get(sid) if sid else None) or p.delivery_mode or "local"
        required = REQUIRED_DOCS.get(mode, REQUIRED_DOCS["local"])
        g_rows = []
        for key in required:
            d = docs.get(_doc_slot(docs, key, sid, lead)) or {}
            g_rows.append({
                "key": key,
                "label": DOC_LABELS.get(key, key),
                "supplier_id": sid,
                "supplier_name": g["supplier_name"],
                "collected": bool(d.get("collected")),
                "attachment_id": d.get("attachment_id"),
                "filename": d.get("filename"),
                "external_url": d.get("external_url"),
                "note": d.get("note"),
                "status": d.get("status"),      # None | pending | approved | rejected
                "decided_at": d.get("decided_at"),
            })
        others = (docs.get(_doc_slot(docs, OTHER_DOCS, sid, lead)) or {}).get("files") or []
        out_groups.append({
            **g, "delivery_mode": mode,
            "other_docs": others,
            "mode_overridden": bool(sid and overrides.get(sid)),
            "required_docs": g_rows,
            "docs_complete": all(r["collected"] for r in g_rows) if g_rows else True,
            "docs_approved": all(r["status"] == "approved" for r in g_rows) if g_rows else True,
        })
        rows.extend(g_rows)
    all_collected = all(r["collected"] for r in rows) if rows else True
    all_approved = all(r["status"] == "approved" for r in rows) if rows else True
    days_to = (p.est_delivery_date - date.today()).days if p.est_delivery_date else None
    return {
        # Everything held on our shelf: the card is "Ready from stock" — a
        # date and "Pick from stock", which opens the pick list.
        "from_stock": stock_only,
        "delivery_mode": p.delivery_mode or "local",
        "est_delivery_date": p.est_delivery_date,
        "delivery_confirmed_at": p.delivery_confirmed_at,
        # Every supplier's documents, flat — what "all approved?" is asked of.
        "required_docs": rows,
        # The same rows, one set per supplier, for the card to lay out.
        "suppliers": out_groups,
        "per_supplier": len(out_groups) > 1,
        "docs_complete": all_collected,
        "docs_approved": all_approved,
        "days_to_delivery": days_to,
        # Documents are "due" once we're within the window and not yet complete.
        "docs_due": (
            days_to is not None and days_to <= DOCS_DUE_WINDOW_DAYS and not all_collected
        ),
    }


async def _job_source(db: AsyncSession, p: Project) -> str | None:
    from app.services.stock_use import job_source
    return await job_source(db, p)


async def _logistics(db: AsyncSession, p: Project) -> dict:
    from app.services.stock_use import job_source
    groups = await _logistics_groups(db, p)
    stock_only = not groups and await job_source(db, p) == "stock"
    return _logistics_payload(p, groups, stock_only)


async def _has_approved_drawing(db: AsyncSession, project_id: UUID) -> bool:
    """Has the *customer* signed off a drawing? Theirs is the only approval
    that unblocks the job — a signed-off vendor sheet is an internal step, and
    counting it here would let logistics start on a drawing the customer has
    never seen."""
    d = await db.scalar(
        select(Drawing).where(
            Drawing.project_id == project_id, Drawing.status == "approved",
            Drawing.kind == "customer",
        ).limit(1)
    )
    return d is not None


async def _drawing_cleared(db: AsyncSession, p: Project) -> bool:
    """Is the drawing question settled — approved, or deliberately skipped?

    The two are different facts and the same answer to everything downstream,
    which is why this exists rather than each gate testing both. A catalogue
    part ordered off the shelf has no drawing to approve; holding it at the
    drawing gate teaches people to upload a placeholder, and then the file says
    a drawing was approved when none ever was.

    The skip is the director's, recorded with a reason — see
    `Project.drawing_skipped_at`.
    """
    if p.drawing_skipped_at is not None:
        return True
    return await _has_approved_drawing(db, p.id)


@router.post("/projects/{project_id}/drawings", status_code=201)
async def upload_drawing(
    project_id: UUID,
    notes: str | None = Form(None),
    kind: str = Form("customer"),
    source_drawing_id: UUID | None = Form(None),
    file: UploadFile | None = File(None),
    link_url: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """File a drawing — purchasing the supplier's, admin or sales the customer's.

    It lands as 'submitted', awaiting the director's sign-off. `kind` decides
    who may file it at all (see `_DRAWING_UPLOAD_ROLES`): sales file the
    customer drawing on their own customers' jobs, and never touch the
    supplier's.

    Send a `file`, or a `link_url` pointing at where the drawing already
    lives — vendors send Drive folders, and a link is a better record than a
    re-upload that a Space rebuild will wipe.
    """
    kind = (kind or "customer").strip().lower()
    if kind not in DRAWING_KINDS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"kind must be one of {list(DRAWING_KINDS)}")
    role = Role(user.role)
    if not _may_upload_drawing(role, kind):
        who = ", ".join(sorted(r.value for r in _DRAWING_UPLOAD_ROLES[kind]))
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"A {kind} drawing is filed by {who} — not {role.value}.")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    # The same scope as opening the project: a rep's own customers only.
    if role == Role.SALES:
        customer = await db.get(Customer, p.customer_id) if p.customer_id else None
        if not customer or customer.sales_pic_id != user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "Only the customer's own sales rep may file their drawing")

    # A customer drawing may be drawn up *from* a supplier's; keep the link so
    # the lineage survives, and refuse a source the caller cannot even open.
    src = None
    if source_drawing_id:
        src = await db.get(Drawing, source_drawing_id)
        if not src or src.project_id != p.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Source drawing not found")
        if not _may_see_drawing(role, src.kind):
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "That drawing isn't yours to work from")

    stamp = f"[drawing:{kind}] {notes or ''}".strip()
    if link_url and (link_url or "").strip():
        a = await _link_attachment(
            db, url=link_url, owner_type="project", owner_id=p.id, user=user,
            description=stamp, label=f"{kind} drawing",
        )
    elif file is not None:
        data = await file.read()
        if not data:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty file")
        if len(data) > 20 * 1024 * 1024:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Max 20 MB")

        safe = "".join(ch if (ch.isalnum() or ch in "._- ") else "_"
                       for ch in (file.filename or "file"))[:200]
        storage_path = await storage.save(data, filename=safe, label="drawing",
                                          owner_type="project", owner_id=p.id,
                                          db=db)

        a = Attachment(
            owner_type="project", owner_id=p.id,
            filename=safe, content_type=file.content_type, size=len(data),
            storage_path=storage_path,
            description=stamp,
            uploaded_by=user.id,
        )
        db.add(a)
        await db.flush()
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Attach a file or paste a link")

    # Revisions run per kind: the supplier's third sheet and the customer's
    # first are not revisions of each other.
    prior = (await db.scalars(
        select(Drawing).where(Drawing.project_id == p.id, Drawing.kind == kind)
    )).all()
    next_rev = (max((d.revision for d in prior), default=0) or 0) + 1
    drw = Drawing(
        project_id=p.id,
        revision=next_rev,
        kind=kind,
        source_drawing_id=src.id if src else None,
        file_url=f"/api/v1/attachments/{a.id}/download",
        status="submitted",
        notes=notes,
        uploaded_by=user.id,
    )
    db.add(drw)
    # Reflect that a drawing is now in review (never moves the status backward).
    advance_project_status(p, "drawing")
    await db.flush()
    return {
        "id": str(drw.id), "revision": drw.revision, "status": drw.status,
        "kind": drw.kind, "file_url": drw.file_url,
        "source_drawing_id": str(drw.source_drawing_id) if drw.source_drawing_id else None,
    }


class DrawingDecision(BaseModel):
    decision: str                  # 'approve' | 'request_revision'
    notes: str | None = None


@router.post("/drawings/{drawing_id}/decide")
async def decide_drawing(
    drawing_id: UUID,
    payload: DrawingDecision,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The director signs off (or sends back) a submitted drawing. Approving
    advances the project to 'drawing_approved' so logistics can begin."""
    if Role(user.role) not in _DRAWING_APPROVE_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the director can approve drawings")
    d = await db.get(Drawing, drawing_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Drawing not found")
    # Admin approves drawings, but only the ones they may open — signing off a
    # vendor sheet you cannot see is not a decision.
    if not _may_see_drawing(Role(user.role), d.kind):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"A {d.kind} drawing isn't yours to decide")
    project = await db.get(Project, d.project_id)
    if not project:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")

    if payload.decision == "approve":
        d.status = "approved"
        # Only the *customer's* drawing being signed off means the job can move
        # on — that is the approval the customer is waiting on. Approving a
        # supplier sheet is an internal step; it must not skip the project past
        # the drawing the customer has not seen yet.
        if d.kind == "customer":
            advance_project_status(project, "drawing_approved")
    elif payload.decision == "request_revision":
        d.status = "revision_requested"
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "decision must be approve|request_revision")
    d.decided_by = user.id
    d.decided_at = datetime.now(UTC)
    if payload.notes:
        d.notes = ((d.notes or "") + f"\n[{user.full_name}] {payload.notes}").strip()
    await db.flush()
    return {"ok": True, "drawing_id": str(d.id), "status": d.status}


class SkipDrawingIn(BaseModel):
    reason: str | None = None


async def _skip_pending(db: AsyncSession, project_id) -> dict | None:
    """The skip request waiting on the director for this job, if any."""
    from app.models.approval import ApprovalRequest, ApprovalStatus
    req = await db.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.target_type == "project_skip_drawing",
            ApprovalRequest.target_id == project_id,
            ApprovalRequest.status == ApprovalStatus.PENDING.value,
        ).order_by(ApprovalRequest.created_at.desc()).limit(1)
    )
    if req is None:
        return None
    who = await db.get(User, req.requested_by) if req.requested_by else None
    return {"id": str(req.id), "reason": (req.payload or {}).get("reason") or None,
            "requested_by": who.full_name if who else None,
            "requested_at": req.created_at}


def _skip_payload(p: Project) -> dict:
    stage = p.drawing_skipped_at is not None
    own = p.supplier_drawing_skipped_at is not None
    return {
        "drawing_skipped": stage,
        "drawing_skipped_at": p.drawing_skipped_at,
        "drawing_skipped_by": str(p.drawing_skipped_by) if p.drawing_skipped_by else None,
        "drawing_skip_reason": p.drawing_skip_reason,
        # The supplier's drawing: skipped on its own, or with the whole
        # drawing stage — which leaves nothing to draw on either side.
        "supplier_drawing_skipped": own or stage,
        "supplier_drawing_skip_via_stage": stage and not own,
        "supplier_drawing_skipped_at": p.supplier_drawing_skipped_at or (
            p.drawing_skipped_at if stage else None),
        "supplier_drawing_skip_reason": (p.supplier_drawing_skip_reason if own
                                         else p.drawing_skip_reason if stage else None),
    }


@router.post("/projects/{project_id}/sync-order")
async def sync_order_from_quotation(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Bring the order on this project up to date with the deal.

    A quotation edit reaches its price request on its own now, so on anything
    agreed from here the two already agree and this button finds nothing to
    do — which is the answer it should give, plainly, rather than pretending
    to have worked.

    It exists for the jobs that were already running when that started, where
    the customer moved a quantity or a price on the quotation weeks ago and
    the request behind it — the thing this page shows as the order, and the
    thing purchasing buys against — never heard. Pressing it is somebody
    saying the deal is the authority, which on a live job is a decision worth
    a name against it rather than something that happens quietly overnight.
    """
    from app.services.price_request_sync import (
        quotation_for_request, sync_from_quotation,
    )
    from app.models.price_request import PriceRequest

    if Role(user.role) not in (Role.DIRECTOR, Role.MANAGER, Role.SALES):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "The deal is sales' and the director's — they are who can say the "
            "quotation is what the order should read.",
        )
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if not p.price_request_id:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This project has no price request behind it, so there is no "
            "order on it to bring into line.",
        )
    pr = await db.get(PriceRequest, p.price_request_id)
    if not pr:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "The price request this project fulfils is gone.")
    quote = await quotation_for_request(db, pr)
    if quote is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{pr.number} has no live quotation to read the order off.",
        )
    from app.core.audit import record as audit_record

    result = await sync_from_quotation(db, quote, user)
    if not result:
        return {"ok": True, "changed": False,
                "quotation_number": quote.number,
                "detail": f"The order already matches {quote.number}."}
    await audit_record(
        db, actor=user, action="sync_order", entity="project", entity_id=p.id,
        after={"price_request": pr.number, "quotation": quote.number,
               "lines_changed": result["lines_changed"]},
    )
    # Whoever is buying against it needs to know their list moved, and the
    # supplier requests already out are the ones that will not notice.
    from app.api.v1.endpoints.supplier_price_requests import _touching
    touched = await _touching(db, pr.id)
    return {"ok": True, "changed": True, **result,
            "supplier_requests_to_review": [
                {"id": str(s.id), "number": s.number, "status": s.status}
                for s in touched if s.status in ("draft", "sent", "quoted")
            ]}


@router.post("/projects/{project_id}/skip-drawing")
async def skip_drawing(
    project_id: UUID,
    payload: SkipDrawingIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Declare that this job has no drawing to wait for.

    A catalogue part bought off the shelf has nothing to draw and nothing for
    the customer to approve, and the pipeline held those at the drawing gate
    regardless. The way round it was to upload something — a photo, the
    supplier's page, anything — and approve that, which does not merely waste
    a minute: it puts an approved drawing on the record for a job that never
    had one, and the next person reading the file cannot tell the difference.

    So the skip is a decision in its own right, with a reason attached, and it
    is **the director's** — the same signature that approves a real drawing.
    Anyone else on the logistics or ops side may ask for it — and the sales
    rep on their own customer's job, who is usually the first to know the
    customer is buying a standard part — the request lands in the director's
    queue like every other one, and this returns 202.

    It is not a status. `drawing_skipped_at` records the decision; the project
    advances to `drawing_approved` because that is the milestone now settled,
    and every gate asks `_drawing_cleared` rather than testing for a file.
    """
    from fastapi.responses import JSONResponse

    from app.models.approval import ApprovalRequest, ApprovalStatus

    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    role = Role(user.role)
    # Who may ASK. Who may decide is director, checked below — the two are
    # different questions and this is the looser one.
    if role not in (_LOGISTICS_ROLES | _OPS_ROLES | {Role.DIRECTOR, Role.SALES}):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Purchasing, operations, sales or management only")
    # A rep asks about their own customers' jobs, the same scope as opening
    # the project or filing its drawing.
    if role == Role.SALES:
        customer = await db.get(Customer, p.customer_id) if p.customer_id else None
        if not customer or customer.sales_pic_id != user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "Only the customer's own sales rep may ask to skip its drawing")
    if p.drawing_skipped_at is not None:
        return {"ok": True, "already": True, **_skip_payload(p)}
    if await _has_approved_drawing(db, project_id):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This job already has an approved drawing — there is nothing to skip.",
        )

    reason = (payload.reason or "").strip()
    if role != Role.DIRECTOR:
        existing = await db.scalar(
            select(ApprovalRequest).where(
                ApprovalRequest.target_type == "project_skip_drawing",
                ApprovalRequest.target_id == project_id,
                ApprovalRequest.status == ApprovalStatus.PENDING.value,
            )
        )
        if not existing:
            await request_approval(
                db,
                target_type="project_skip_drawing",
                target_id=project_id,
                requested_by=user.id,
                required_role=Role.DIRECTOR,
                reason=(f"Skip the drawing stage on {p.code}"
                        + (f" — {reason}" if reason else "")),
                payload={"project_code": p.code, "reason": reason},
            )
        await db.flush()
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={"status": "pending_approval",
                     "message": "Sent to the director to approve skipping the drawing."},
        )

    apply_drawing_skip(p, actor_id=user.id, reason=reason)
    # Someone may have asked first. Deciding it here answers them too — left
    # pending, it sat in the director's own queue asking for a decision that
    # had already been made, and the person who asked never heard back.
    for req in (await db.scalars(
        select(ApprovalRequest).where(
            ApprovalRequest.target_type == "project_skip_drawing",
            ApprovalRequest.target_id == project_id,
            ApprovalRequest.status == ApprovalStatus.PENDING.value,
        )
    )).all():
        req.status = ApprovalStatus.APPROVED.value
        req.decided_by = user.id
        req.decided_at = datetime.now(UTC)
        req.decision_notes = "Skipped on the project page"
    await db.flush()
    return {"ok": True, **_skip_payload(p), "project_status": p.status}


def apply_drawing_skip(p: Project, *, actor_id, reason: str | None) -> None:
    """Stamp the decision onto the project. Shared with the approvals queue,
    so a skip signed off there is indistinguishable from one done directly."""
    p.drawing_skipped_at = datetime.now(UTC)
    p.drawing_skipped_by = actor_id
    p.drawing_skip_reason = (reason or "").strip() or None
    advance_project_status(p, "drawing_approved")


@router.post("/projects/{project_id}/unskip-drawing")
async def unskip_drawing(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Undo the skip, while undoing it still means anything.

    Once delivery is confirmed the goods are on their way and the drawing
    question is moot — reopening it then would put a gate behind work that has
    already passed it. The record of the skip is not erased quietly either:
    the reason is kept so the file still shows the decision was made and then
    withdrawn.
    """
    if Role(user.role) != Role.DIRECTOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only the director can undo a skipped drawing")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if p.drawing_skipped_at is None:
        return {"ok": True, "already": True, **_skip_payload(p)}
    if p.delivery_confirmed_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Delivery is already confirmed on this job — the drawing stage "
            "is behind it now.",
        )
    p.drawing_skipped_at = None
    p.drawing_skipped_by = None
    p.drawing_skip_reason = (
        f"[withdrawn by {user.full_name}] {p.drawing_skip_reason}"
        if p.drawing_skip_reason else None
    )
    await db.flush()
    return {"ok": True, **_skip_payload(p)}


@router.post("/projects/{project_id}/skip-supplier-drawing")
async def skip_supplier_drawing(
    project_id: UUID,
    payload: SkipDrawingIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The director decides this job has no supplier drawing — the vendor
    sells a standard part, or makes it to our customer's drawing. Nothing
    waits on the supplier drawing, so this records the decision and its
    reason rather than moving the job."""
    if Role(user.role) != Role.DIRECTOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only the director can skip the supplier drawing")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if p.supplier_drawing_skipped_at is not None:
        return {"ok": True, "already": True, **_skip_payload(p)}
    approved = await db.scalar(select(Drawing).where(
        Drawing.project_id == project_id, Drawing.status == "approved",
        Drawing.kind == "supplier").limit(1))
    if approved is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This job already has an approved supplier drawing — there is nothing to skip.")
    p.supplier_drawing_skipped_at = datetime.now(UTC)
    p.supplier_drawing_skipped_by = user.id
    p.supplier_drawing_skip_reason = (payload.reason or "").strip() or None
    from app.core.audit import record as audit_record
    await audit_record(db, actor=user, action="skip_supplier_drawing", entity="project",
                       entity_id=p.id, after={"reason": p.supplier_drawing_skip_reason})
    await db.flush()
    return {"ok": True, **_skip_payload(p)}


@router.post("/projects/{project_id}/unskip-supplier-drawing")
async def unskip_supplier_drawing(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Put the supplier drawing back — the reason is kept, marked withdrawn."""
    if Role(user.role) != Role.DIRECTOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only the director can undo a skipped supplier drawing")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if p.supplier_drawing_skipped_at is None:
        return {"ok": True, "already": True, **_skip_payload(p)}
    p.supplier_drawing_skipped_at = None
    p.supplier_drawing_skipped_by = None
    p.supplier_drawing_skip_reason = (
        f"[withdrawn by {user.full_name}] {p.supplier_drawing_skip_reason}"
        if p.supplier_drawing_skip_reason else None)
    await db.flush()
    return {"ok": True, **_skip_payload(p)}


@router.post("/drawings/{drawing_id}/reupload")
async def reupload_drawing(
    drawing_id: UUID,
    notes: str | None = Form(None),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Re-upload a revised file after the director requested a revision.

    Allowed for the account that posted the drawing (or management). Replaces
    the file in place and sends it back to the director as 'submitted'.
    """
    d = await db.get(Drawing, drawing_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Drawing not found")
    if d.status != "revision_requested":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Only a drawing with a requested revision can be re-uploaded")
    # A rejected drawing may be re-uploaded ONLY by the account that posted it —
    # uploads are tied to their owner. (Legacy rows with no recorded uploader
    # can't be revised; delete them and post a fresh drawing instead.)
    if not _may_see_drawing(Role(user.role), d.kind):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"A {d.kind} drawing isn't yours to revise")
    if d.uploaded_by != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only the account that uploaded this drawing can re-upload it")
    p = await db.get(Project, d.project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")

    data = await file.read()
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty file")
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Max 20 MB")

    safe = "".join(ch if (ch.isalnum() or ch in "._- ") else "_"
                   for ch in (file.filename or "file"))[:200]
    storage_path = await storage.save(data, filename=safe, label="drawing",
                                      owner_type="project", owner_id=p.id, db=db)

    a = Attachment(
        owner_type="project", owner_id=p.id,
        filename=safe, content_type=file.content_type, size=len(data),
        storage_path=storage_path,
        description=f"[drawing:{d.kind}] {notes or 'revised'}".strip(),
        uploaded_by=user.id,
    )
    db.add(a)
    await db.flush()

    # Replace the file in place and send it back for review. Clear the prior
    # decision so the director sees a fresh "submitted" drawing.
    d.file_url = f"/api/v1/attachments/{a.id}/download"
    d.status = "submitted"
    d.uploaded_by = user.id
    d.decided_by = None
    d.decided_at = None
    d.customer_decision_at = None
    if notes:
        d.notes = ((d.notes or "") + f"\n[revised by {user.full_name}] {notes}").strip()
    await db.flush()
    return {"ok": True, "drawing_id": str(d.id), "status": d.status,
            "revision": d.revision, "file_url": d.file_url}


@router.delete("/drawings/{drawing_id}")
async def delete_drawing(
    drawing_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete a drawing revision. Allowed for the account that posted it or for
    management. Best-effort removes the underlying file too."""
    import os

    d = await db.get(Drawing, drawing_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Drawing not found")
    # Management may delete, but not a kind they cannot open — admin deleting
    # the vendor's sheet they were never shown is worse than leaving it.
    if not _may_see_drawing(Role(user.role), d.kind):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"A {d.kind} drawing isn't yours to delete")
    is_owner = d.uploaded_by == user.id
    is_mgmt = Role(user.role) in {Role.DIRECTOR, Role.MANAGER, Role.ADMIN}
    if not (is_owner or is_mgmt):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only the account that posted this drawing (or management) can delete it")

    # Best-effort: drop the underlying attachment + file so we don't orphan it.
    m = re.search(r"/attachments/([0-9a-fA-F-]+)/download", d.file_url or "")
    if m:
        att = await db.get(Attachment, UUID(m.group(1)))
        if att:
            try:
                await storage.delete(att.storage_path)
            except OSError:
                pass
            await db.delete(att)

    await db.delete(d)
    await db.flush()
    return {"ok": True, "deleted": str(drawing_id)}


class LogisticsPatch(BaseModel):
    delivery_mode: str | None = None
    est_delivery_date: date | None = None
    # Set the mode for one supplier's shipment only. Without it the mode is
    # the project's, which every supplier without its own follows.
    supplier_id: UUID | None = None


class ItemOrderIn(BaseModel):
    # The line numbers in the order to list them; empty or null puts the
    # price request's own order back.
    order: list[int] | None = None


@router.put("/projects/{project_id}/item-order")
async def set_item_order(project_id: UUID, payload: ItemOrderIn,
                         db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_user)):
    """Reorder the lines on the project's Order card — line 9 to the top,
    say. Only the listing moves: every line keeps its number, which the price
    request, supplier requests and POs refer to.

    The director's, directly. The customer's sales rep arranges the order too,
    but through project_order (moves, prices and added lines together), and
    theirs waits for the director."""
    from app.core.audit import record as audit_record
    from app.models.price_request import PriceRequest

    if Role(user.role) != Role.DIRECTOR:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "The order is arranged by the customer's sales rep and the director.")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    pr = await db.get(PriceRequest, p.price_request_id) if p.price_request_id else None
    if not pr:
        raise HTTPException(status.HTTP_409_CONFLICT, "This project has no price request lines")
    before = p.item_order
    if not payload.order:
        p.item_order = None
    else:
        lines = [it.get("line_no") for it in (pr.items or [])]
        if sorted(payload.order) != sorted(lines):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "The order has to name every line of the price request once — "
                "refresh and try again.")
        p.item_order = list(payload.order)
    await audit_record(db, actor=user, action="reorder_items", entity="project",
                       entity_id=p.id, before={"item_order": before},
                       after={"item_order": p.item_order})
    await db.flush()
    return {"ok": True, "item_order": p.item_order}


@router.patch("/projects/{project_id}/logistics")
async def update_logistics(project_id: UUID, payload: LogisticsPatch,
                           db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_user)):
    """Purchasing sets the delivery mode + estimated delivery date once the
    drawing is approved."""
    if Role(user.role) not in _LOGISTICS_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Purchasing/management only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if not await _drawing_cleared(db, p):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Set logistics only after the drawing is approved — or the "
            "director skips the drawing for this job.",
        )
    if payload.delivery_mode is not None:
        if payload.delivery_mode not in REQUIRED_DOCS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"delivery_mode must be one of {list(REQUIRED_DOCS)}")
        if payload.supplier_id is not None:
            groups = await _logistics_groups(db, p)
            sid = _resolve_supplier(groups, payload.supplier_id)
            p.supplier_delivery_modes = {**(p.supplier_delivery_modes or {}),
                                         sid: payload.delivery_mode}
        else:
            p.delivery_mode = payload.delivery_mode
    if payload.est_delivery_date is not None:
        p.est_delivery_date = payload.est_delivery_date
    await db.flush()
    return await _logistics(db, p)


class ImportDocPatch(BaseModel):
    key: str
    collected: bool = True
    attachment_id: str | None = None
    note: str | None = None
    # Whose shipment the document is for; omitted means the lead supplier.
    supplier_id: UUID | None = None


@router.patch("/projects/{project_id}/import-docs")
async def update_import_doc(project_id: UUID, payload: ImportDocPatch,
                            db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_user)):
    """Update an import document's collected flag / note, preserving any
    uploaded file + approval state already on it."""
    if Role(user.role) not in _LOGISTICS_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Purchasing/management only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if payload.key not in DOC_LABELS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Unknown document '{payload.key}'")
    groups = await _logistics_groups(db, p)
    sid = _resolve_supplier(groups, payload.supplier_id)
    docs = dict(p.import_docs or {})
    slot = _doc_slot(docs, payload.key, sid, groups[0]["supplier_id"] if groups else None)
    entry = dict(docs.get(slot) or {})
    entry["collected"] = payload.collected
    if payload.attachment_id is not None:
        entry["attachment_id"] = payload.attachment_id
    if payload.note is not None:
        entry["note"] = payload.note
    docs[slot] = entry
    p.import_docs = docs
    await db.flush()
    return _logistics_payload(p, groups)


@router.post("/projects/{project_id}/import-docs/{key}/upload")
async def upload_import_doc(
    project_id: UUID,
    key: str,
    note: str | None = Form(None),
    file: UploadFile | None = File(None),
    link_url: str | None = Form(None),
    supplier_id: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Purchasing files a required import document. It lands as 'pending',
    awaiting the director's approval.

    Send a `file`, or a `link_url` — the freight agent normally mails a Drive
    folder, and linking it beats re-uploading a pack that a Space rebuild
    would wipe anyway.
    """
    # "Others" is open to finance too — the freight invoice, the duty slip
    # they pay against; the required documents stay purchasing's to file.
    if Role(user.role) not in (_OTHER_DOCS_ROLES if key == OTHER_DOCS else _LOGISTICS_ROLES):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Purchasing/director only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if key not in DOC_LABELS and key != OTHER_DOCS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown document '{key}'")

    # Uploading again REPLACES the entry and resets it to pending, which is
    # right while the director has not looked at it yet and wrong the moment
    # they have: an approved import document is what the delivery was confirmed
    # against, and swapping the file underneath it changes what that signature
    # was given for. The button sat there offering exactly that, after
    # approval, with nothing to stop it.
    #
    # The director keeps the ability, because a document approved in error has
    # to be replaceable by somebody and it should be the account that approved
    # it.
    groups = await _logistics_groups(db, p)
    sid = _resolve_supplier(groups, supplier_id)
    lead = groups[0]["supplier_id"] if groups else None
    slot = _doc_slot(p.import_docs or {}, key, sid, lead)
    who = next((g["supplier_name"] for g in groups if g["supplier_id"] == sid), None)
    label = (DOC_LABELS.get(key) or "Other document") + (
        f" — {who}" if who and len(groups) > 1 else "")
    existing = (p.import_docs or {}).get(slot) or {}
    if key != OTHER_DOCS and existing.get("status") == "approved" \
            and Role(user.role) != Role.DIRECTOR:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"The {label} is already approved — the "
            "delivery was confirmed against this file. Ask the director to "
            "replace it.")

    stamp = f"[import-doc:{slot}] {note or ''}".strip()
    if link_url and (link_url or "").strip():
        a = await _link_attachment(
            db, url=link_url, owner_type="project", owner_id=p.id, user=user,
            description=stamp, label=label,
        )
        safe = a.filename
    elif file is not None:
        data = await file.read()
        if not data:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty file")
        if len(data) > 20 * 1024 * 1024:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Max 20 MB")

        safe = "".join(ch if (ch.isalnum() or ch in "._- ") else "_"
                       for ch in (file.filename or "file"))[:200]
        storage_path = await storage.save(data, filename=safe, label=key,
                                          owner_type="project", owner_id=p.id,
                                          db=db)

        a = Attachment(
            owner_type="project", owner_id=p.id,
            filename=safe, content_type=file.content_type, size=len(data),
            storage_path=storage_path,
            description=stamp,
            uploaded_by=user.id,
        )
        db.add(a)
        await db.flush()
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Attach a file or paste a link")

    docs = dict(p.import_docs or {})
    if key == OTHER_DOCS:
        # Added to, never replaced: each file is its own.
        files = list((docs.get(slot) or {}).get("files") or [])
        files.append({"attachment_id": str(a.id), "filename": safe,
                      "external_url": a.external_url, "note": note,
                      "uploaded_by": str(user.id),
                      "uploaded_at": datetime.now(UTC).isoformat()})
        docs[slot] = {"files": files}
        p.import_docs = docs
        await db.flush()
        return _logistics_payload(p, groups)
    docs[slot] = {
        "collected": True,
        "attachment_id": str(a.id),
        "filename": safe,
        # Kept on the entry so the row can offer a plain link-out rather than
        # a preview it would only fail to render.
        "external_url": a.external_url,
        "note": note,
        "status": "pending",          # awaiting director approval
        "uploaded_by": str(user.id),
        "decided_by": None,
        "decided_at": None,
    }
    p.import_docs = docs
    await db.flush()
    return _logistics_payload(p, groups)


@router.delete("/projects/{project_id}/import-docs/other/{attachment_id}")
async def remove_other_doc(project_id: UUID, attachment_id: UUID,
                           supplier_id: str | None = None,
                           db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_user)):
    """Take a file off a supplier's "Others" — filed by mistake, or the wrong
    one. Purchasing, finance and the director, who file them."""
    if Role(user.role) not in _OTHER_DOCS_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Purchasing/director only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    groups = await _logistics_groups(db, p)
    sid = _resolve_supplier(groups, supplier_id)
    docs = dict(p.import_docs or {})
    slot = _doc_slot(docs, OTHER_DOCS, sid, groups[0]["supplier_id"] if groups else None)
    files = list((docs.get(slot) or {}).get("files") or [])
    keep = [f for f in files if str(f.get("attachment_id")) != str(attachment_id)]
    if len(keep) == len(files):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That file isn't under Others here")
    docs[slot] = {"files": keep}
    p.import_docs = docs
    a = await db.get(Attachment, attachment_id)
    if a is not None:
        await db.delete(a)
    from app.core.audit import record as audit_record
    await audit_record(db, actor=user, action="remove_other_doc", entity="project",
                       entity_id=p.id, after={"attachment_id": str(attachment_id),
                                              "filename": a.filename if a else None})
    await db.flush()
    return _logistics_payload(p, groups)


class ImportDocDecision(BaseModel):
    decision: str          # 'approve' | 'reject'
    note: str | None = None
    supplier_id: UUID | None = None   # whose document; omitted = the lead's


@router.post("/projects/{project_id}/import-docs/{key}/decide")
async def decide_import_doc(
    project_id: UUID,
    key: str,
    payload: ImportDocDecision,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Director approves (or rejects) an uploaded import document.

    Signed off by the director alone: the rest of the drawing-approver set is
    admin and manager, and neither can open this card any more, so leaving
    them here would let them decide on paperwork they cannot read.
    """
    if Role(user.role) != Role.DIRECTOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the director can approve documents")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    groups = await _logistics_groups(db, p)
    sid = _resolve_supplier(groups, payload.supplier_id)
    docs = dict(p.import_docs or {})
    slot = _doc_slot(docs, key, sid, groups[0]["supplier_id"] if groups else None)
    entry = dict(docs.get(slot) or {})
    if not entry.get("attachment_id"):
        raise HTTPException(status.HTTP_409_CONFLICT, "No file uploaded for this document yet")
    if payload.decision == "approve":
        entry["status"] = "approved"
    elif payload.decision == "reject":
        entry["status"] = "rejected"
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "decision must be approve|reject")
    entry["decided_by"] = str(user.id)
    entry["decided_at"] = datetime.now(UTC).isoformat()
    if payload.note:
        entry["note"] = ((entry.get("note") or "") + f"\n[{user.full_name}] {payload.note}").strip()
    docs[slot] = entry
    p.import_docs = docs
    await db.flush()
    return _logistics_payload(p, groups)


@router.post("/projects/{project_id}/confirm-delivery")
async def confirm_delivery(project_id: UUID,
                           db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_user)):
    """Confirm the delivery date — this spawns the receiving work order on the
    operations board (idempotent)."""
    if Role(user.role) not in _LOGISTICS_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Purchasing/management only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if not p.est_delivery_date:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Set the estimated delivery date first.")
    # Every required import document must be director-approved first.
    lg = await _logistics(db, p)
    if not lg["docs_approved"]:
        missing = [r["label"] + (f" ({r['supplier_name']})" if lg["per_supplier"] else "")
                   for r in lg["required_docs"] if r["status"] != "approved"]
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "All required documents must be approved by the director first"
            + (f" — still open: {', '.join(missing)}." if missing else "."),
        )
    p.delivery_confirmed_at = datetime.now(UTC)
    # Under the reordered pipeline, drawing_approved → production is a
    # direct step. Confirming delivery is the trigger — the goods are on
    # the way, the ops board should be live. advance_project_status caps
    # at one step, so it's safe if the project is already ahead.
    advance_project_status(p, "production")
    # Spawn the receiving WO if the operations board doesn't have one yet —
    # unless everything comes from our stock, when there is nothing to
    # receive. Whatever is held from stock gets a pick list instead: the
    # warehouse finds it on the shelf and sets it aside.
    from app.services.stock_use import held_qty_by_item
    created_wo = created_pick = None
    if not lg.get("from_stock"):
        existing = await db.scalar(
            select(WorkOrder).where(
                WorkOrder.project_id == project_id, WorkOrder.stage == "receiving"
            ).limit(1)
        )
        if not existing:
            wo = WorkOrder(project_id=project_id, code=f"WO-{p.code}-RCV", stage="receiving")
            db.add(wo)
            await db.flush()
            created_wo = {"id": str(wo.id), "code": wo.code}
    if any(q > 1e-9 for q in (await held_qty_by_item(db, p.id)).values()):
        existing = await db.scalar(select(WorkOrder).where(
            WorkOrder.project_id == project_id, WorkOrder.stage == "warehousing").limit(1))
        if not existing:
            wo = WorkOrder(project_id=project_id, code=f"WO-{p.code}-PICK", stage="warehousing",
                           notes="Pick list: the goods held for this job on our shelf.")
            db.add(wo)
            await db.flush()
            created_pick = {"id": str(wo.id), "code": wo.code}
    return {"ok": True, "delivery_confirmed_at": p.delivery_confirmed_at,
            "receiving_work_order": created_wo,
            "pick_work_order": created_pick,
            "logistics": await _logistics(db, p)}


# ─── The pick list: goods held for the job on our shelf ─────────────────────
#
# A job's lines taken from stock aren't received — they are found on the
# shelf and set aside. The pick list work order (stage "warehousing", code
# …-PICK) lists them with where each sits; the warehouse ticks them off.
# Nothing leaves the stock count here: the delivery order does that.

class PickIn(BaseModel):
    allocation_ids: list[UUID] = []
    picked: bool = True
    all: bool = False


async def _pick_wo(db: AsyncSession, project_id) -> WorkOrder | None:
    return await db.scalar(select(WorkOrder).where(
        WorkOrder.project_id == project_id, WorkOrder.stage == "warehousing").limit(1))


@router.get("/projects/{project_id}/picking")
async def picking_lines(project_id: UUID, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_user)):
    if Role(user.role) not in _RECEIVING_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not yours to pick.")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    from app.services.stock_use import pick_lines
    wo = await _pick_wo(db, p.id)
    return {"lines": await pick_lines(db, p),
            "work_order": {"id": str(wo.id), "code": wo.code, "completed_at": wo.completed_at} if wo else None}


@router.post("/projects/{project_id}/picking")
async def set_picked(project_id: UUID, payload: PickIn, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """Tick lines of the pick list. All of them picked completes the work
    order."""
    if Role(user.role) not in _RECEIVING_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not yours to pick.")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    from app.services.stock_use import pick_lines
    lines = await pick_lines(db, p)
    ids = {l["allocation_id"] for l in lines}
    want = ids if payload.all else {str(x) for x in payload.allocation_ids}
    unknown = want - ids
    if unknown:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That line isn't on this job's pick list.")
    meta = dict(p.meta or {})
    picked = set(meta.get("picked") or [])
    picked = (picked | want) if payload.picked else (picked - want)
    meta["picked"] = sorted(picked & ids)
    p.meta = meta
    lines = await pick_lines(db, p)
    wo = await _pick_wo(db, p.id)
    if wo is not None:
        done = bool(lines) and all(l["picked"] for l in lines)
        if done and wo.completed_at is None:
            wo.completed_at = datetime.now(UTC)
            wo.started_at = wo.started_at or wo.completed_at
        elif not done and wo.completed_at is not None:
            wo.completed_at = None
    await db.flush()
    return {"lines": lines,
            "work_order": {"id": str(wo.id), "code": wo.code, "completed_at": wo.completed_at} if wo else None}


@router.post("/projects/{project_id}/pick-stock")
async def pick_stock_part(project_id: UUID, db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)):
    """A mixed job: open the pick list for the stock part now, so it can be
    checked and sent ahead of the goods still coming from a supplier."""
    if Role(user.role) not in _LOGISTICS_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Purchasing/director only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if not await _drawing_cleared(db, p):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Pick only after the drawing is approved — or the director skips it.")
    from app.services.stock_use import held_qty_by_item
    if not any(q > 1e-9 for q in (await held_qty_by_item(db, p.id)).values()):
        raise HTTPException(status.HTTP_409_CONFLICT, "Nothing is held for this job on our shelf.")
    wo = await _pick_wo(db, p.id)
    created = wo is None
    if created:
        wo = WorkOrder(project_id=p.id, code=f"WO-{p.code}-PICK", stage="warehousing",
                       notes="Pick list: the goods held for this job on our shelf.")
        db.add(wo)
        await db.flush()
    return {"ok": True, "created": created, "work_order": {"id": str(wo.id), "code": wo.code}}


# Operations (the ops board) — manager/admin/director.
_OPS_ROLES = {Role.MANAGER, Role.DIRECTOR, Role.ADMIN}
# Admin desk — issues the delivery order + invoice, confirms customer receipt.
_ADMIN_ROLES = {Role.ADMIN, Role.DIRECTOR}


async def _next_doc_number(db: AsyncSession, model, prefix: str) -> str:
    """One past the highest number issued this year, never a row count.

    A count walks backwards the moment a document is deleted and hands the
    next one a number that is still in use — the insert then fails on the
    unique index. See `app/services/numbering.py`.
    """
    from datetime import datetime as _dt
    from app.services.numbering import _next_suffix
    pre = f"{prefix}-{_dt.utcnow().year}-"
    return f"{pre}{await _next_suffix(db, model.number, pre):04d}"


def _clean_link(url: str) -> str:
    """Normalise a pasted link, or refuse it."""
    u = (url or "").strip()
    if not u:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Link cannot be empty")
    if not (u.startswith("http://") or u.startswith("https://")):
        u = "https://" + u
    return u[:1000]


async def _link_attachment(
    db: AsyncSession, *, url: str, owner_type: str, owner_id: UUID,
    user: User, description: str, label: str | None = None,
) -> Attachment:
    """File a URL where a file would otherwise go.

    Drawings and customs paperwork routinely live in the vendor's Drive
    folder, and re-uploading a 40 MB pack to get it onto the record is work
    for its own sake. A link also survives a Space rebuild, which wipes
    uploaded files — so for these two it is often the better record.
    """
    u = _clean_link(url)
    a = Attachment(
        owner_type=owner_type, owner_id=owner_id,
        filename=((label or "").strip() or u)[:255],
        content_type="link", size=0,
        storage_path="",              # there is no file on disk for a link
        external_url=u,
        description=description,
        uploaded_by=user.id,
    )
    db.add(a)
    await db.flush()
    return a


async def _save_attachment(
    db: AsyncSession, *, file: UploadFile, owner_type: str, owner_id: UUID,
    user: User, label: str,
) -> Attachment | None:
    data = await file.read()
    if not data:
        return None
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"{label}: max 20 MB")
    safe = "".join(ch if (ch.isalnum() or ch in "._- ") else "_"
                   for ch in (file.filename or "file"))[:200]
    storage_path = await storage.save(data, filename=safe, label=label,
                                      owner_type=owner_type, owner_id=owner_id,
                                      db=db)
    a = Attachment(
        owner_type=owner_type, owner_id=owner_id,
        filename=safe, content_type=file.content_type, size=len(data),
        storage_path=storage_path,
        description=f"[{label}]",
        uploaded_by=user.id,
    )
    db.add(a)
    await db.flush()
    return a


# Finance owns invoice issuance now — admin used to be able to file the
# invoice + DO, but the admin scope is projects/ops/inventory only. Manager
# gets no direct issuance either; director stays as backstop.
_INVOICE_ISSUER_ROLES = {Role.FINANCE, Role.DIRECTOR, Role.ADMIN}


async def _billing_lines(db: AsyncSession, p: Project) -> list[dict]:
    """What this job is, line by line, for a document the customer receives.

    The customer's own PO first — that is what they ordered, in their words,
    and it is what they will check the delivery against. The quotation is the
    fallback for a job that reached a project another way, and the approved
    price request the last resort, since its lines are where both of the
    others came from.
    """
    from app.models.customer_po import CustomerPO
    po = (await db.scalars(
        select(CustomerPO).where(CustomerPO.project_id == p.id)
        .order_by(CustomerPO.created_at.desc()).limit(1)
    )).first()
    if po and (po.items or []):
        return [dict(i) for i in po.items]
    if p.quotation_id:
        q = await db.get(Quotation, p.quotation_id)
        if q and (q.items or []):
            return [dict(i) for i in q.items]
    if p.price_request_id:
        from app.models.price_request import PriceRequest
        pr = await db.get(PriceRequest, p.price_request_id)
        if pr and (pr.items or []):
            return [{"description": i.get("description"), "qty": i.get("qty"),
                     "uom": i.get("uom"), "sku": i.get("sku"),
                     "unit_price": i.get("sell_price")} for i in (pr.items or [])]
    return []


async def _do_lines(db: AsyncSession, p: Project) -> list[dict]:
    """The billing lines as a delivery order states them: goods and counts.

    Money comes off deliberately. A delivery order is handed to a driver and
    signed by whoever is on the gate at the site — it says what arrived, and
    it is not the place to publish what the customer is paying for it.
    """
    # The SKU travels with the line, so the shelf is found by identifier
    # rather than by matching the same string a fourth time — and it prints,
    # as the part code in front of the description, the way the company's
    # own sheets have always written it.
    from app.services.item_codes import fill_item_codes
    rows = await fill_item_codes(db, await _billing_lines(db, p), p)
    return [{"description": i.get("description"), "qty": float(i.get("qty") or 0),
             "uom": i.get("uom") or "EA", "sku": i.get("sku")} for i in rows]


async def _default_ship_to(db: AsyncSession, p: Project) -> str | None:
    if not p.customer_id:
        return None
    cust = await db.get(Customer, p.customer_id)
    if not cust:
        return None
    return ((cust.delivery_address or "").strip()
            or (cust.company_address or "").strip() or None)


async def _ship_to_note(db: AsyncSession, p: Project) -> str | None:
    """Where the goods actually go, for the printed Remarks column."""
    if not p.customer_id:
        return None
    cust = await db.get(Customer, p.customer_id)
    if not cust:
        return None
    addr = (cust.delivery_address or "").strip()
    return f"BARANG DI KIRIM KE:\n{addr}" if addr else None


async def _address_options(db: AsyncSession, p: Project) -> list[dict]:
    """The addresses a delivery order may go to, for the picker.

    The customer's delivery (site) address, office and tax address, and any
    address an earlier delivery order for this customer went to — a site
    somebody typed once is a site the next shipment goes to as well.
    """
    if not p.customer_id:
        return []
    cust = await db.get(Customer, p.customer_id)
    out: list[dict] = []
    seen: set[str] = set()

    def add(label: str, addr: str | None):
        a = (addr or "").strip()
        if a and a.lower() not in seen:
            seen.add(a.lower())
            out.append({"label": label, "address": a})

    if cust:
        add("Delivery address (site)", cust.delivery_address)
        add("Office", cust.company_address)
        add("Tax (NPWP) address", cust.tax_address)
    earlier = (await db.scalars(
        select(DeliveryOrder.ship_to)
        .join(Project, DeliveryOrder.project_id == Project.id)
        .where(Project.customer_id == p.customer_id,
               DeliveryOrder.ship_to.is_not(None))
        .order_by(DeliveryOrder.created_at.desc()).limit(20)
    )).all()
    for a in earlier:
        add("Used on an earlier delivery order", a)
    return out


async def _default_attention(db: AsyncSession, p: Project) -> str | None:
    """U/P: the customer's primary contact, with their number."""
    if not p.customer_id:
        return None
    c = (await db.scalars(
        select(CustomerContact).where(CustomerContact.customer_id == p.customer_id)
        .order_by(CustomerContact.is_primary.desc(), CustomerContact.created_at.asc())
        .limit(1))).first()
    if not c:
        return None
    phone = c.phone or c.whatsapp
    return c.name + (f" — HP {phone}" if phone else "")


class DeliveryPackageIn(BaseModel):
    """One peti/koli on the Surat Jalan Ekspedisi."""
    label: str | None = None
    description: str | None = None
    qty: str | None = None
    note: str | None = None


def _clean_packages(rows) -> list[dict]:
    out = []
    for r in rows or []:
        r = r if isinstance(r, dict) else r.model_dump()
        if not any((str(r.get(k) or "")).strip() for k in ("description", "qty")):
            continue
        out.append({k: (str(r.get(k) or "")).strip() or None
                    for k in ("label", "description", "qty", "note")})
    return out


class DeliveryLineIn(BaseModel):
    description: str
    qty: float = 0
    uom: str | None = None
    # Carried so a shipment assembled by hand still deducts the right
    # catalogue row rather than falling back to a name match.
    sku: str | None = None


async def _file_do_approval(db: AsyncSession, do: DeliveryOrder, *,
                            requester: User, project: Project | None = None):
    """Put this delivery order in front of finance for release.

    Filed for everybody, finance included: the signature and the sheet
    are the same event, so a delivery order that nobody signed is a delivery
    order that does not exist on paper. One pending request per document —
    withdrawing an approval files a new one, and issuing twice never queues
    the same sheet twice.
    """
    from app.models.approval import ApprovalRequest, ApprovalStatus
    already = await db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.target_type == "delivery_order",
        ApprovalRequest.target_id == do.id,
        ApprovalRequest.status == ApprovalStatus.PENDING.value,
    ))
    if already:
        return already
    n = len(do.items or [])
    where = f" — {project.code}" if project is not None else ""
    return await request_approval(
        db,
        target_type="delivery_order",
        target_id=do.id,
        requested_by=requester.id,
        required_role=Role.FINANCE,
        reason=(f"Delivery order {do.number}{where}"
                + (f" ({n} line(s))" if n else "")),
        payload={"action": "issue", "number": do.number,
                 "project_id": str(do.project_id) if do.project_id else None},
    )


async def _settle_do_approval(db: AsyncSession, do_id: UUID, *,
                              approve: bool, decider: User | None = None,
                              drop: bool = False) -> int:
    """Close any request still waiting on this delivery order.

    A delivery order can be released from the project page or from the
    approvals inbox, and either way the other one must stop asking. Deleting
    the document drops the request outright — nothing left to decide.
    """
    from app.models.approval import ApprovalRequest, ApprovalStatus
    rows = (await db.scalars(select(ApprovalRequest).where(
        ApprovalRequest.target_type == "delivery_order",
        ApprovalRequest.target_id == do_id,
        ApprovalRequest.status == ApprovalStatus.PENDING.value,
    ))).all()
    for r in rows:
        if drop:
            await db.delete(r)
            continue
        r.status = (ApprovalStatus.APPROVED if approve
                    else ApprovalStatus.REJECTED).value
        r.decided_by = decider.id if decider else None
        r.decided_at = datetime.now(UTC)
        r.decision_notes = ("Released on the project page"
                            if approve else "Withdrawn on the project page")
    await db.flush()
    return len(rows)


async def _do_approval_state(db: AsyncSession,
                             do_ids: list[UUID]) -> dict[UUID, dict]:
    """The latest approval request per delivery order, for the tables.

    A pending one says "with the director"; a rejected one carries the reason
    they sent it back, which is the thing the desk actually needs to read.
    """
    from app.models.approval import ApprovalRequest
    if not do_ids:
        return {}
    rows = (await db.scalars(select(ApprovalRequest).where(
        ApprovalRequest.target_type == "delivery_order",
        ApprovalRequest.target_id.in_(do_ids),
    ).order_by(ApprovalRequest.created_at.asc()))).all()
    out: dict[UUID, dict] = {}
    for r in rows:
        out[r.target_id] = {
            "id": str(r.id), "status": r.status,
            "notes": r.decision_notes, "decided_at": r.decided_at,
        }
    return out


async def _raise_delivery_order(db: AsyncSession, p: Project, *, user: User,
                                courier: str | None = None,
                                file: UploadFile | None = None,
                                tracking_no: str | None = None,
                                number: str | None = None,
                                items: list[dict] | None = None,
                                remarks: str | None = None,
                                split_index: int | None = None,
                                ship_to: str | None = None,
                                attention: str | None = None,
                                packages: list[dict] | None = None) -> DeliveryOrder:
    """File a delivery order for this project.

    Everything is optional and everything has an answer: the caller states
    the lines this shipment carries, or the whole order goes on it; the
    caller names it, or it takes the next number off the counter.
    """
    do = DeliveryOrder(
        project_id=p.id,
        number=number or await _next_doc_number(db, DeliveryOrder, "DO"),
        split_index=max(1, int(split_index or 1)),
        courier=courier, status="pending",
        tracking_no=(tracking_no or "").strip() or None,
        # The goods, and where they go. A delivery order with no lines can't
        # be printed and can't be signed for, and both are already known
        # here — the customer said what they ordered on their PO, and their
        # record says where deliveries go.
        items=items if items is not None else await _do_lines(db, p),
        # Where it goes: the address picked for this shipment, else the
        # customer's delivery (site) address.
        ship_to=((ship_to or "").strip() or await _default_ship_to(db, p)),
        attention=((attention or "").strip() or await _default_attention(db, p)),
        packages=packages or [],
        prepared_by=user.id,
    )
    do.remarks = (remarks.strip() if (remarks or "").strip()
                  else (f"BARANG DI KIRIM KE:\n{do.ship_to}" if do.ship_to
                        else await _ship_to_note(db, p)))
    db.add(do)
    await db.flush()
    if file is not None:
        await _save_attachment(db, file=file, owner_type="delivery_order",
                               owner_id=do.id, user=user, label="delivery_order")
    # Finance has to release it before it prints, and until now the only
    # way they learned a delivery order was waiting was somebody opening the
    # project and seeing the grey chip. File it as an approval request so it
    # lands in the inbox with everything else that needs their signature.
    await _file_do_approval(db, do, requester=user, project=p)
    # Goods leaving under this sheet leave the shelf with it. Parts the
    # catalogue doesn't know are skipped rather than invented — a delivery
    # order is not where an item is introduced.
    # Goods leaving were received first — catch up any order nobody recorded,
    # so the delivery order has stock to come out of.
    from app.services.receiving import receive_rest
    await receive_rest(db, p.id, user)
    from app.services.stock_sync import issue_delivery_order as _stock_out
    await _stock_out(db, do, user)
    return do


async def _open_delivery_orders(db: AsyncSession, project_id: UUID) -> list[DeliveryOrder]:
    return list((await db.scalars(
        select(DeliveryOrder).where(DeliveryOrder.project_id == project_id)
        .order_by(DeliveryOrder.created_at.asc())
    )).all())


@router.get("/projects/{project_id}/delivery-order/prefill")
async def delivery_order_prefill(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """What is left to send, ready to be made into a delivery order.

    The same idea as the purchase order's prefill: the lines come from the
    customer's own order, and each says how much of it has already gone out
    on an earlier delivery order. An order rarely ships in one go — two of
    the four now, the rest when the mill delivers — and without the running
    count the second sheet quietly ships the first one's goods again.
    """
    if Role(user.role) not in (_INVOICE_ISSUER_ROLES | _DO_DESK):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not yours to raise.")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)

    from app.services.item_codes import fill_item_codes
    ordered = await fill_item_codes(db, await _billing_lines(db, p), p)
    sent: dict[str, float] = {}
    covered_by: dict[str, list[str]] = {}
    for d in await _open_delivery_orders(db, project_id):
        for it in (d.items or []):
            key = str(it.get("description") or "").strip().lower()
            sent[key] = sent.get(key, 0.0) + float(it.get("qty") or 0)
            covered_by.setdefault(key, []).append(d.number)

    items = []
    for i, it in enumerate(ordered, 1):
        key = str(it.get("description") or "").strip().lower()
        qty = float(it.get("qty") or 0)
        done = sent.get(key, 0.0)
        items.append({
            "line_no": i,
            "sku": it.get("sku"),
            "description": it.get("description"),
            "uom": it.get("uom") or "EA",
            "qty_ordered": qty,
            "qty_sent": done,
            # What this sheet would send if nobody touches it: the remainder,
            # or nothing at all when the line is already covered.
            "qty": max(0.0, qty - done),
            "sent_on": covered_by.get(key, []),
        })
    # Before the whole job's QC, with the stock part checked: the sheet
    # carries only what is held from stock.
    stock_part = not p.qc_passed_at and bool((p.meta or {}).get("stock_qc_passed_at"))
    if stock_part:
        caps = await _stock_part_lines(db, p)
        for row, cap in zip(items, caps):
            row["qty"] = min(row["qty"], cap["qty"])
            row["from_stock"] = cap["qty"]
    return {
        "stock_part": stock_part,
        "project_id": str(p.id), "project_code": p.code,
        "suggested_number": await _next_doc_number(db, DeliveryOrder, "DO"),
        "suggested_split": len(await _open_delivery_orders(db, project_id)) + 1,
        "remarks": await _ship_to_note(db, p),
        "items": items,
        "qc_passed": bool(p.qc_passed_at),
        # Where it can go — pick one, or type another.
        "addresses": await _address_options(db, p),
        "ship_to": await _default_ship_to(db, p),
        "attention": await _default_attention(db, p),
    }


class DeliveryOrderIn(BaseModel):
    """A delivery order as somebody fills it in, not as a copy of an order."""
    number: str | None = None
    split_index: int | None = None
    courier: str | None = None
    tracking_no: str | None = None
    remarks: str | None = None
    items: list[DeliveryLineIn] | None = None
    ship_to: str | None = None
    attention: str | None = None
    packages: list[DeliveryPackageIn] | None = None


async def _stock_part_lines(db: AsyncSession, p: Project) -> list[dict]:
    """The customer-order lines a stock-first delivery order may carry: as
    much of each as is held for the job on our shelf and not yet sent."""
    from app.models.inventory import InventoryItem
    from app.services.item_codes import fill_item_codes
    from app.services.stock_sync import ItemIndex
    from app.services.stock_use import held_qty_by_item
    held = dict(await held_qty_by_item(db, p.id))
    idx = ItemIndex((await db.scalars(select(InventoryItem))).all())
    out = []
    for it in await fill_item_codes(db, await _billing_lines(db, p), p):
        item = idx.find(it.get("sku"), it.get("description"))
        room = held.get(item.id, 0.0) if item is not None else 0.0
        take = min(float(it.get("qty") or 0), room)
        if item is not None:
            held[item.id] = room - take
        out.append({"description": it.get("description"), "sku": it.get("sku"),
                    "uom": it.get("uom") or "EA", "qty": round(max(take, 0.0), 4)})
    return out


async def _assert_stock_part(db: AsyncSession, p: Project, items: list[dict]) -> None:
    """Before the whole job's QC, a delivery order carries only what is held
    for it from stock."""
    from app.models.inventory import InventoryItem
    from app.services.stock_sync import ItemIndex
    from app.services.stock_use import held_qty_by_item
    held = dict(await held_qty_by_item(db, p.id))
    idx = ItemIndex((await db.scalars(select(InventoryItem))).all())
    for it in items:
        q = float(it.get("qty") or 0)
        if q <= 0:
            continue
        item = idx.find(it.get("sku"), it.get("description"))
        room = held.get(item.id, 0.0) if item is not None else 0.0
        if q > room + 1e-9:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Before the whole job's QC only the stock part can go — "
                f"{it.get('description')}: {room:g} held from stock, {q:g} on this sheet.")
        held[item.id] = room - q
    if not any(float(it.get("qty") or 0) > 0 for it in items):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Nothing held from stock is left to send ahead of the rest.")


@router.post("/projects/{project_id}/delivery-order", status_code=201)
async def issue_delivery_order(
    project_id: UUID,
    payload: DeliveryOrderIn | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Make a delivery order, the way a quotation or a purchase order is made.

    It is a document somebody fills in, not a copy of the customer's order:
    its own number, its own date, the lines *this* shipment carries and the
    quantities on the truck today. Half an order going now and half in three
    weeks is two delivery orders, each true about itself — which is the whole
    reason the lines are editable rather than copied.

    Sent with no body it still does the obvious thing: everything not yet
    delivered, numbered off the counter, addressed where the customer's
    record says deliveries go.

    This is the first of the two close-out documents. The goods go out under
    it, the customer signs it, and the invoice that follows bills for what it
    says.
    """
    if Role(user.role) not in _INVOICE_ISSUER_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Finance/admin/director only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    stock_first = False
    if not p.qc_passed_at:
        # The stock part of a mixed job may go first, once it has passed its
        # own QC — and only goods held for the job on our shelf.
        if not (p.meta or {}).get("stock_qc_passed_at"):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "The delivery order can only be issued after QC has passed — "
                "it says the goods left in this condition.",
            )
        stock_first = True
    payload = payload or DeliveryOrderIn()

    items = None
    if payload.items is not None:
        rows = [i for i in payload.items if float(i.qty or 0) > 0]
        if not rows:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "A delivery order needs at least one line with a quantity on "
                "it — an empty sheet is nothing for the customer to sign.",
            )
        items = [{"description": i.description, "qty": float(i.qty or 0),
                  "uom": (i.uom or "EA"), "sku": i.sku} for i in rows]
        from app.services.item_codes import fill_item_codes
        items = await fill_item_codes(db, items, p, by_position=False)
    elif stock_first:
        items = [{"description": x["description"], "qty": x["qty"], "uom": x["uom"],
                  "sku": x["sku"]} for x in (await _stock_part_lines(db, p)) if x["qty"] > 0]
    if stock_first:
        await _assert_stock_part(db, p, items or [])

    number = (payload.number or "").strip() or None
    if number:
        clash = await db.scalar(select(DeliveryOrder).where(
            DeliveryOrder.number == number))
        if clash:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"'{number}' is already used by another delivery order")

    do = await _raise_delivery_order(
        db, p, user=user, courier=payload.courier,
        tracking_no=payload.tracking_no, number=number, items=items,
        remarks=payload.remarks, split_index=payload.split_index,
        ship_to=payload.ship_to, attention=payload.attention,
        packages=_clean_packages(payload.packages))
    if stock_first:
        # Remembered, so this sheet going out doesn't count as the whole job
        # delivered (project_stage.delivery_done).
        meta = dict(p.meta or {})
        meta["stock_first_dos"] = [*(meta.get("stock_first_dos") or []), do.number]
        p.meta = meta
        await db.flush()
    return {"delivery_order": {
        "id": str(do.id), "number": do.number, "split_index": do.split_index,
        "courier": do.courier, "tracking_no": do.tracking_no,
        "items": do.items, "remarks": do.remarks, "ship_to": do.ship_to,
        "attention": do.attention, "packages": do.packages}}


@router.post("/projects/{project_id}/issue-invoice", status_code=201)
async def issue_invoice(
    project_id: UUID,
    amount: float | None = Form(None),
    tax_amount: float | None = Form(None),
    due_date: str | None = Form(None),
    courier: str | None = Form(None),
    create_delivery_order: bool = Form(True),
    invoice_type: str = Form(
        "final",
        description=(
            "'dp' for a down-payment invoice issued before delivery, "
            "'final' for the post-delivery invoice, 'single' for a "
            "one-shot invoice."
        ),
    ),
    invoice_file: UploadFile | None = File(None),
    delivery_order_file: UploadFile | None = File(None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Issue the invoice — after the delivery order it bills for.

    Two flavours: a **down-payment ('dp')** invoice can be filed anytime after
    the customer PO is approved — the customer pays a deposit before we start
    delivery — and a **final ('final')** invoice which is issued after QC
    passes to bill the remaining balance. 'single' is the legacy one-shot mode
    (whole amount in a single invoice, issued post-QC).

    **The delivery order comes first.** You bill for goods you have sent, so a
    final invoice on a project with no delivery order is a bill for nothing
    identifiable — and when the customer queries it, the DO number is the
    thing that answers them. A down-payment invoice is the exception by
    definition: it is billed *before* delivery, so it has no DO to follow.

    `create_delivery_order` keeps the one-press path: with no DO on the
    project it raises one first and then bills against it, so the two
    documents are still created in that order. Pass it false to bill against
    a delivery order that already exists.

    The invoice parks at `pending_finance` regardless of type: finance signs
    it off with its faktur pajak number, and finance releases the delivery
    order beside it — the goods and the bill leave together and are signed
    off by the desk that reconciles one against the other.
    """
    if Role(user.role) not in _INVOICE_ISSUER_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Finance/admin/director only")
    itype = (invoice_type or "final").strip().lower()
    if itype not in {"dp", "final", "single"}:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "invoice_type must be 'dp', 'final', or 'single'")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    # DP invoices are issued BEFORE delivery, so no QC gate; final/single stay
    # gated on QC to preserve the post-delivery billing flow.
    if itype != "dp" and not p.qc_passed_at:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The final invoice can only be issued after QC has passed. "
            "Issue a down-payment ('dp') invoice if you need to bill before delivery.",
        )
    if not p.customer_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Project has no customer.")

    # One invoice per project.
    #
    # Pressing Issue twice used to produce two invoices for the same amount on
    # the same project — both real, both approvable, two bills for one job.
    # The first guard refused only a repeat of the same type and let a second
    # one through on purpose ("additional"); that door is closed now. A
    # project is billed once: one final (or single) invoice. The only invoice
    # that may sit beside it is the down payment — the deposit taken before
    # delivery, which the final invoice then balances — and there is one of
    # those at most too. A rejected invoice does not count; it is replaced.
    slot = ("dp",) if itype == "dp" else ("final", "single")
    first = (await db.scalars(
        select(Invoice).where(
            Invoice.project_id == project_id,
            Invoice.type.in_(slot),
            Invoice.status != "rejected",
        ).order_by(Invoice.created_at.asc())
    )).first()
    if first is not None:
        what = "a down-payment invoice" if itype == "dp" else "an invoice"
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"This project already has {what} — {first.number} for "
            f"{float(first.total or 0):,.0f}. A project is billed once: use "
            "that one, or delete it first if it is wrong.",
        )

    # The delivery order comes first. A down-payment invoice is billed before
    # delivery by definition, so it is the one exception.
    do = None
    if itype != "dp":
        existing = await _open_delivery_orders(db, project_id)
        if not existing:
            if not create_delivery_order:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Issue the delivery order first — the invoice bills for "
                    "what it says went out, and its number is what answers "
                    "the customer when they query the bill.",
                )
            do = await _raise_delivery_order(db, p, user=user, courier=courier,
                                             file=delivery_order_file)
        elif create_delivery_order and delivery_order_file is not None:
            # Nothing to raise, but a sheet was handed in for the one that
            # already exists.
            await _save_attachment(db, file=delivery_order_file,
                                   owner_type="delivery_order",
                                   owner_id=existing[-1].id, user=user,
                                   label="delivery_order")
            do = existing[-1]
        else:
            do = existing[-1]

    parsed_due: date | None = None
    if due_date:
        try:
            parsed_due = date.fromisoformat(due_date)
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "due_date must be YYYY-MM-DD") from e

    quotation = await db.get(Quotation, p.quotation_id) if p.quotation_id else None
    # Invoice.amount is the DPP (net, pre-tax) everywhere else — the e-Faktur
    # export files it as JUMLAH_DPP with tax_amount as JUMLAH_PPN, and the DP
    # sibling defaults from the PO total (Σ qty × unit_price, net).
    # Quotation.total is GROSS (after_discount + PPN), so defaulting from it
    # put tax inside the DPP and then added PPN again on top.
    # What the customer actually ordered: the lines on their PO, not every
    # line that was quoted. A quotation of ten lines with a PO for three used
    # to be invoiced for all ten. The quotation's discount is applied in
    # proportion to the part of it that was ordered.
    from app.models.customer_po import CustomerPO as _CPO
    _po = (await db.scalars(
        select(_CPO).where(_CPO.project_id == p.id, _CPO.status != "rejected")
        .order_by(_CPO.created_at.desc()).limit(1))).first()
    _po_net = (sum(float(i.get("qty") or 0) * float(i.get("unit_price") or 0)
                   for i in (_po.items or []) if isinstance(i, dict))
               if _po is not None else 0.0)
    if amount is not None:
        inv_amount = float(amount)
    elif _po_net > 0:
        inv_amount = _po_net
        q_sub = float(quotation.subtotal or 0) if quotation is not None else 0.0
        q_disc = float(quotation.discount_amount or 0) if quotation is not None else 0.0
        if q_sub > 0 and q_disc > 0:
            inv_amount = round(_po_net - q_disc * min(1.0, _po_net / q_sub), 2)
    elif quotation is not None:
        inv_amount = float(quotation.subtotal or 0) - float(quotation.discount_amount or 0)
    else:
        inv_amount = float(p.po_value or 0)
    # Default the PPN from the quotation's tax rate when finance didn't type one.
    if tax_amount is not None:
        inv_tax = float(tax_amount)
    elif quotation is not None:
        inv_tax = inv_amount * float(quotation.tax_pct or 0) / 100.0
    else:
        inv_tax = 0.0
    total = inv_amount + inv_tax

    inv = Invoice(
        number=await _next_doc_number(db, Invoice, "INV"),
        project_id=project_id, customer_id=p.customer_id,
        type=itype,
        issue_date=date.today(), due_date=parsed_due,
        amount=inv_amount, tax_amount=inv_tax, total=total,
        status="pending_finance",
        # Faktur pajak is filled in by finance on approval, not on issue.
        faktur_pajak_no=None,
        faktur_pajak_status="none",
        issued_by=user.id,
    )
    db.add(inv)
    await db.flush()

    if invoice_file is not None:
        await _save_attachment(db, file=invoice_file, owner_type="invoice",
                               owner_id=inv.id, user=user, label="invoice")

    return {
        "invoice": {"id": str(inv.id), "number": inv.number, "status": inv.status,
                    "type": inv.type, "total": float(inv.total or 0),
                    "faktur_pajak_no": inv.faktur_pajak_no},
        "delivery_order": {"id": str(do.id), "number": do.number} if do else None,
    }


@router.post("/projects/{project_id}/approve-documents")
async def approve_documents(
    project_id: UUID,
    faktur_pajak_no: str | None = Form(
        None, description="Faktur pajak number, if finance has it yet"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Sign off the delivery order and the invoice in one action.

    Both signatures are finance's now — the goods and the bill leave together,
    and the desk reconciling one against the other signs both. So doing them
    in one press is finance doing its own job twice rather than a shortcut
    past anybody, and this is open to finance as well as the director.

    It used to be director-only, on the reasoning that the delivery order was
    the director's and the invoice finance's, so one person giving both
    signatures needed to outrank both. That reasoning went with the change.

    Worth being plain about what it costs: with both signatures on one desk
    there is no second pair of eyes between issuing a document and approving
    it. Admin still cannot use this, and the director can still sign either
    on its own, but the separation that used to exist between the two
    signatures is gone by design rather than by accident.

    Everything still pending on the project is signed. Anything already
    signed is left exactly as it is rather than re-stamped with today's date
    and this person's name.
    """
    if Role(user.role) is not Role.FINANCE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Signing both documents is finance's.",
        )
    # Optional, like everywhere else now: the number comes out of e-Faktur on
    # its own schedule, and finance types it in afterwards. Signing both
    # documents is a decision that should not wait on it.
    fp_no = (faktur_pajak_no or "").strip()
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)

    from app.core.audit import record as audit_record

    dos_done: list[str] = []
    for d in await _open_delivery_orders(db, project_id):
        if d.approved_at or d.status == "delivered":
            continue
        if not (d.items or []):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"{d.number} has no lines — there is nothing for the customer "
                "to sign for. Add what is being delivered first.",
            )
        d.approved_by = user.id
        d.approved_at = datetime.now(UTC)
        await _settle_do_approval(db, d.id, approve=True, decider=user)
        dos_done.append(d.number)
        await audit_record(db, actor=user, action="approve",
                           entity="delivery_order", entity_id=d.id,
                           after={"number": d.number, "with_invoice": True})

    invs_done: list[str] = []
    invoices = (await db.scalars(
        select(Invoice).where(Invoice.project_id == project_id,
                              Invoice.status == "pending_finance")
        .order_by(Invoice.created_at.asc())
    )).all()
    for inv in invoices:
        if fp_no:
            inv.faktur_pajak_no = fp_no
            inv.faktur_pajak_status = "issued"
        else:
            inv.faktur_pajak_status = "pending"
        inv.status = "approved"
        inv.approved_by = user.id
        inv.approved_at = datetime.now(UTC)
        invs_done.append(inv.number)
        await audit_record(db, actor=user, action="approve", entity="invoice",
                           entity_id=inv.id,
                           after={"number": inv.number,
                                  "faktur_pajak_no": fp_no or None,
                                  "with_delivery_order": True})
    if invs_done or dos_done:
        # Delivered before invoiced, decided from the facts — see
        # services/project_stage.py.
        from app.services.project_stage import settle_delivery_and_invoice
        await db.flush()
        await settle_delivery_and_invoice(db, p)
    if not dos_done and not invs_done:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Nothing on this project is waiting for a signature.")
    await db.flush()
    return {"ok": True, "delivery_orders": dos_done, "invoices": invs_done,
            "faktur_pajak_no": fp_no or None}


@router.post("/projects/{project_id}/customer-received")
async def mark_customer_received(project_id: UUID,
                                 db: AsyncSession = Depends(get_db),
                                 user: User = Depends(get_current_user)):
    """Admin confirms the customer received the goods — the final step."""
    if Role(user.role) not in _ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    p.customer_received_at = datetime.now(UTC)
    # Mark any outstanding delivery orders delivered.
    for do in (await db.scalars(
        select(DeliveryOrder).where(
            DeliveryOrder.project_id == project_id,
            DeliveryOrder.status != "delivered",
        )
    )).all():
        do.status = "delivered"
        if not do.delivered_at:
            do.delivered_at = datetime.now(UTC)
    # Customer-received is the trigger for the 'delivered' project status —
    # and for 'invoiced' too when the invoice was approved ahead of it.
    from app.services.project_stage import settle_delivery_and_invoice
    await db.flush()
    await settle_delivery_and_invoice(db, p)
    await db.flush()
    return {"ok": True, "customer_received_at": p.customer_received_at}


class QCDecision(BaseModel):
    decision: str  # "pass" | "fail"
    findings: str | None = None
    # "stock": QC only the part of a mixed job that comes from our shelf, so
    # it can go out ahead of the goods still coming from a supplier. It
    # neither moves the job nor closes its work orders — the full QC does.
    part: str | None = None


@router.post("/projects/{project_id}/qc")
async def record_qc(project_id: UUID, payload: QCDecision,
                    db: AsyncSession = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """Operations records the final QC check. Passing hands the project to
    admin (status → qc) to issue the delivery order + invoice; failing parks
    it with findings."""
    if Role(user.role) not in _OPS_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Operations only")
    if payload.decision not in ("pass", "fail"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "decision must be pass|fail")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if (payload.part or "") == "stock":
        from app.services.stock_use import job_source
        if await job_source(db, p) != "mixed":
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Only a job that is partly from stock has a stock part to check on its own — "
                "record the QC for the whole job.")
        meta = dict(p.meta or {})
        meta["stock_qc_decision"] = payload.decision
        meta["stock_qc_passed_at"] = datetime.now(UTC).isoformat() if payload.decision == "pass" else None
        if payload.findings is not None:
            meta["stock_qc_findings"] = payload.findings
        p.meta = meta
        await db.flush()
        return {"ok": True, "part": "stock", "stock_qc_decision": payload.decision,
                "stock_qc_passed_at": meta["stock_qc_passed_at"], "status": p.status}
    p.qc_decision = payload.decision
    meta = dict(p.meta or {})
    if payload.findings is not None:
        meta["qc_findings"] = payload.findings
    p.meta = meta
    if payload.decision == "pass":
        p.qc_passed_at = datetime.now(UTC)
        advance_project_status(p, "qc")
        # Close any still-open work orders — operations is done with the goods.
        for wo in (await db.scalars(
            select(WorkOrder).where(
                WorkOrder.project_id == project_id,
                WorkOrder.completed_at.is_(None),
            )
        )).all():
            wo.completed_at = datetime.now(UTC)
    else:
        p.qc_passed_at = None
    await db.flush()
    # Goods being QC'd were received: catch up any order nobody recorded.
    from app.services.receiving import receive_if_past
    await receive_if_past(db, p, user)
    return {"ok": True, "qc_decision": p.qc_decision,
            "qc_passed_at": p.qc_passed_at, "status": p.status}


class WorkOrderIn(BaseModel):
    code: str
    stage: str = "receiving"
    notes: str | None = None


# Work-order stages that map to a project status. When a WO of one of these
# stages is created / staged-into / completed, the project advances to the
# matching status (forward-only via advance_project_status).
_WO_STAGE_TO_PROJECT_STATUS = {"qc": "qc", "packaging": "packaging"}

_ALLOWED_WO_STAGES = {"receiving", "warehousing", "qc", "packaging", "delivery"}

# Who may create / mutate work orders. Purchasing handles the material-side
# stages, admin runs the ops board, director oversees. Sales/HR/finance don't
# touch WOs — the endpoint used to let anyone with a session file one, which
# is what let production stages be created out of step with the project.
_WO_MUTATOR_ROLES = {Role.PURCHASING, Role.ADMIN, Role.DIRECTOR}

# The minimum project stage required before a WO of the given kind can exist.
# The rule enforced below is stricter — the WO can move the project by AT MOST
# one status forward (via advance_project_status), so trying to file a
# packaging WO on a project that's still at 'drawing' is rejected outright
# rather than silently creating a mismatched record.
_WO_STAGE_MIN_PROJECT_STATUS = {
    "receiving":   "production",
    "warehousing": "production",
    "qc":          "production",   # creating the QC WO bumps project 'production' → 'qc'
    "packaging":   "qc",           # creating the packaging WO bumps 'qc' → 'packaging'
    "delivery":    "packaging",    # delivery WO ships out after packaging
}


def _project_stage_idx(status: str) -> int:
    from app.models.operation import PROJECT_STATUS_ORDER as _order
    try:
        return _order.index(status)
    except ValueError:
        return -1


def _assert_wo_allowed_for_project(p: "Project", stage: str) -> None:
    """Raise if the WO's stage isn't consistent with the project's current
    position on the pipeline. The rule is 'at most one project-stage ahead'
    so the WO board can't get decoupled from the project status."""
    stage = (stage or "").lower()
    if stage not in _ALLOWED_WO_STAGES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Unknown work-order stage '{stage}'. "
            f"Use one of: {', '.join(sorted(_ALLOWED_WO_STAGES))}.",
        )
    min_required = _WO_STAGE_MIN_PROJECT_STATUS[stage]
    cur_idx = _project_stage_idx(p.status)
    min_idx = _project_stage_idx(min_required)
    if cur_idx < 0:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Project status '{p.status}' isn't part of the operations pipeline.",
        )
    if cur_idx < min_idx:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Can't file a '{stage}' work order while the project is still "
            f"at '{p.status}'. The project has to reach '{min_required}' "
            "first — advance the previous stages (purchasing → drawing → "
            "drawing_approved → production …) before jumping ahead.",
        )


async def _assert_stage_free(db: AsyncSession, project_id, stage: str,
                             exclude_id=None) -> None:
    """One work order per stage per project — none of them is repeated.

    Each stage is a single step on the job (receiving, warehousing, QC,
    packaging, delivery); a second card for the same step splits the shop
    floor's ticks across two and lets one be completed while the other says
    the step is still open.
    """
    stage = (stage or "").lower()
    if not stage or not project_id:
        return
    stmt = select(WorkOrder).where(WorkOrder.project_id == project_id,
                                   func.lower(WorkOrder.stage) == stage)
    if exclude_id is not None:
        stmt = stmt.where(WorkOrder.id != exclude_id)
    other = (await db.scalars(stmt)).first()
    if other is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"This project already has a {stage} work order ({other.code}). "
            "Each stage has one work order — use that one.",
        )


async def _assert_delivery_order_released(db: AsyncSession, project_id, stage: str) -> None:
    """A delivery work order comes after the delivery order, not before it.

    The delivery WO is the goods physically going out, and the delivery order
    is the document they go out under — the sheet the driver carries and the
    customer signs. So the WO waits until a delivery order exists on the job
    AND finance has released it (only a released one prints). Applies to
    filing a delivery WO, moving one into delivery, and completing one.
    """
    if (stage or "").lower() != "delivery" or not project_id:
        return
    released = await db.scalar(
        select(func.count(DeliveryOrder.id)).where(
            DeliveryOrder.project_id == project_id,
            DeliveryOrder.approved_at.is_not(None),
        )
    )
    if released:
        return
    raised = await db.scalar(
        select(func.count(DeliveryOrder.id)).where(DeliveryOrder.project_id == project_id)
    )
    raise HTTPException(
        status.HTTP_409_CONFLICT,
        ("The delivery order on this job hasn't been released by finance yet — "
         "the delivery work order waits for that."
         if raised else
         "Raise the delivery order first — the delivery work order comes after "
         "it, and it has to be released by finance."),
    )


# ─── Receiving: what turned up, and what the shelf says ──────────────────────
#
# A purchase order puts its goods into stock the moment it opens, so the count
# reads "what we have plus what is on its way" — which is the figure somebody
# promising a delivery date needs. The gap it leaves is the one everybody hits:
# order ten, five arrive, and the shelf still says ten until a person notices.
#
# Receiving closes it. The receiving work order lists every line on every
# supplier PO feeding this job, with what was ordered and what has been
# counted in so far; you tick the lines that arrived, correct the quantities,
# and sync. Stock moves to what is actually in the building — see
# `stock_sync.sync_received`, which computes the difference rather than adding
# a second time.

_RECEIVING_ROLES = {Role.PURCHASING, Role.ADMIN, Role.MANAGER, Role.DIRECTOR}


from app.services.receiving import (  # noqa: E402 — shared receiving path
    pos_for_project as _pos_for_project,
    receipt_value as _receipt_value,
    receive_goods as _receive_goods,
    receive_rest as _receive_rest_on_completion,
)


@router.get("/projects/{project_id}/receiving")
async def receiving_lines(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """What this job ordered, what has been counted in, and where stock stands.

    One row per purchase-order line. `received` is what the shelf currently
    credits to this order for that part — which is the ordered quantity until
    somebody says otherwise, because that is what opening the order did. So
    the form opens pre-filled with the ordered figure and the common case
    (everything arrived) is one press with nothing to type.
    """
    from app.services.stock_sync import po_contribution

    if Role(user.role) not in _RECEIVING_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Purchasing, operations or management only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")

    from app.models.inventory import InventoryItem
    from app.models.purchasing import GoodsReceipt, Supplier

    out = []
    for po in await _pos_for_project(db, project_id):
        if po.status in ("cancelled", "draft"):
            continue
        supplier = await db.get(Supplier, po.supplier_id)
        contribution = await po_contribution(db, po)
        receipts = (await db.scalars(
            select(GoodsReceipt).where(GoodsReceipt.po_id == po.id)
            .order_by(GoodsReceipt.created_at.desc())
        )).all()
        # The most recent receipt's own figures, so re-opening the form shows
        # what was entered last time rather than starting blank.
        last_by_line: dict[int, float] = {}
        for gr in reversed(receipts):
            for row in (gr.items or []):
                try:
                    last_by_line[int(row.get("line_no"))] = float(row.get("qty") or 0)
                except (TypeError, ValueError):
                    continue

        lines = []
        for idx, line in enumerate(po.items or [], start=1):
            sku = (line.get("sku") or "").strip()
            item = None
            if sku:
                item = await db.scalar(
                    select(InventoryItem).where(InventoryItem.sku == sku).limit(1))
            ordered = float(line.get("qty") or 0)
            lines.append({
                "line_no": idx,
                "description": line.get("description") or line.get("name"),
                "sku": sku or None,
                "uom": line.get("uom"),
                "ordered": ordered,
                # What the shelf currently credits to this order for the part.
                "counted_in": contribution.get(item.id) if item else None,
                "last_received": last_by_line.get(idx),
                # Stock levels are purchasing's and management's, not sales'.
                "stock_now": (float(item.current_stock or 0) if item else None)
                             if user.role != "sales" else None,
            })
        out.append({
            "po_id": str(po.id), "number": po.number, "status": po.status,
            "supplier_name": supplier.name if supplier else None,
            "eta": po.eta,
            "receipts": [
                {"id": str(g.id), "received_at": g.received_at,
                 "items": g.items, "status": g.status, "created_at": g.created_at}
                for g in receipts
            ],
            "lines": lines,
        })
    return {"project_id": str(project_id), "purchase_orders": out}


class ReceiveLineIn(BaseModel):
    line_no: int
    qty: float


class ReceiveIn(BaseModel):
    po_id: UUID
    lines: list[ReceiveLineIn] = []
    received_at: str | None = None
    notes: str | None = None


@router.post("/projects/{project_id}/receiving")
async def record_receiving(
    project_id: UUID,
    payload: ReceiveIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Record what arrived on the ticked lines, and move stock to match.

    Two things happen and they are not the same thing. A **goods receipt** is
    filed, which is the document saying what was counted in and when — it is
    evidence, and it accumulates: a second delivery against the same order is a
    second receipt, not an edit of the first. And **stock is corrected** to the
    quantity in the building, which is a single figure per line however many
    receipts it took to get there.

    Only the lines sent are touched. A line left out is not "zero received", it
    is "nothing said yet", and treating those as the same would empty the shelf
    of everything nobody has got round to counting.
    """
    from datetime import date as date_t

    from app.models.purchasing import GoodsReceipt, SupplierPO
    from app.services.stock_sync import sync_received

    if Role(user.role) not in _RECEIVING_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Purchasing, operations or management only")
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    po = await db.get(SupplierPO, payload.po_id)
    if not po:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Purchase order not found")
    if po.project_id != project_id and str(project_id) not in (po.project_ids or []):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "That purchase order isn't on this project")
    if po.status in ("cancelled", "draft"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A '{po.status}' order has nothing to receive against.")
    if not payload.lines:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Pick at least one line that arrived.")

    count = len(po.items or [])
    received: dict[int, float] = {}
    for row in payload.lines:
        if not (1 <= row.line_no <= count):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"There is no line {row.line_no} on {po.number}")
        if row.qty < 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "A received quantity cannot be negative")
        received[row.line_no] = float(row.qty)

    when = None
    if payload.received_at:
        try:
            when = date_t.fromisoformat(payload.received_at)
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "received_at must be YYYY-MM-DD")

    moved, gr, payable = await _receive_goods(db, po, received, when, user)

    from app.core.audit import record as audit_record
    await audit_record(
        db, actor=user, action="received", entity="supplier_po", entity_id=po.id,
        after={"project_id": str(project_id), "goods_receipt_id": str(gr.id),
               "lines": [{"line_no": m["line_no"], "received": m["received"],
                          "delta": m["delta"]} for m in moved]},
    )
    return {"ok": True, "goods_receipt_id": str(gr.id), "po_number": po.number,
            "payable_added": round(payable, 2),
            "payable_amount": float(po.payable_amount or 0),
            "lines": moved,
            "stock_changed": [m for m in moved if abs(m["delta"]) > 1e-9]}


@router.post("/projects/{project_id}/work-orders", status_code=201)
async def add_work_order(project_id: UUID, payload: WorkOrderIn,
                         db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_user)):
    if Role(user.role) not in _WO_MUTATOR_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only purchasing, admin or director can file a work order.",
        )
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    # Refuse the WO outright if the project's still in pre-production
    # (purchasing / drawing / drawing_approved). Ops WOs only make sense
    # once physical work is starting.
    _assert_wo_allowed_for_project(p, payload.stage)
    await _assert_stage_free(db, project_id, payload.stage)
    await _assert_delivery_order_released(db, project_id, payload.stage)
    w = WorkOrder(project_id=project_id, code=payload.code,
                  stage=payload.stage, notes=payload.notes)
    db.add(w)
    # The WO is now legitimately at-or-just-past the project's stage, so
    # advance the project to the milestone the event represents — advance_project_status
    # is forward-only (it never regresses). A qc WO on a production project bumps
    # to qc; a packaging WO on a qc project bumps to packaging.
    bump = _WO_STAGE_TO_PROJECT_STATUS.get((payload.stage or "").lower())
    if bump:
        advance_project_status(p, bump)
    await db.flush()
    # A job at QC or later has had its goods in — receive what nobody recorded.
    from app.services.receiving import receive_if_past
    await receive_if_past(db, p, user)
    return {"id": str(w.id), "code": w.code, "stage": w.stage}


@router.patch("/work-orders/{wo_id}")
async def update_work_order(wo_id: UUID, stage: str | None = None,
                            notes: str | None = None, completed: bool = False,
                            db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_user)):
    w = await db.get(WorkOrder, wo_id)
    if not w:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if Role(user.role) not in _WO_MUTATOR_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only purchasing, admin or director can modify a work order.",
        )
    # Advancing a WO's own stage has to obey the same 'one project-stage
    # ahead at most' rule as creation — otherwise a WO can be dragged
    # straight to 'delivery' regardless of where the project actually is.
    if stage is not None and w.project_id:
        p_for_check = await db.get(Project, w.project_id)
        if p_for_check:
            _assert_wo_allowed_for_project(p_for_check, stage)
    # Into delivery, or completing one already there: the delivery order has
    # to be out first.
    if stage is not None:
        if (stage or "").lower() != (w.stage or "").lower():
            await _assert_stage_free(db, w.project_id, stage, exclude_id=w.id)
        await _assert_delivery_order_released(db, w.project_id, stage)
    elif completed and not w.completed_at:
        await _assert_delivery_order_released(db, w.project_id, w.stage)
    if stage is not None:  w.stage = stage
    if notes is not None:  w.notes = notes
    received_on_completion: list[dict] = []
    if completed and not w.completed_at:
        w.completed_at = datetime.now(UTC)
        # Completing the receiving work order puts the goods in stock (and
        # makes the supplier owed) for every line nobody counted by hand.
        if (w.stage or "").lower() == "receiving" and w.project_id:
            received_on_completion = await _receive_rest_on_completion(
                db, w.project_id, user)
    # Changing a WO into (or completing one already at) a project-mapped
    # stage advances the project — covers QC and packaging symmetrically.
    if w.project_id:
        bump = _WO_STAGE_TO_PROJECT_STATUS.get((stage or "").lower())
        if not bump and completed:
            bump = _WO_STAGE_TO_PROJECT_STATUS.get((w.stage or "").lower())
        if bump:
            p = await db.get(Project, w.project_id)
            if p:
                advance_project_status(p, bump)
                # Completing a QC work order also counts as "QC passed" so
                # finance can issue the invoice — issue_invoice gates on this.
                # NEVER when QC was explicitly failed: that would forge a pass
                # (qc_passed_at set while qc_decision stays "fail") and unlock
                # billing for goods that failed inspection. A failed QC has to
                # be re-recorded via POST /projects/{id}/qc.
                if (bump == "qc" and completed and not p.qc_passed_at
                        and p.qc_decision != "fail"):
                    p.qc_passed_at = datetime.now(UTC)
                    if not p.qc_decision:
                        p.qc_decision = "pass"
                from app.services.receiving import receive_if_past
                await db.flush()
                await receive_if_past(db, p, user)
    return {"ok": True, "id": str(w.id), "stage": w.stage,
            "completed_at": w.completed_at,
            "received": received_on_completion}


@router.delete("/work-orders/{wo_id}", status_code=204)
async def delete_work_order(
    wo_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Remove a work order filed by mistake.

    A work order is a task card, not a record of something that happened, so
    one added by accident — wrong stage, wrong project, added twice — is just
    clutter on the board and there was no way to take it off. The alternative
    people reach for is completing it, which is worse: the board then says
    work was done that nobody did.

    **A completed one is a different thing.** Somebody ticked it, which is a
    claim that the work happened; removing that is editing history rather than
    tidying a mistake. Only the director may, and only they can weigh whether
    the tick was itself the accident.

    Two things this does not do, both deliberate:

    * **The project's stage does not move back.** Filing the work order may
      have advanced it, but the stage records the furthest point the job has
      reached and other things are already resting on it — logistics, invoice
      gates, the ops board. Un-advancing on a deleted card would drag those
      backwards for a reason that has nothing to do with them.
    * **Stock is untouched.** Deleting a receiving work order does not
      un-receive anything: the goods arrived, and what recorded that is the
      goods receipt and its movements, not the card that reminded somebody to
      go and count. Correct a wrong quantity by syncing receiving again.
    """
    w = await db.get(WorkOrder, wo_id)
    if not w:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Work order not found")
    role = Role(user.role)
    if role not in _WO_MUTATOR_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only purchasing, admin or director can remove a work order.")
    if w.completed_at and role != Role.DIRECTOR:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This work order is marked complete — somebody recorded the work "
            "as done. Only the director can remove it.")

    from app.core.audit import record as audit_record
    await audit_record(
        db, actor=user, action="deleted", entity="work_order", entity_id=w.id,
        before={"code": w.code, "stage": w.stage,
                "project_id": str(w.project_id) if w.project_id else None,
                "completed_at": w.completed_at.isoformat() if w.completed_at else None},
    )
    await db.delete(w)
    return None


@router.get("/work-orders")
async def list_work_orders(
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
    stage: str | None = None,
    completed: bool | None = None,
    project_id: UUID | None = None,
):
    """List work orders, optionally scoped to a stage / completion / project.

    Used by the Operation board's per-stage screens — pass ?stage=receiving
    to render a focused view of just that column."""
    from app.models.crm import Customer
    # Work orders on a deleted project are gone; on a finished project an
    # incomplete WO is historical, not open work.
    stmt = (
        select(WorkOrder)
        .join(Project, WorkOrder.project_id == Project.id)
        .where(Project.is_deleted.is_(False))
        .order_by(WorkOrder.created_at.desc())
    )
    # Sales sees their own customers' work and nobody else's — the same
    # boundary the projects list draws. The operation board was the one
    # surface that skipped it, so a rep opening a stage read the whole
    # company's order book: every other rep's customers, by name, with what
    # each is waiting for and when it is promised.
    if Role(_user.role) == Role.SALES:
        stmt = stmt.join(Customer, Project.customer_id == Customer.id).where(
            Customer.sales_pic_id == _user.id
        )
    if completed is False:
        stmt = stmt.where(Project.status.not_in(("delivered", "paid", "closed")))
    if stage:
        stmt = stmt.where(WorkOrder.stage == stage)
    if project_id:
        stmt = stmt.where(WorkOrder.project_id == project_id)
    if completed is True:
        stmt = stmt.where(WorkOrder.completed_at.is_not(None))
    elif completed is False:
        stmt = stmt.where(WorkOrder.completed_at.is_(None))
    rows = (await db.scalars(stmt)).all()

    # Batch-load project + customer info for the table view.
    project_ids = {w.project_id for w in rows if w.project_id}
    projects: dict[UUID, Project] = {}
    if project_ids:
        for p in (await db.scalars(
            select(Project).where(Project.id.in_(project_ids))
        )).all():
            projects[p.id] = p
    _show_customer = _can_see_project_customer(_user)
    customer_ids = {p.customer_id for p in projects.values() if p.customer_id}
    customers: dict[UUID, Customer] = {}
    if customer_ids:
        for c in (await db.scalars(
            select(Customer).where(Customer.id.in_(customer_ids))
        )).all():
            customers[c.id] = c

    out = []
    for w in rows:
        proj = projects.get(w.project_id) if w.project_id else None
        cust = customers.get(proj.customer_id) if proj else None
        out.append({
            "id": str(w.id),
            "code": w.code,
            "stage": w.stage,
            "notes": w.notes,
            "started_at": w.started_at,
            "completed_at": w.completed_at,
            "created_at": w.created_at,
            "project_id": str(w.project_id) if w.project_id else None,
            "project_code": proj.code if proj else None,
            "project_status": proj.status if proj else None,
            "project_target_delivery": proj.target_delivery if proj else None,
            # Purchasing stays customer-blind here like everywhere else —
            # this list was the one surface still leaking the company name.
            "customer_id": str(cust.id) if (cust and _show_customer) else None,
            "customer_name": (cust.company_name if (cust and _show_customer)
                              else (f"Order {proj.code}" if proj else None)),
        })
    return out


class DeliveryIn(BaseModel):
    number: str
    split_index: int = 1
    courier: str | None = None
    tracking_no: str | None = None


@router.post("/projects/{project_id}/delivery", status_code=201)
async def create_delivery(project_id: UUID, payload: DeliveryIn,
                          db: AsyncSession = Depends(get_db),
                          _user: User = Depends(get_current_user)):
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if await db.scalar(select(DeliveryOrder).where(DeliveryOrder.number == payload.number)):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"'{payload.number}' is already used by another delivery order")
    # The older endpoint: it used to create a bare sheet with no approval
    # request. It goes through the same path as every other delivery order
    # now, but still without lines — it names a sheet, not a shipment, and
    # copying the whole order onto it would take the whole order off the
    # shelf. The lines are typed in with an edit, which moves the stock.
    d = await _raise_delivery_order(
        db, p, user=_user, courier=payload.courier, tracking_no=payload.tracking_no,
        number=payload.number, split_index=payload.split_index, items=[])
    return {"id": str(d.id), "number": d.number}


class DeliveryEdit(BaseModel):
    number: str | None = None
    split_index: int | None = None
    courier: str | None = None
    tracking_no: str | None = None
    # What is on the truck, and where it is going — both printed, so both
    # correctable while the sheet is still unapproved. A DO raised before the
    # lines were copied automatically has none at all, and this is how it
    # gets them.
    items: list[DeliveryLineIn] | None = None
    remarks: str | None = None
    ship_to: str | None = None
    attention: str | None = None
    packages: list[DeliveryPackageIn] | None = None


# Who may correct or withdraw a delivery order. Admin issue them, and the
# director/manager oversee the desk that does.
_DO_DESK = {Role.ADMIN, Role.DIRECTOR, Role.MANAGER}


def _do_settled(d: DeliveryOrder) -> str | None:
    """Why this DO can no longer be touched, if it can't.

    A delivery order stops being ours to change the moment somebody has
    signed off on it: the director approved it for issue, the director
    verified the shipping proof, or the goods are marked delivered. Before
    any of that it is a piece of paper issued a minute ago, and a duplicate
    or a typo in the courier's name should not need a director to unpick.

    Approval is the important one now that the sheet is generated from this
    row: once it is approved the printed document exists, a driver may
    already be carrying it, and the row it was printed from has to keep
    saying what the paper says.
    """
    if d.status == "delivered":
        return ("This delivery is already marked delivered — the goods have "
                "gone out under this document.")
    if d.verified_at:
        return ("Finance has already verified the shipping proof on "
                "this delivery order. Upload new proof if the shipment "
                "changed; that withdraws the verification.")
    if d.approved_at:
        return ("This delivery order has been approved and its sheet issued "
                "— the printed copy has to keep saying what this one says. "
                "Withdraw the approval first if it really has to change.")
    return None


# Who may open a delivery order's own screen. The desk that raises them, the
# people who release them, and finance — who bills against them.
_DO_READERS = _DO_DESK | {Role.DIRECTOR, Role.MANAGER, Role.FINANCE}


@router.get("/deliveries/{do_id}")
async def delivery_order_detail(do_id: UUID,
                                db: AsyncSession = Depends(get_db),
                                user: User = Depends(get_current_user)):
    """One delivery order, on its own, the way a quotation or a PO has one.

    A delivery order used to exist only as a row in a table on the project
    page: five columns, an edit that swapped four of them for inputs, and no
    way to see the lines it carries at all. It is a document — it has a
    number, a date, a customer, lines, a destination and a signature — so it
    gets a document's screen, with the same header, the same actions and the
    same edit as the two documents either side of it in the flow.
    """
    if Role(user.role) not in _DO_READERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Delivery orders belong to the admin desk, "
                            "finance and management.")
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery order not found")
    p = await db.get(Project, d.project_id) if d.project_id else None
    cust = await db.get(Customer, p.customer_id) if (p and p.customer_id) else None

    po_number = p.po_number if p else None
    if p:
        from app.models.customer_po import CustomerPO
        cpo = (await db.scalars(
            select(CustomerPO).where(CustomerPO.project_id == p.id)
            .order_by(CustomerPO.created_at.desc()).limit(1)
        )).first()
        if cpo:
            po_number = cpo.number

    names: dict[UUID, str] = {}
    ids = {x for x in (d.approved_by, d.verified_by) if x}
    if ids:
        for u in (await db.scalars(select(User).where(User.id.in_(ids)))).all():
            names[u.id] = u.full_name

    files = [{
        "id": str(a.id), "filename": a.filename, "content_type": a.content_type,
        "size": a.size,
        "kind": (a.description or "").strip("[]").split("]")[0] or None,
        "download_url": f"/api/v1/attachments/{a.id}/download",
    } for a in (await db.scalars(
        select(Attachment).where(Attachment.owner_type == "delivery_order",
                                 Attachment.owner_id == d.id)
        .order_by(Attachment.created_at.asc())
    )).all()]

    role = Role(user.role)
    locked = _do_settled(d)
    approval = (await _do_approval_state(db, [d.id])).get(d.id)
    return {
        "id": str(d.id), "number": d.number, "split_index": d.split_index,
        "courier": d.courier, "tracking_no": d.tracking_no,
        "status": d.status, "items": list(d.items or []), "remarks": d.remarks,
        "attention": d.attention,
        "packages": list(d.packages or []),
        "created_at": d.created_at,
        "delivered_at": d.delivered_at,
        "approved_at": d.approved_at,
        "approved_by": str(d.approved_by) if d.approved_by else None,
        "approved_by_name": names.get(d.approved_by) if d.approved_by else None,
        "verified_at": d.verified_at,
        "verified_by": str(d.verified_by) if d.verified_by else None,
        "verified_by_name": names.get(d.verified_by) if d.verified_by else None,
        "project_id": str(d.project_id) if d.project_id else None,
        "project_code": p.code if p else None,
        "project_status": p.status if p else None,
        "customer_id": str(cust.id) if cust else None,
        "customer_name": cust.company_name if cust else None,
        # The address picked for this shipment, else the customer's site.
        "ship_to": d.ship_to or ((cust.delivery_address or None) if cust else None),
        "address_options": await _address_options(db, p) if p else [],
        "po_number": po_number,
        "files": files,
        # Where it stands with the director, and — when it came back — why.
        "approval": approval,
        # What this person may do with it, decided once here rather than
        # re-derived from the role in the page.
        "may": {
            "edit": role in _DO_DESK and not locked,
            "delete": role in _DO_DESK and not locked,
            "approve": role in _DO_APPROVERS and not d.approved_at
                       and d.status != "delivered",
            "unapprove": (role in _DO_APPROVERS and bool(d.approved_at)
                          and not d.verified_at and d.status != "delivered"),
            "upload_proof": role in (_DO_DESK | {Role.FINANCE}),
            # Sending it back is the other half of the decision — approve or
            # reject — and it only existed in the inbox. It belongs to
            # whoever holds the decision, which is finance, and it belongs on
            # the document they are reading rather than in a list of rows.
            "send_back": (role is Role.FINANCE and not d.approved_at
                          and (approval or {}).get("status") == "pending"),
        },
        "locked_because": locked,
    }


@router.patch("/deliveries/{do_id}")
async def update_delivery(do_id: UUID, payload: DeliveryEdit,
                          db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)):
    """Correct a delivery order before anyone has signed off on it."""
    if Role(user.role) not in _DO_DESK:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only the admin desk or management can edit a "
                            "delivery order.")
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery order not found")
    if (why := _do_settled(d)):
        raise HTTPException(status.HTTP_409_CONFLICT, why)

    data = payload.model_dump(exclude_unset=True)
    if "number" in data:
        new_num = (data["number"] or "").strip()
        if not new_num:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "The DO number can't be empty")
        if new_num != d.number:
            clash = await db.scalar(select(DeliveryOrder).where(
                DeliveryOrder.number == new_num, DeliveryOrder.id != d.id))
            if clash:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"'{new_num}' is already used by another delivery order")
            # Stock movements name the sheet by number; they follow the
            # rename, or withdrawing it later could not find what to put back.
            from sqlalchemy import update as _upd
            from app.models.inventory import InventoryMovement
            await db.execute(_upd(InventoryMovement)
                             .where(InventoryMovement.reference == d.number)
                             .values(reference=new_num))
            d.number = new_num
    if "split_index" in data and data["split_index"] is not None:
        if int(data["split_index"]) < 1:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "The split number starts at 1")
        d.split_index = int(data["split_index"])
    if "courier" in data:
        d.courier = (data["courier"] or "").strip() or None
    if "tracking_no" in data:
        d.tracking_no = (data["tracking_no"] or "").strip() or None
    if "remarks" in data:
        d.remarks = (data["remarks"] or "").strip() or None
    if "items" in data and data["items"] is not None:
        if not data["items"]:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "A delivery order needs at least one line")
        d.items = [{"description": i["description"],
                    "qty": float(i.get("qty") or 0),
                    "uom": (i.get("uom") or "EA"), "sku": i.get("sku")}
                   for i in data["items"]]
        # What left the shelf follows what the sheet now says: take the old
        # lines' movement back, and move the new ones.
        from app.services.item_codes import fill_item_codes
        from app.services.stock_sync import issue_delivery_order as _stock_out
        from app.services.stock_sync import reverse as _stock_reverse
        _p = await db.get(Project, d.project_id) if d.project_id else None
        d.items = await fill_item_codes(db, list(d.items), _p, by_position=False)
        await _stock_reverse(db, d.number, "do_out", user)
        await _stock_out(db, d, user)
    if "ship_to" in data:
        d.ship_to = (data["ship_to"] or "").strip() or None
    if "attention" in data:
        d.attention = (data["attention"] or "").strip() or None
    if "packages" in data and data["packages"] is not None:
        d.packages = _clean_packages(data["packages"])

    # A sheet the director sent back is corrected here, and correcting it is
    # how it asks again — otherwise a rejection would be a dead end with no
    # way back into the inbox. Idempotent: one pending request per document.
    p = await db.get(Project, d.project_id) if d.project_id else None
    await _file_do_approval(db, d, requester=user, project=p)
    from app.core.audit import record as audit_record
    await audit_record(db, actor=user, action="update", entity="delivery_order",
                       entity_id=d.id,
                       after={"number": d.number, "split_index": d.split_index,
                              "courier": d.courier, "tracking_no": d.tracking_no})
    await db.flush()
    return {"ok": True, "id": str(d.id), "number": d.number,
            "split_index": d.split_index, "courier": d.courier,
            "tracking_no": d.tracking_no}


# Who releases a delivery order for issue.
#
# Finance. Not the director, not a manager — finance.
#
# It used to be the director with a manager standing in, which split the two
# signatures on one shipment across two desks: the delivery order was the
# director's and the invoice beside it was finance's, so a small order waited
# on two people who never disagreed about it. The goods and the bill go out
# together and are signed off by the desk already reconciling one against the
# other.
#
# The director was kept as a backstop at first and then taken out deliberately:
# a backstop that is never the right person to ask is just a second answer to
# "whose job is this". The cost is real and worth knowing — with finance away,
# nothing here gets signed. The one door left open is the generic approvals
# inbox, where the director can still decide any pending request; that is a
# property of the approval system as a whole rather than a rule about
# shipments, and a queue nobody can clear is worse than this rule bent once.
_DO_APPROVERS = {Role.FINANCE}


async def _with_codes(db: AsyncSession, rows: list[dict], p) -> list[dict]:
    from app.services.item_codes import fill_item_codes
    return await fill_item_codes(db, rows, p)


@router.get("/deliveries/{do_id}/pdf")
async def delivery_order_pdf(do_id: UUID,
                             draft: bool = False,
                             db: AsyncSession = Depends(get_db),
                             user: User = Depends(get_current_user)):
    """The printable delivery order — generated, not uploaded.

    Only after the director has approved it. A delivery order is a document
    the customer signs and keeps, so handing one out before anybody released
    it would put a company document in a customer's hands that nobody agreed
    to send.

    `draft=1` is the exception, and the reason it is safe: it renders the
    same sheet with DRAFT struck across every page, for the person deciding
    whether to release it. Approving a document you cannot look at is not
    approving anything — the queue used to show a line of text and two
    buttons — and a page stamped DRAFT is not a document anybody can pass
    off as the real one.
    """
    if Role(user.role) not in (_DO_DESK | _DO_APPROVERS | {Role.FINANCE}):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Not yours to print.")
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery order not found")
    if not d.approved_at and not draft:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This delivery order hasn't been approved yet — finance "
            "releases it, and the sheet is generated from what they approved. "
            "Add ?draft=1 to see what is waiting to be released.",
        )
    # Once it is released the draft stamp would be a lie, so the flag only
    # means anything while the document is still unapproved.
    draft = bool(draft and not d.approved_at)
    p = await db.get(Project, d.project_id) if d.project_id else None
    cust = await db.get(Customer, p.customer_id) if (p and p.customer_id) else None

    po_number = p.po_number if p else None
    from app.models.customer_po import CustomerPO
    if p:
        cpo = (await db.scalars(
            select(CustomerPO).where(CustomerPO.project_id == p.id)
            .order_by(CustomerPO.created_at.desc()).limit(1)
        )).first()
        if cpo:
            po_number = cpo.number

    # "Prepared by" is whoever raised the sheet — not whoever approved it. A
    # delivery order approved by the director used to print the director as
    # its preparer. Rows from before `prepared_by` existed take the person who
    # filed its approval request, which is the same person.
    preparer_id = d.prepared_by
    if preparer_id is None:
        from app.models.approval import ApprovalRequest
        preparer_id = await db.scalar(
            select(ApprovalRequest.requested_by).where(
                ApprovalRequest.target_type == "delivery_order",
                ApprovalRequest.target_id == d.id,
            ).order_by(ApprovalRequest.created_at.asc()).limit(1))
    approver = await db.get(User, preparer_id or d.approved_by) \
        if (preparer_id or d.approved_by) else None
    from app.core.config import settings as _settings
    from app.services.delivery_order_pdf import build_delivery_order_pdf
    from app.services.signature import load_for as _load_signature
    pdf = build_delivery_order_pdf(
        number=d.number,
        do_date=(d.approved_at.date().strftime("%d %B %Y")
                 if d.approved_at else date.today().strftime("%d %B %Y")),
        customer_name=cust.company_name if cust else "—",
        customer_address=(d.ship_to or (cust.delivery_address if cust else None)
                          or (cust.company_address if cust else None) or ""),
        customer_phone=(cust.phone or None) if cust else None,
        customer_fax=None,
        attention=d.attention,
        packages=list(d.packages or []),
        return_note=_settings.COMPANY_DO_RETURN_NOTE,
        po_number=po_number,
        project_code=p.code if p else None,
        rows=await _with_codes(db, list(d.items or []), p),
        remarks=d.remarks,
        courier=d.courier, tracking_no=d.tracking_no,
        # An unreleased sheet carries nobody's name and nobody's signature —
        # that is the whole thing being decided. Printing the name of whoever
        # happens to be looking at the draft would put a person on a document
        # they have not signed.
        prepared_by=("" if draft
                     else (approver.full_name if approver else (user.full_name or ""))),
        preparer_signature=(None if draft
                            else await _load_signature(approver or user)),
        draft=draft,
    )
    from fastapi.responses import Response
    name = ("DRAFT-" if draft else "") + f"SuratJalan-{d.number}.pdf"
    return Response(
        content=pdf, media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )


@router.post("/deliveries/{do_id}/approve")
async def approve_delivery(do_id: UUID,
                           db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_user)):
    """Release a delivery order — after which its sheet can be printed.

    This is not the same act as verifying the proof that comes back: this
    one says "yes, send the goods out under this document", and the sheet
    the driver carries is generated from the row at that moment.
    """
    if Role(user.role) not in _DO_APPROVERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Releasing a delivery order is finance's.")
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery order not found")
    if d.approved_at:
        return {"ok": True, "already": True, "approved_at": d.approved_at}
    if not (d.items or []):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This delivery order has no lines — there is nothing for the "
            "customer to sign for. Add what is being delivered first.",
        )
    d.approved_by = user.id
    d.approved_at = datetime.now(UTC)
    # Whoever signs first wins: the inbox must stop asking for a signature
    # that has already been given here.
    await _settle_do_approval(db, d.id, approve=True, decider=user)
    from app.core.audit import record as audit_record
    await audit_record(db, actor=user, action="approve", entity="delivery_order",
                       entity_id=d.id, after={"number": d.number})
    await db.flush()
    return {"ok": True, "approved_at": d.approved_at,
            "approved_by": str(d.approved_by)}


@router.post("/deliveries/{do_id}/unapprove")
async def unapprove_delivery(do_id: UUID,
                             db: AsyncSession = Depends(get_db),
                             user: User = Depends(get_current_user)):
    """Withdraw the approval, so a wrong sheet can be corrected and reissued.

    Refused once the proof is verified or the goods are delivered: by then
    the document has done its job and the customer has a signed copy.
    """
    if Role(user.role) not in _DO_APPROVERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Withdrawing a delivery order's approval is "
                            "finance's.")
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery order not found")
    if d.status == "delivered" or d.verified_at:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This shipment has already gone out and been signed for — its "
            "delivery order can't be pulled back now.",
        )
    d.approved_by = None
    d.approved_at = None
    # It needs releasing again, so it goes back in front of finance
    # rather than sitting on the project page hoping to be noticed.
    p = await db.get(Project, d.project_id) if d.project_id else None
    await _file_do_approval(db, d, requester=user, project=p)
    from app.core.audit import record as audit_record
    await audit_record(db, actor=user, action="unapprove",
                       entity="delivery_order", entity_id=d.id,
                       after={"number": d.number})
    await db.flush()
    return {"ok": True, "approved_at": None}


@router.delete("/deliveries/{do_id}", status_code=204)
async def delete_delivery(do_id: UUID,
                          db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)):
    """Withdraw a delivery order nobody has signed off on.

    Issuing the invoice raises a DO alongside it, so pressing that button
    twice leaves a duplicate shipment on the project — one that would go on
    asking for proof and blocking the project from reading as delivered.
    """
    if Role(user.role) not in _DO_DESK:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only the admin desk or management can delete a "
                            "delivery order.")
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery order not found")
    if (why := _do_settled(d)):
        raise HTTPException(status.HTTP_409_CONFLICT, why)

    before = {"number": d.number, "project_id": str(d.project_id),
              "split_index": d.split_index, "status": d.status}
    # The proof rows go with it. Blobs stay on disk — the /attachments
    # endpoint is what clears those, same as deleting an invoice.
    for a in (await db.scalars(
        select(Attachment).where(Attachment.owner_type == "delivery_order",
                                 Attachment.owner_id == do_id)
    )).all():
        await db.delete(a)
    # The goods never went, so put them back — exactly what this sheet took,
    # written down as its own movement rather than as a silent correction.
    from app.services.stock_sync import reverse as _stock_reverse
    await _stock_reverse(db, d.number, "do_out", user)
    # Nothing left to decide: the request goes with the document rather than
    # sitting in the director's inbox pointing at a row that isn't there.
    await _settle_do_approval(db, d.id, approve=False, drop=True)
    # The conversation about it goes too — a thread whose document is gone
    # is unreachable, and the purge would leave it orphaned.
    from app.models.comment import EntityComment
    for cm in (await db.scalars(
        select(EntityComment).where(EntityComment.owner_type == "delivery_order",
                                    EntityComment.owner_id == do_id)
    )).all():
        await db.delete(cm)
    await db.delete(d)
    await db.flush()
    from app.core.audit import record as audit_record
    await audit_record(db, actor=user, action="delete", entity="delivery_order",
                       entity_id=do_id, before=before)
    return None


@router.patch("/deliveries/{do_id}/delivered")
async def mark_delivered(do_id: UUID,
                         db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_user)):
    """Mark a DO delivered. Requires finance to have verified the shipping
    proof first — finance's own click verifies + marks in one step.

    Every sign-off on a delivery order is finance's: releasing the sheet,
    verifying the proof that comes back, and closing it out. The director
    used to verify the proof; that step moved to finance with the rest.
    """
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    is_finance = Role(user.role) in _DO_APPROVERS
    if not d.verified_at and not is_finance:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Finance must verify the shipping proof first.",
        )
    if not d.verified_at and is_finance:
        d.verified_by = user.id
        d.verified_at = datetime.now(UTC)
    d.status = "delivered"
    d.delivered_at = datetime.now(UTC)
    await db.flush()

    # When every delivery order on the project is delivered, nudge the project
    # forward one stage (advance is forward-only to the milestone the event represents, so a project at
    # 'invoiced' → 'delivered', while 'qc' or earlier would walk one step only).
    if d.project_id:
        remaining = await db.scalar(
            select(func.count(DeliveryOrder.id)).where(
                DeliveryOrder.project_id == d.project_id,
                DeliveryOrder.status != "delivered",
            )
        ) or 0
        if remaining == 0:
            project = await db.get(Project, d.project_id)
            if project:
                from app.services.project_stage import settle_delivery_and_invoice
                await settle_delivery_and_invoice(db, project)
    return {"ok": True, "delivered_at": d.delivered_at,
            "verified_at": d.verified_at}


@router.post("/deliveries/{do_id}/proof")
async def upload_delivery_proof(
    do_id: UUID,
    courier: str | None = Form(None),
    tracking_no: str | None = Form(None),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Admin uploads the shipping/delivery proof (POD, courier slip, …) so
    finance can verify it. Optional courier + tracking number fields update
    the DO at the same time. Clears any prior verification so finance has to
    re-confirm the new proof."""
    if Role(user.role) not in _ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin only")
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery order not found")

    await _save_attachment(db, file=file, owner_type="delivery_order",
                           owner_id=d.id, user=user, label="proof")
    if courier is not None:
        d.courier = courier or None
    if tracking_no is not None:
        d.tracking_no = tracking_no or None
    # New proof → invalidate any prior verification.
    d.verified_by = None
    d.verified_at = None
    await db.flush()
    return {"ok": True, "id": str(d.id),
            "courier": d.courier, "tracking_no": d.tracking_no}


@router.post("/deliveries/{do_id}/verify")
async def verify_delivery(
    do_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Finance verifies the uploaded shipping proof. After this, anyone who
    may can Mark delivered (or finance does both in one click).

    Finance's alone, like releasing the sheet: the director, manager and
    admin used to verify, and the "needs director verification" wait was the
    one delivery-order step finance could not close themselves."""
    if Role(user.role) not in _DO_APPROVERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Verifying the delivery proof is finance's.")
    d = await db.get(DeliveryOrder, do_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    d.verified_by = user.id
    d.verified_at = datetime.now(UTC)
    await db.flush()
    return {"ok": True, "verified_at": d.verified_at}


@router.get("/projects/{project_id}/timeline")
async def project_timeline(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    p = await db.get(Project, project_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    # Stages in chronological order; "completed" if act date is set.
    stages = [
        {
            "key": "ship_from_origin",
            "label": "Shipped from origin" + (f" ({p.origin_location})" if p.origin_location else ""),
            "est": p.est_ship_from_origin,
            "actual": p.act_ship_from_origin,
        },
        {
            "key": "arrive_our_warehouse",
            "label": "Arrived at our warehouse",
            "est": p.est_arrive_our_warehouse,
            "actual": p.act_arrive_our_warehouse,
        },
        {
            "key": "arrive_customer",
            "label": "Arrived at customer's warehouse",
            "est": p.est_arrive_customer,
            "actual": p.act_arrive_customer,
        },
    ]
    # Mark the current stage as the first one without an actual date
    current_idx = next((i for i, s in enumerate(stages) if not s["actual"]), len(stages))
    for i, s in enumerate(stages):
        s["status"] = (
            "completed" if s["actual"]
            else "current" if i == current_idx
            else "future"
        )
    return {
        "project_id": str(p.id),
        "code": p.code,
        "is_import": bool(p.is_import),
        "origin_location": p.origin_location,
        "target_delivery": p.target_delivery,
        "actual_delivery": p.actual_delivery,
        "stages": stages,
    }
