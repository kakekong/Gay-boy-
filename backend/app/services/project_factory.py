"""Where a project comes from.

**A job starts when the deal is Won.** That is the moment the customer has
said yes and put their order behind it — Won cannot be clicked without their
PO on file — so it is the moment the work becomes real and everyone
downstream needs somewhere to hang drawings, purchase orders and dates. It
used to wait for the director to approve the customer PO as well, which put
a second signature between "we won this" and "we can start", and left sales
looking at a won deal with no project against it.

**An approved customer PO starts one too**, when Won has not already — see
`customer_pos._spawn_project`. Won and the PO's approval are two doors onto
the same room, and whichever is reached first opens it; the other then
attaches to the job that exists. Requiring both, in order, left an approved
order with no project and no visible way to get one.

They are not equivalent, though, and only one of them is about money: Won
posts revenue, and approving an order does not.

One exception, and it is deliberate: a **down-payment order** keeps its
gate. The whole point of a DP is that we do not start until the deposit
arrives, so for those the project appears when finance records the money
landing — see `customer_pos.confirm_dp_received`.

**A director can also mint one by hand** —
`POST /customer-pos/{id}/create-project` — for the orders that fall outside
all of it: a PO approved before this rule existed, or a job that has to start
against paperwork the pipeline does not model.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.orchestrator import emit
from app.models.customer_po import CustomerPO
from app.models.operation import Project
from app.models.quotation import Quotation
from app.models.user import User


async def project_for_quotation(db: AsyncSession, quotation_id) -> Project | None:
    """The live project already raised against this quotation, if any."""
    if not quotation_id:
        return None
    return await db.scalar(
        select(Project).where(
            Project.quotation_id == quotation_id,
            Project.is_deleted.is_(False),
        ).order_by(Project.created_at.asc()).limit(1)
    )


async def project_for_po(db: AsyncSession, po: CustomerPO) -> Project | None:
    """The project this customer PO belongs to.

    Its own, once it has one. Otherwise a project already raised for its
    quotation that no other PO holds — made at Won before this PO was
    approved. A quotation ordered in batches gets a project per batch, so a
    project another PO already holds is not this one's."""
    if po.project_id:
        p = await db.get(Project, po.project_id)
        if p is not None and not p.is_deleted:
            return p
    if not po.quotation_id:
        return None
    candidates = (await db.scalars(
        select(Project).where(Project.quotation_id == po.quotation_id,
                              Project.is_deleted.is_(False))
        .order_by(Project.created_at.asc()))).all()
    for p in candidates:
        held = await db.scalar(select(CustomerPO.id).where(
            CustomerPO.project_id == p.id, CustomerPO.id != po.id,
            CustomerPO.status.notin_(("rejected", "cancelled"))).limit(1))
        if held is None:
            return p
    return None


async def _backing_po(db: AsyncSession, quotation_id) -> CustomerPO | None:
    """The customer's order behind this quotation.

    The earliest one still standing: that is the order the Won was called on.
    A later PO against the same quote is an addition to a job that already
    exists, not a second job.
    """
    if not quotation_id:
        return None
    return await db.scalar(
        select(CustomerPO).where(
            CustomerPO.quotation_id == quotation_id,
            CustomerPO.status.notin_(("rejected", "cancelled")),
        ).order_by(CustomerPO.created_at.asc()).limit(1)
    )


async def create_project(
    db: AsyncSession, *, user: User, customer_id, quotation_id=None,
    price_request_id=None, po: CustomerPO | None = None,
) -> Project:
    """Mint a project. Callers decide *when*; this decides what it looks like.

    No work order is created here. Purchasing raises the receiving order by
    confirming the delivery date (`operation.confirm_delivery`), which is the
    step that actually knows when goods turn up.
    """
    from app.services.numbering import next_project_code

    project = Project(
        code=await next_project_code(db),
        customer_id=customer_id,
        quotation_id=quotation_id,
        price_request_id=price_request_id,
        po_number=po.number if po else None,
        po_date=po.po_date if po else None,
        po_value=po.total if po else None,
        status="new",
        created_by=user.id, updated_by=user.id,
    )
    db.add(project)
    await db.flush()
    await _announce(db, project, user, po)
    return project


