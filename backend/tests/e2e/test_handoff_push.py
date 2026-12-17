"""Hand-offs reach a phone the moment they happen, once.

* Filing an approval pushes to the role it is addressed to (not the person
  who filed it); rejecting it pushes to the person who asked.
* An invoice waiting for finance, a signed DO uploaded, a commission claim
  approved → finance; a job passing QC → admin.
* Nothing is pushed for a change that is rolled back.
* Each push carries the bell item's own id, the bell lists it, and the
  sweeper does not send it a second time.
"""
import asyncio, os, sys, uuid
from datetime import UTC, datetime
os.environ.update(DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:55432/transmisi_test",
    APP_ENV="dev", DEMO_SEED_PASSWORD="test-pass-123",
    STORAGE_LOCAL_DIR="/tmp/storage_test", JWT_SECRET="e2e-test-secret")
sys.path.insert(0, "/home/user/Gay-boy-/backend")
import logging; logging.disable(logging.INFO)
TAG = uuid.uuid4().hex[:5].upper()
PASS, FAIL = [], []
def check(n, c, d=""):
    (PASS if c else FAIL).append(n); print(("  PASS " if c else "  FAIL ")+n+(f"  [{d}]" if d and not c else ""))


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    import app.main  # noqa: F401 — loads the hand-off hooks as the app does
    import app.services.webpush as wp
    from app.core.approval import request_approval
    from app.core.db import SessionLocal
    from app.core.permissions import Role
    from app.models.approval import ApprovalRequest
    from app.models.attachment import Attachment
    from app.models.commission import CommissionClaim
    from app.models.crm import Customer
    from app.models.finance import Invoice
    from app.models.operation import DeliveryOrder, Project
    from app.models.push import PushDelivered, PushSubscription
    from app.models.user import User
    from app.api.v1.endpoints.notifications import list_notifications
    from sqlalchemy import delete, select

    sent = []        # (endpoint, payload)
    wp._send_one = lambda sub, payload, pem: (sent.append((sub.endpoint, payload)) or
                                              {"ok": True, "dead": False, "detail": None})

    async def settle(n_before, want=1, wait=5.0):
        t = 0.0
        while len(sent) < n_before + want and t < wait:
            await asyncio.sleep(0.1); t += 0.1
        await asyncio.sleep(0.3)
        return sent[n_before:]

    async with SessionLocal() as db:
        await db.execute(delete(PushSubscription))
        users = {e: await db.scalar(select(User).where(User.email == f"{e}@demo.local"))
                 for e in ("director", "finance", "admin", "sales1")}
        for e, u in users.items():
            db.add(PushSubscription(user_id=u.id, endpoint=f"https://push.test/{e}", p256dh="p" * 20, auth="a" * 10))
        cu = Customer(company_name=f"PT HANDOFF {TAG}", industry="x", stage="won")
        db.add(cu); await db.flush()
        pj = Project(code=f"PRJ-HO-{TAG}", customer_id=cu.id, status="packaging", po_value=1)
        pj2 = Project(code=f"PRJ-HO2-{TAG}", customer_id=cu.id, status="qc", po_value=1)
        db.add_all([pj, pj2]); await db.flush()
        do = DeliveryOrder(project_id=pj.id, number=f"DO-HO-{TAG}", items=[], approved_at=datetime.now(UTC))
        cl = CommissionClaim(project_id=pj.id, beneficiary_id=users["sales1"].id, status="pending",
                             rate_pct=2, basis_amount=100_000_000, amount=2_000_000)
        db.add_all([do, cl]); await db.commit()
        ids = {"pj": pj.id, "pj2": pj2.id, "do": do.id, "cl": cl.id, "cu": cu.id}
    to = lambda rows, who: [p for e, p in rows if e.endswith("/" + who)]

    # 1. an approval filed by sales → the director, not sales
    n = len(sent)
    async with SessionLocal() as db:
        a = await request_approval(db, target_type="quotation_edit", target_id=uuid.uuid4(),
                                   requested_by=users["sales1"].id, required_role=Role.DIRECTOR,
                                   reason=f"Edit QT-{TAG}")
        await db.commit(); aid = a.id
    got = await settle(n)
    check("filing an approval pushes the director at once",
          any(p["title"].startswith("Approval needed") for p in to(got, "director")), got)
    check("…and not the person who filed it", not to(got, "sales1"))

    # 2. rejected → the requester
    n = len(sent)
    async with SessionLocal() as db:
        a = await db.get(ApprovalRequest, aid)
        a.status = "rejected"; a.decision_notes = "price too low"; a.decided_at = datetime.now(UTC)
        await db.commit()
    got = await settle(n)
    check("rejecting it pushes the person who asked, with the reason",
          any("rejected" in p["title"] and "price too low" in p["body"] for p in to(got, "sales1")), got)

    # 3. invoice waiting for finance
    n = len(sent)
    async with SessionLocal() as db:
        inv = Invoice(number=f"INV-HO-{TAG}", customer_id=ids["cu"], project_id=ids["pj"], type="final",
                      total=300_000_000, amount=300_000_000, status="pending_finance",
                      issued_by=users["admin"].id)
        db.add(inv); await db.commit(); iid = inv.id
    got = await settle(n)
    check("an invoice issued for approval pushes finance",
          any(p["title"] == f"Invoice to approve: INV-HO-{TAG}" for p in to(got, "finance")), got)
    check("…not the admin who issued it", not to(got, "admin"))

    # 4. signed DO uploaded
    n = len(sent)
    async with SessionLocal() as db:
        att = Attachment(owner_type="delivery_order", owner_id=ids["do"], filename="signed.pdf",
                         size=1, storage_path="x", description="[proof]", uploaded_by=users["admin"].id)
        db.add(att); await db.commit(); att_id = att.id
    got = await settle(n)
    check("uploading the signed DO pushes finance to verify it",
          any(p["title"] == f"Signed DO to verify: DO-HO-{TAG}" for p in to(got, "finance")), got)

    # 5. commission approved
    n = len(sent)
    async with SessionLocal() as db:
        c = await db.get(CommissionClaim, ids["cl"]); c.status = "approved"
        c.decided_by = users["director"].id; c.decided_at = datetime.now(UTC)
        await db.commit()
    got = await settle(n)
    check("an approved commission claim pushes finance to pay it",
          any(p["title"].startswith("Commission to pay") for p in to(got, "finance")), got)

    # 6. QC passed → admin
    n = len(sent)
    async with SessionLocal() as db:
        p2 = await db.get(Project, ids["pj2"]); p2.qc_decision = "pass"; p2.qc_passed_at = datetime.now(UTC)
        await db.commit()
    got = await settle(n)
    check("a job passing QC pushes admin to raise its delivery order",
          any(p["title"] == f"Ready to ship: PRJ-HO2-{TAG}" for p in to(got, "admin")), got)

    # 7. rolled back → nothing
    n = len(sent)
    async with SessionLocal() as db:
        db.add(Invoice(number=f"INV-HO-RB-{TAG}", customer_id=ids["cu"], type="single", total=1,
                       amount=1, status="pending_finance"))
        await db.flush(); await db.rollback()
    got = await settle(n, wait=1.5)
    check("nothing is pushed for a change that was rolled back", not got, got)

    # 8. the bell has each item under the same id, and the sweeper sends none again
    async with SessionLocal() as db:
        bell = {}
        for e in ("finance", "admin", "sales1", "director"):
            u = await db.get(User, users[e].id)
            bell[e] = {i["id"] for i in (await list_notifications(db=db, me=u))["items"]}
        want = {"finance": {f"invoice-approve:{iid}", f"do-proof:{ids['do']}:{att_id}", f"commission-pay:{ids['cl']}"},
                "admin": {f"qc-ready:{ids['pj2']}"}, "sales1": {f"approval-decided:{aid}"}}
        check("the bell lists each hand-off under the id its push used",
              all(w <= bell[e] for e, w in want.items()), {e: sorted(w - bell[e]) for e, w in want.items()})
        delivered = {(r[0], r[1]) for r in (await db.execute(select(PushDelivered.user_id, PushDelivered.item_id))).all()}
        check("each push is recorded as delivered",
              all((users[e].id, i) in delivered for e, w in want.items() for i in w))
        n = len(sent)
        await wp.sweep_once(db); await db.commit()
        again = [p["title"] for _, p in sent[n:]]
        ours = [t for t in again if TAG in t]
        check("the sweeper does not send any of them a second time", not ours, ours)
        await db.execute(delete(PushSubscription)); await db.commit()

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        sys.exit(1)

asyncio.run(main())
