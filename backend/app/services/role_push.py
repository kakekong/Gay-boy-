"""Push a phone notification the moment a hand-off happens.

The background sweeper turns bell items into phone notifications, but only on
its next tick and only in working hours, so an alert could arrive at once or
several minutes later depending on when in the cycle it happened. For the
hand-offs that start somebody's work, that is too slow and too uneven. These
send the push as the event happens, and record it under the bell item's own id
so the sweeper does not send the same thing again later.

Two ways in:

* `after_commit(db, ...)` + `push_to_role(...)` — called by the code that
  makes the event (a new job, a new price request).
* The save hooks at the bottom — they watch what the database writes, so a
  hand-off made from any screen or service is announced without each of those
  places having to remember to. They fire only after the transaction commits:
  a push for something that then rolls back would announce nothing.

  - an approval request filed      → the role it is addressed to
  - an approval request rejected   → the person who asked
  - an invoice waiting for finance → finance
  - a signed DO / shipping proof   → finance, to verify it
  - a commission claim approved    → finance, to pay it
  - a job passing QC               → admin, to raise its delivery order
"""
import asyncio
import logging

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)


def after_commit(db, make_coro) -> None:
    """Run `make_coro()` (a push) once this session's transaction commits.

    A push sent before the commit could announce something that then rolls
    back — a project that never existed. Sent after, it can't.
    """
    from app.services.webpush import fire_and_forget

    def _fire(_session):
        try:
            fire_and_forget(make_coro())
        except Exception as e:                    # no running loop, etc.
            log.warning("after-commit push not scheduled: %s", e)

    event.listen(db.sync_session, "after_commit", _fire, once=True)


async def _deliver(db, uids, *, title: str, body: str, url: str,
                   item_id: str, tag: str | None = None) -> int:
    """Send to every device of `uids` and record the item as delivered to
    them, so the sweeper skips it. Returns the number of devices reached."""
    from app.models.push import PushDelivered, PushSubscription
    from app.services.webpush import _send_one, get_or_create_vapid

    uids = list(uids)
    if not uids:
        return 0
    subs = (await db.scalars(
        select(PushSubscription).where(PushSubscription.user_id.in_(uids))
    )).all()
    if not subs:
        return 0
    already = {r[0] for r in (await db.execute(
        select(PushDelivered.user_id).where(PushDelivered.item_id == item_id)
    )).all()}
    subs = [s for s in subs if s.user_id not in already]   # never the same alert twice
    if not subs:
        return 0
    kp = await get_or_create_vapid(db)
    payload = {"title": title, "body": body, "url": url, "tag": tag or item_id}
    sent = 0
    for sub in subs:
        res = await asyncio.to_thread(_send_one, sub, payload, kp.private_pem)
        if res["dead"]:
            await db.delete(sub)
        elif res.get("ok"):
            sent += 1
    for uid in {s.user_id for s in subs}:
        db.add(PushDelivered(user_id=uid, item_id=item_id))
    await db.commit()
    return sent


async def push_to_role(role: str, *, title: str, body: str, url: str,
                       item_id: str, tag: str | None = None,
                       exclude_user_id=None) -> None:
    """Fire-and-forget: every active `role` user with notifications on —
    except `exclude_user_id`, the person who caused it (they know)."""
    from app.core.db import SessionLocal
    from app.models.user import User

    try:
        async with SessionLocal() as db:
            uids = [r[0] for r in (await db.execute(
                select(User.id).where(User.role == role, User.is_active.is_(True))
            )).all() if r[0] != exclude_user_id]
            await _deliver(db, uids, title=title, body=body, url=url, item_id=item_id, tag=tag)
    except Exception as e:                                    # never break the caller
        log.warning("role push to %s failed (%s): %s", role, item_id, e)


# ─── Save hooks ──────────────────────────────────────────────────────────────

def _rp(n) -> str:
    return "Rp " + f"{float(n or 0):,.0f}".replace(",", ".")


async def _announce(kind: str, ident, extra: dict) -> None:
    """Build and send one hand-off's push in a session of its own. The text
    is read from the database as committed, so it describes what is there."""
    from app.core.db import SessionLocal
    from app.models.user import User

    try:
        async with SessionLocal() as db:
            msg = await _message(db, kind, ident, extra)
            if not msg:
                return
            role, uids, title, body, url, item_id = msg
            if role:
                uids = [r[0] for r in (await db.execute(
                    select(User.id).where(User.role == role, User.is_active.is_(True))
                )).all() if r[0] != extra.get("actor")]
            await _deliver(db, uids, title=title, body=body, url=url, item_id=item_id)
    except Exception as e:                                    # never break the caller
        log.warning("hand-off push %s %s failed: %s", kind, ident, e)


