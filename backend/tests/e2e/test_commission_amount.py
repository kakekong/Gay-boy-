"""Finance sets the commission amount — and has its own commission page.

A rep's claim came in at the wrong amount; finance refused it; and the rep
could only claim again at the same figure, because the amount is worked out
(basis × 2%) and nobody could change it.

* After refusing, finance sets the job's amount, with a reason. The rep's
  next claim is filed at it, and approving it keeps it.
* Finance can set the amount on any job before it is claimed, and a pending
  claim takes it at once. Approved and paid claims refuse it. Clearing it
  goes back to basis × rate.
* Finance can also approve at an amount of its own.
* The rep sees the amount finance set, and why, on the claim button.
* Finance's commission page lists every rep's jobs: state, the amount worked
  out, the amount set. Sales can't open it.
"""
import asyncio, os, sys, uuid
os.environ.update(DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:55432/transmisi_test",
    APP_ENV="dev", DEMO_SEED_PASSWORD="test-pass-123",
    STORAGE_LOCAL_DIR="/tmp/storage_test", JWT_SECRET="e2e-test-secret")
sys.path.insert(0, "/home/user/Gay-boy-/backend")
import httpx, logging; logging.disable(logging.INFO)
TAG = uuid.uuid4().hex[:6]
PASS, FAIL = [], []
def check(n, c, d=""):
    (PASS if c else FAIL).append(n); print(("  PASS " if c else "  FAIL ")+n+(f"  [{d}]" if d and not c else ""))
def J(r):
    try: return r.json()
    except Exception: return {"_": r.text[:200]}
