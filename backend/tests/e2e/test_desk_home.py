"""Finance's money desk and admin's paperwork desk.

* Each document lands in the right list: an invoice waiting for finance, a
  delivery order to release, a signed copy to verify, a signed copy not yet
  back, a job ready to ship, a job ready to invoice, an approved invoice
  without its faktur pajak number, an open work order by stage.
* Every door and tile is the count or total of the rows its page lists, and
  the home page's short lists say how many rows they hold in all.
* Finance can't open admin's desk, admin can't open finance's, sales can't
  open either; the director can open both.
"""
import asyncio, os, sys, uuid
from datetime import UTC, date, datetime, timedelta
os.environ.update(DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:55432/transmisi_test",
    APP_ENV="dev", DEMO_SEED_PASSWORD="test-pass-123",
    STORAGE_LOCAL_DIR="/tmp/storage_test", JWT_SECRET="e2e-test-secret")
sys.path.insert(0, "/home/user/Gay-boy-/backend")
import httpx, logging; logging.disable(logging.INFO)
TAG = uuid.uuid4().hex[:5].upper()
PASS, FAIL = [], []
def check(n, c, d=""):
    (PASS if c else FAIL).append(n); print(("  PASS " if c else "  FAIL ")+n+(f"  [{d}]" if d and not c else ""))