async def _message(db, kind: str, ident, extra: dict):
    """(role, user_ids, title, body, url, bell item id) for one hand-off, with
    the same id the bell uses for it — or None when it no longer applies."""
    from app.models.approval import ApprovalRequest
    from app.models.commission import CommissionClaim
    from app.models.crm import Customer
    from app.models.finance import Invoice
    from app.models.operation import DeliveryOrder, Project
    from app.models.user import User

    if kind == "approval":
        a = await db.get(ApprovalRequest, ident)
        if a is None or a.status != "pending":
            return None
        from app.api.v1.endpoints.notifications import _APPROVAL_LABEL
        label = _APPROVAL_LABEL.get(a.target_type, a.target_type.replace("_", " "))
        return (a.required_role, None, f"Approval needed: {label}", a.reason or "",
                "/approvals", f"approval:{a.id}")
    if kind == "rejected":
        a = await db.get(ApprovalRequest, ident)
        if a is None or a.status != "rejected" or not a.requested_by:
            return None
        from app.api.v1.endpoints.notifications import _target_link, _what
        reason = (a.decision_notes or "").strip()
        return (None, [a.requested_by], f"Your {_what(a.target_type)} request was rejected",
                f"Reason: {reason}" if reason else "Rejected (no reason given).",
                _target_link(a.target_type, a.target_id) or "/", f"approval-decided:{a.id}")
    if kind == "invoice":
        i = await db.get(Invoice, ident)
        if i is None or i.status != "pending_finance":
            return None
        c = await db.get(Customer, i.customer_id) if i.customer_id else None
        return ("finance", None, f"Invoice to approve: {i.number}",
                f"{c.company_name + ' · ' if c else ''}{_rp(i.total)}",
                f"/invoices/{i.id}", f"invoice-approve:{i.id}")
    if kind == "proof":
        d = await db.get(DeliveryOrder, ident)
        if d is None or d.verified_at is not None or d.status == "delivered":
            return None
        p = await db.get(Project, d.project_id)
        c = await db.get(Customer, p.customer_id) if p else None
        return ("finance", None, f"Signed DO to verify: {d.number}",
                f"{c.company_name + ' · ' if c else ''}{p.code if p else ''} · uploaded by admin",
                f"/deliveries/{d.id}", f"do-proof:{d.id}:{extra['attachment']}")
    if kind == "commission":
        cl = await db.get(CommissionClaim, ident)
        if cl is None or cl.status != "approved":
            return None
        rep = await db.get(User, cl.beneficiary_id)
        p = await db.get(Project, cl.project_id)
        return ("finance", None, f"Commission to pay: {_rp(cl.amount)}",
                f"{rep.full_name if rep else '—'} · {p.code if p else ''}",
                "/finance/commissions", f"commission-pay:{cl.id}")
    if kind == "qc":
        p = await db.get(Project, ident)
        if p is None or p.qc_decision != "pass" or p.status in ("delivered", "invoiced", "paid", "closed"):
            return None
        c = await db.get(Customer, p.customer_id)
        return ("admin", None, f"Ready to ship: {p.code}",
                f"{c.company_name + ' · ' if c else ''}QC passed: raise the delivery order",
                f"/projects/{p.id}", f"qc-ready:{p.id}")
    return None


def _changed_to(obj, attr: str, value) -> bool:
    """True when this flush set `attr` to `value` (it was something else)."""
    h = inspect(obj).attrs[attr].history
    return bool(h.added) and h.added[0] == value and (not h.deleted or h.deleted[0] != value)


@event.listens_for(Session, "after_flush")
def _queue_handoffs(session, _ctx) -> None:
    from app.models.approval import ApprovalRequest
    from app.models.attachment import Attachment
    from app.models.commission import CommissionClaim
    from app.models.finance import Invoice
    from app.models.operation import Project

    queued = session.info.setdefault("handoff_pushes", [])

    def q(kind, ident, **extra):
        if (kind, ident) not in [(k, i) for k, i, _ in queued]:
            queued.append((kind, ident, extra))

    for obj in session.new:
        if isinstance(obj, ApprovalRequest) and obj.status == "pending":
            q("approval", obj.id, actor=obj.requested_by)
        elif isinstance(obj, Invoice) and obj.status == "pending_finance":
            q("invoice", obj.id, actor=obj.issued_by)
        elif (isinstance(obj, Attachment) and obj.owner_type == "delivery_order"
              and obj.description == "[proof]"):
            q("proof", obj.owner_id, attachment=str(obj.id), actor=obj.uploaded_by)
    for obj in session.dirty:
        if isinstance(obj, ApprovalRequest) and _changed_to(obj, "status", "rejected"):
            q("rejected", obj.id)
        elif isinstance(obj, Invoice) and _changed_to(obj, "status", "pending_finance"):
            q("invoice", obj.id)
        elif isinstance(obj, CommissionClaim) and _changed_to(obj, "status", "approved"):
            q("commission", obj.id, actor=obj.decided_by)
        elif isinstance(obj, Project) and _changed_to(obj, "qc_decision", "pass"):
            q("qc", obj.id)


@event.listens_for(Session, "after_commit")
def _send_handoffs(session) -> None:
    queued = session.info.pop("handoff_pushes", None)
    if not queued:
        return
    from app.services.webpush import fire_and_forget
    for kind, ident, extra in queued:
        try:
            fire_and_forget(_announce(kind, ident, extra))
        except Exception as e:                    # no running loop (a script)
            log.warning("hand-off push %s not scheduled: %s", kind, e)


@event.listens_for(Session, "after_rollback")
def _drop_handoffs(session) -> None:
    session.info.pop("handoff_pushes", None)