def why(r):
    b = J(r)
    return str(b.get("detail") or (b.get("errors") or [{}])[0].get("message", "")) if isinstance(b, dict) else str(b)


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    from app.main import app
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=180)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    d, s1, fin, adm = [await login(f"{x}@demo.local") for x in ("director", "sales1", "finance", "admin")]
    sales_id = J(await c.get("/auth/me", headers=s1))["id"]

    async def paid_job(tag, unit=1_000_000, qty=10):
        cust = J(await c.post("/customers", headers=s1, json={"company_name": f"PT Komisi {tag}", "industry": "mining"}))["id"]
        pr = J(await c.post("/price-requests", headers=s1, json={"customer_id": cust,
            "items": [{"description": f"CHAIN {tag}", "qty": qty, "uom": "pcs"}]}))["id"]
        await c.post(f"/price-requests/{pr}/submit", headers=s1)
        await c.post(f"/price-requests/{pr}/price", headers=d, json={"items": [{"line_no": 1, "cost_price": unit // 2, "basis": "unit"}]})
        await c.post(f"/price-requests/{pr}/approve", headers=d, json={"items": [{"line_no": 1, "sell_price": unit, "basis": "unit"}]})
        q = J(await c.post(f"/quotations/from-price-request/{pr}", headers=s1))["id"]
        await c.post(f"/quotations/{q}/submit", headers=s1)
        await c.post(f"/quotations/{q}/approve", headers=d, json={"notes": ""})
        cpo = J(await c.post("/customer-pos", headers=s1, json={"customer_id": cust, "quotation_id": q,
            "number": f"PO-KA-{tag}", "items": [{"description": f"CHAIN {tag}", "qty": qty, "unit_price": unit}],
            "is_downpayment": False}))["id"]
        await c.post(f"/quotations/{q}/won", headers=d)
        proj = J(await c.post(f"/customer-pos/{cpo}/approve", headers=d, json={"notes": ""}))["project_id"]
        await c.post(f"/operation/projects/{proj}/qc", headers=adm, json={"decision": "pass"})
        await c.post(f"/operation/projects/{proj}/issue-invoice", headers=d, data={"invoice_type": "single"})
        from app.core.db import SessionLocal
        from sqlalchemy import select
        from app.models.finance import Invoice
        async with SessionLocal() as db:
            row = await db.scalar(select(Invoice).where(Invoice.project_id == proj).order_by(Invoice.created_at.desc()))
            iid, total = str(row.id), float(row.total or 0)
        await c.post(f"/finance/invoices/{iid}/approve", headers=fin, data={"faktur_pajak_no": f"FP-{tag}"})
        await c.post("/payments/manual", headers=fin, json={"invoice_id": iid, "amount": total,
                                                             "method": "transfer", "reference": f"TRX-{tag}"})
        return proj

    def claimable(summary, proj):
        return next((x for x in summary.get("claimable", []) if x["project_id"] == proj), None)

    print("\n── a claim at the wrong amount, refused, set by finance ──")
    p1 = await paid_job(f"A{TAG}")
    r = await c.post("/commissions", headers=s1, json={"project_id": p1})
    claim = J(r)
    check("the rep claims at basis × 2%: 10.000.000 × 2% = 200.000", r.status_code == 201 and claim["amount"] == 200_000, str(claim)[:200])
    r = await c.post(f"/commissions/{claim['id']}/reject", headers=fin, json={"notes": "wrong amount — the real price was lower"})
    check("finance refuses it", r.status_code == 200, why(r))
    summ = J(await c.get("/commissions/summary", headers=s1))
    check("before: claiming again would be the same 200.000", (claimable(summ, p1) or {}).get("amount") == 200_000,
          str(claimable(summ, p1)))
    r = await c.put(f"/commissions/amounts/{p1}", headers=s1, json={"amount": 150_000, "note": "x"})
    check("sales can't set the amount", r.status_code == 403, str(r.status_code))
    r = await c.put(f"/commissions/amounts/{p1}", headers=fin, json={"amount": 150_000, "note": ""})
    check("finance must say why", r.status_code == 400, why(r))
    r = await c.put(f"/commissions/amounts/{p1}", headers=fin, json={"amount": 0, "note": "nothing"})
    check("...and the amount must be more than zero", r.status_code == 400, why(r))
    r = await c.put(f"/commissions/amounts/{p1}", headers=fin,
                    json={"amount": 150_000, "note": "real selling price Rp 7.500.000 × 2%"})
    check("finance sets the amount to claim: 150.000", r.status_code == 200 and J(r).get("amount") == 150_000, why(r))
    summ = J(await c.get("/commissions/summary", headers=s1))
    cl = claimable(summ, p1) or {}
    check("the rep's claim button now says 150.000, set by finance, and why",
          cl.get("amount") == 150_000 and cl.get("amount_set") and "7.500.000" in (cl.get("amount_note") or ""), str(cl))
    proj_rows = J(await c.get(f"/users/{sales_id}/projects", headers=d))
    com = next((x["commission"] for x in proj_rows if x["id"] == p1), {})
    check("...and so does the employee page", com.get("amount") == 150_000 and com.get("amount_set"), str(com)[:200])
    r = await c.post("/commissions", headers=s1, json={"project_id": p1})
    claim2 = J(r)
    check("the rep's new claim is filed at 150.000", r.status_code == 201 and claim2["amount"] == 150_000
          and claim2.get("amount_set"), str(claim2)[:200])
    r = await c.post(f"/commissions/{claim2['id']}/approve", headers=fin, json={})
    check("approving it keeps 150.000", r.status_code == 200 and J(r).get("amount") == 150_000, str(J(r))[:200])
    r = await c.put(f"/commissions/amounts/{p1}", headers=fin, json={"amount": 100_000, "note": "again"})
    check("an approved claim can't be re-set from here", r.status_code == 409, why(r))

    print("\n── set before anybody claims; a pending claim; clearing ──")
    p2 = await paid_job(f"B{TAG}", unit=500_000)
    r = await c.put(f"/commissions/amounts/{p2}", headers=fin, json={"amount": 120_000, "note": "agreed with the director"})
    check("finance sets an amount on a job nobody has claimed yet", r.status_code == 200, why(r))
    r = await c.post("/commissions", headers=s1, json={"project_id": p2})
    c2 = J(r)
    check("the claim is filed at it", c2.get("amount") == 120_000, str(c2)[:200])
    r = await c.put(f"/commissions/amounts/{p2}", headers=fin, json={"amount": 90_000, "note": "corrected"})
    lst = J(await c.get("/commissions", headers=fin, params={"status_eq": "pending"}))
    pend = next((x for x in lst if x["id"] == c2["id"]), {})
    check("a pending claim takes a new amount at once", J(r).get("pending_claim_updated") and pend.get("amount") == 90_000,
          str(pend)[:200])
    r = await c.delete(f"/commissions/amounts/{p2}", headers=fin)
    lst = J(await c.get("/commissions", headers=fin, params={"status_eq": "pending"}))
    pend = next((x for x in lst if x["id"] == c2["id"]), {})
    check("clearing it goes back to basis × 2% (5.000.000 × 2% = 100.000)", r.status_code == 200
          and pend.get("amount") == 100_000 and not pend.get("amount_set"), str(pend)[:200])
    r = await c.post(f"/commissions/{c2['id']}/approve", headers=fin,
                     json={"amount": 80_000, "amount_note": "split with the account manager"})
    check("finance can approve at an amount of its own", r.status_code == 200 and J(r).get("amount") == 80_000
          and J(r).get("amount_note"), str(J(r))[:200])

    print("\n── finance's commission page ──")
    r = await c.get("/commissions/board", headers=s1)
    check("sales can't open it", r.status_code == 403, str(r.status_code))
    b = J(await c.get("/commissions/board", headers=fin))
    jobs = {j["project_id"]: j for j in b.get("jobs", [])}
    j1 = jobs.get(p1, {})
    check("it lists every rep's jobs, with the rep", j1.get("rep_name") and j1.get("project_code"), str(j1)[:200])
    check("...each with its state, the amount worked out and the amount set",
          j1.get("state") == "approved" and j1.get("computed") == 200_000 and j1.get("amount") == 150_000
          and j1.get("amount_set"), str({k: j1.get(k) for k in ("state", "computed", "amount", "amount_set")}))
    p3 = await paid_job(f"C{TAG}", unit=200_000)
    b = J(await c.get("/commissions/board", headers=fin))
    j3 = next((j for j in b["jobs"] if j["project_id"] == p3), {})
    check("a paid job nobody has claimed is 'claimable'", j3.get("state") == "claimable" and j3.get("amount") == 40_000,
          str(j3)[:200])

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