def near(a, b): return abs(float(a) - float(b)) < 0.5


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    from app.main import app
    from app.core.db import SessionLocal
    from app.models.attachment import Attachment
    from app.models.crm import Customer
    from app.models.finance import Invoice, Payment
    from app.models.operation import DeliveryOrder, Project, WorkOrder

    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=120)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    fin, adm, dirc, s1 = (await login("finance@demo.local"), await login("admin@demo.local"),
                          await login("director@demo.local"), await login("sales1@demo.local"))

    now = datetime.now(UTC)
    today = date.today()
    async with SessionLocal() as db:
        cu = Customer(company_name=f"PT DESK {TAG}", industry="mining", stage="won")
        db.add(cu); await db.flush()
        def job(n, status, **kw):
            return Project(code=f"PRJ-DESK-{TAG}-{n}", customer_id=cu.id, status=status,
                           po_value=100_000_000 * n, **kw)
        ship = job(1, "packaging", qc_decision="pass", qc_passed_at=now - timedelta(days=2))
        sent = job(2, "packaging", qc_decision="pass", qc_passed_at=now - timedelta(days=9))
        raised = job(3, "packaging", qc_decision="pass", qc_passed_at=now - timedelta(days=1))
        proofed = job(4, "packaging", qc_decision="pass", qc_passed_at=now - timedelta(days=6))
        billed = job(5, "packaging", qc_decision="pass", qc_passed_at=now - timedelta(days=6))
        building = job(6, "qc")
        db.add_all([ship, sent, raised, proofed, billed, building]); await db.flush()
        def do(p, n, **kw):
            return DeliveryOrder(project_id=p.id, number=f"DO-DESK-{TAG}-{n}", items=[{"name": "Chain", "qty": 1}], **kw)
        do_sent = do(sent, 2, approved_at=now - timedelta(days=8))
        do_raised = do(raised, 3)
        do_proofed = do(proofed, 4, approved_at=now - timedelta(days=5))
        do_billed = do(billed, 5, approved_at=now - timedelta(days=5))
        db.add_all([do_sent, do_raised, do_proofed, do_billed]); await db.flush()
        db.add(Attachment(owner_type="delivery_order", owner_id=do_proofed.id, filename="signed.pdf",
                          size=10, storage_path="x/signed.pdf", description="[proof]"))
        # A final invoice takes job 5 off "ready to invoice"; job 2's rejected one doesn't.
        db.add(Invoice(number=f"INV-DESK-{TAG}-5", project_id=billed.id, customer_id=cu.id, type="final",
                       total=500_000_000, amount=500_000_000, status="pending_finance", issue_date=today))
        db.add(Invoice(number=f"INV-DESK-{TAG}-2R", project_id=sent.id, customer_id=cu.id, type="final",
                       total=200_000_000, amount=200_000_000, status="rejected", issue_date=today))
        late = Invoice(number=f"INV-DESK-{TAG}-L", customer_id=cu.id, type="single", total=100_000_000,
                       amount=100_000_000, status="issued", issue_date=today - timedelta(days=70),
                       due_date=today - timedelta(days=40))
        fp = Invoice(number=f"INV-DESK-{TAG}-F", customer_id=cu.id, type="single", total=10_000_000,
                     amount=10_000_000, status="approved", faktur_pajak_status="pending",
                     issue_date=today - timedelta(days=3), due_date=today + timedelta(days=27),
                     approved_at=now - timedelta(days=3))
        db.add_all([late, fp]); await db.flush()
        db.add(Payment(invoice_id=late.id, amount=30_000_000, paid_at=now))
        db.add_all([WorkOrder(project_id=building.id, code=f"WO-DESK-{TAG}-QC", stage="qc", started_at=now - timedelta(days=2)),
                    WorkOrder(project_id=building.id, code=f"WO-DESK-{TAG}-RCV", stage="receiving",
                              completed_at=now - timedelta(days=4))])
        await db.commit()
        P = {k: str(v.id) for k, v in dict(ship=ship, sent=sent, raised=raised, proofed=proofed, billed=billed).items()}
        D = {k: str(v.id) for k, v in dict(sent=do_sent, raised=do_raised, proofed=do_proofed).items()}
        I = {"late": str(late.id), "fp": str(fp.id)}

    # ── Finance ─────────────────────────────────────────────────────────────
    r = await c.get("/dashboard/finance/detail", headers=fin)
    check("the money desk's figures page loads", r.status_code == 200, r.text[:200])
    f = r.json()
    ids = lambda rows: {x["id"] for x in rows}
    num = lambda rows: {x["number"] for x in rows}
    check("an invoice waiting for finance is in 'to approve'", f"INV-DESK-{TAG}-5" in num(f["to_approve"]))
    check("a delivery order nobody released is in 'to release'", D["raised"] in ids(f["to_release"]))
    check("…a released one isn't", D["sent"] not in ids(f["to_release"]))
    check("a released DO with its signed copy uploaded is in 'to verify'", D["proofed"] in ids(f["to_verify"]))
    check("…one without the copy isn't", D["sent"] not in ids(f["to_verify"]))
    check("an approved invoice without its number is in 'faktur pajak'", I["fp"] in ids(f["faktur"]))
    lr = next((x for x in f["receivables"] if x["id"] == I["late"]), None)
    check("a part-paid invoice owes what's left", lr is not None and near(lr["outstanding"], 70_000_000), str(lr))
    check("…40 days late is in the 31-60 bucket and on the chase list",
          lr is not None and lr["bucket"] == "31-60" and I["late"] in ids(f["overdue"]))
    check("today's payment is in money collected", any(x["number"] == f"INV-DESK-{TAG}-L" for x in f["collected"]))

    dr, k = f["doors"], f["kpis"]
    check("every finance door counts the rows of its list",
          all(dr[x]["n"] == len(f[x]) for x in ("to_approve", "to_release", "to_verify", "dp", "commission", "faktur")))
    check("invoices-to-approve value is the total of its rows", near(dr["to_approve"]["value"], sum(x["total"] for x in f["to_approve"])))
    check("receivables tile is the total of its rows", near(k["receivables"], sum(x["outstanding"] for x in f["receivables"])))
    check("…and the age buckets add up to it", near(sum(f["aging"].values()), k["receivables"]))
    check("overdue tile is the total of its rows", near(k["overdue"], sum(x["outstanding"] for x in f["overdue"])))
    check("cash tile is the total of its accounts", near(k["cash"], sum(x["balance"] for x in f["cash"])))
    check("collected tile is the total of its payments", near(k["collected"], sum(x["amount"] for x in f["collected"])))
    check("owed-to-suppliers tile is the total of its POs", near(k["payables"], sum(x["outstanding"] for x in f["payables"])))

    h = (await c.get("/dashboard/finance", headers=fin, params={"limit": 1})).json()
    check("the money desk shows the same figures as its page", h["doors"] == dr and h["kpis"] == k)
    check("…and each short list says how many rows it holds in all",
          all(h[f"{x}_total"] == len(f[x]) and len(h[x]) <= 1 for x in ("to_approve", "overdue", "payables", "to_release", "to_verify")))

    # ── Admin ───────────────────────────────────────────────────────────────
    r = await c.get("/dashboard/admin/detail", headers=adm)
    check("the paperwork desk's figures page loads", r.status_code == 200, r.text[:200])
    a = r.json()
    check("QC passed with no delivery order is 'ready to ship'", P["ship"] in ids(a["to_ship"]))
    check("…a job with one isn't", P["sent"] not in ids(a["to_ship"]))
    check("a job on a delivery order with no invoice is 'ready to invoice'",
          {P["sent"], P["raised"], P["proofed"]} <= ids(a["to_invoice"]))
    check("…a final invoice takes it off; a rejected one doesn't",
          P["billed"] not in ids(a["to_invoice"]) and P["sent"] in ids(a["to_invoice"]))
    check("a released DO with no signed copy is 'not back'", D["sent"] in ids(a["proof_due"]))
    check("…one with the copy uploaded isn't", D["proofed"] not in ids(a["proof_due"]))
    wf = {x["id"]: x["kind"] for x in a["with_finance"]}
    check("waiting on finance holds the DO to release, the proof to verify and the invoice to approve",
          wf.get(D["raised"]) == "release" and wf.get(D["proofed"]) == "verify"
          and any(x["number"] == f"INV-DESK-{TAG}-5" and x["kind"] == "invoice" for x in a["with_finance"]))
    wos = {x["code"]: x["stage"] for x in a["work_orders"]}
    check("an open work order shows at its stage", wos.get(f"WO-DESK-{TAG}-QC") == "qc")
    check("…a completed one doesn't", f"WO-DESK-{TAG}-RCV" not in wos)

    ad, ak = a["doors"], a["kpis"]
    check("every admin door counts the rows of its list",
          all(ad[x]["n"] == len(a[x]) for x in ("to_ship", "to_invoice", "proof_due", "with_finance")))
    check("invoices-to-issue value is the total of its rows", near(ad["to_invoice"]["value"], sum(x["value"] for x in a["to_invoice"])))
    check("each stage column counts that stage's work orders, and they add up to the tile",
          all(b["n"] == sum(1 for w in a["work_orders"] if w["stage"] == b["stage"]) for b in a["board"])
          and sum(b["n"] for b in a["board"]) == ak["work_orders"] == len(a["work_orders"]))
    check("invoiced tile is the total of its rows", near(ak["invoiced"], sum(x["total"] for x in a["invoiced"])))
    check("delivered tile counts its rows", ak["delivered"] == len(a["delivered"]))
    h = (await c.get("/dashboard/admin", headers=adm, params={"limit": 1})).json()
    check("the paperwork desk shows the same figures as its page", h["doors"] == ad and h["kpis"] == ak)
    check("…and each short list says how many rows it holds in all",
          all(h[f"{x}_total"] == len(a[x]) and len(h[x]) <= 1 for x in ("to_ship", "to_invoice", "proof_due", "with_finance")))

    # ── Who may open which ──────────────────────────────────────────────────
    check("admin can't open the money desk", (await c.get("/dashboard/finance", headers=adm)).status_code == 403)
    check("finance can't open the paperwork desk", (await c.get("/dashboard/admin/detail", headers=fin)).status_code == 403)
    check("sales can open neither",
          (await c.get("/dashboard/finance/detail", headers=s1)).status_code == 403
          and (await c.get("/dashboard/admin", headers=s1)).status_code == 403)
    check("the director can open both",
          (await c.get("/dashboard/finance", headers=dirc)).status_code == 200
          and (await c.get("/dashboard/admin", headers=dirc)).status_code == 200)

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        sys.exit(1)

asyncio.run(main())