async def _announce(db: AsyncSession, project: Project, user: User,
                    po: CustomerPO | None) -> None:
    """Tell the people a new job starts work for — on their phones, now.

    The director hears which customer and how much. Purchasing hears that
    there is a job to source and which price request it came from — never the
    customer, the same wall as everywhere else on their side. The bell rows
    (`notifications.py`, `project-dir:` and `project-new:`) use the same ids,
    so the 15-minute sweeper does not send these twice. Whoever opened the
    project is left out: they know.
    """
    from app.models.crm import Customer
    from app.models.price_request import PriceRequest
    from app.services.role_push import after_commit, push_to_role

    cust = await db.get(Customer, project.customer_id) if project.customer_id else None
    pr = await db.get(PriceRequest, project.price_request_id) if project.price_request_id else None
    value = float(project.po_value or 0)
    money = f" · Rp {value:,.0f}".replace(",", ".") if value else ""
    url = f"/projects/{project.id}"
    code, actor = project.code, user.id
    dir_title = f"New project {code}" + (f" — {cust.company_name}" if cust else "")
    dir_body = ((f"From customer PO {po.number}" if po else "New job") + money)
    pur_body = ("Nothing ordered against it yet"
                + (f" · from price request {pr.number}" if pr else ""))
    pur_title = f"New job to source: {code}"
    # Every line already held on our shelf for the request: nothing to
    # source — the job only needs a date and picking.
    if pr is not None:
        from app.services.stock_use import from_stock_for_pr
        held = await from_stock_for_pr(db, pr.id)
        lines = [it for it in (pr.items or []) if isinstance(it, dict)
                 and it.get("line_no") is not None and float(it.get("qty") or 0) > 0]
        if lines and all(held.get(int(it["line_no"]), 0.0) + 1e-9 >= float(it["qty"]) for it in lines):
            pur_title = f"New job from stock: {code}"
            pur_body = f"Everything is held on our shelf · from price request {pr.number}"
    after_commit(db, lambda: push_to_role(
        "director", title=dir_title, body=dir_body, url=url,
        item_id=f"project-dir:{project.id}", exclude_user_id=actor))
    after_commit(db, lambda: push_to_role(
        "purchasing", title=pur_title, body=pur_body, url=url,
        item_id=f"project-new:{project.id}", exclude_user_id=actor))


async def ensure_project_for_quotation(
    db: AsyncSession, q: Quotation, user: User
) -> Project | None:
    """The project for a Won quotation, created if this is the first ask.

    Returns None when the job is a down-payment order — those wait for the
    deposit — or when there is no customer order behind the quotation at all,
    which `mark_won` refuses anyway but this must not assume.
    """
    # One project per customer PO: a quotation ordered in batches is several
    # jobs. Each standing PO without one gets its own (down payments wait for
    # their deposit). Returns the first.
    pos = (await db.scalars(
        select(CustomerPO).where(
            CustomerPO.quotation_id == q.id,
            CustomerPO.status.notin_(("rejected", "cancelled")),
        ).order_by(CustomerPO.created_at.asc()))).all()
    if not pos:
        return await project_for_quotation(db, q.id)
    first = None
    for po in pos:
        project = await project_for_po(db, po)
        if project is None:
            if po.is_downpayment:
                # The deposit gate owns this one. Starting the job here would
                # be the exact thing a down-payment exists to prevent.
                continue
            project = await create_project(
                db, user=user, customer_id=q.customer_id, quotation_id=q.id,
                price_request_id=q.price_request_id, po=po,
            )
            await emit(db, "quotation.won", {
                "quotation_id": str(q.id), "project_id": str(project.id),
            })
        if po.project_id is None:
            po.project_id = project.id
        # Stock purchasing held on the request moves onto the job.
        from app.services.stock_use import adopt_pr_holds
        await adopt_pr_holds(db, project)
        first = first or project
    return first
