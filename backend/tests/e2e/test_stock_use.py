"""Using stock already on the shelf for a job.

* Job A needs 7 sprockets; purchasing buys 10 (the supplier's minimum).
  Received 10, delivered 7: 3 stay in stock. When job A is paid its HPP is
  the 7 it used (700.000), not all 10 — the 3 stay in Persediaan.
* Job B needs 5. Purchasing takes 3 from stock: held for job B, nothing free
  left for anyone else; more than is free, or than the line needs, is refused.
* Job B's supplier PO form offers only the 2 still to buy; the deal check
  doesn't call the line missing from the supplier POs.
* Job B's delivery order of 5 uses up the hold; withdrawing it puts the hold
  back. Paid, job B's HPP is its 2 bought plus the 3 from stock at the stock
  card's cost, and Persediaan for the part comes back to nothing.
"""
import asyncio, os, sys, uuid
from datetime import UTC, datetime
os.environ.update(DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:55432/transmisi_test",
    APP_ENV="dev", DEMO_SEED_PASSWORD="test-pass-123",
    STORAGE_LOCAL_DIR="/tmp/storage_test", JWT_SECRET="e2e-test-secret")
sys.path.insert(0, "/home/user/Gay-boy-/backend")
import httpx, logging; logging.disable(logging.INFO)
TAG = uuid.uuid4().hex[:5].upper()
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
    from app.core.db import SessionLocal
    from sqlalchemy import select
    from app.models.operation import Project
    from app.models.purchasing import SupplierPO
    from app.models.inventory import StockAllocation
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=180)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    d, s1, pur, adm, fin = [await login(f"{x}@demo.local") for x in
                            ("director", "sales1", "purchasing", "admin", "finance")]
    PART = f"SPROCKET RS60 21T {TAG}"
    cust = J(await c.post("/customers", headers=s1, json={"company_name": f"PT STOK {TAG}", "industry": "mining"}))["id"]
    sup = J(await c.post("/purchasing/suppliers", headers=pur, json={"name": f"PT Gear {TAG}"}))["id"]

    async def job(qty, n):
        pr = J(await c.post("/price-requests", headers=s1, json={"customer_id": cust,
            "items": [{"description": PART, "qty": qty, "uom": "pcs"}]}))["id"]
        await c.post(f"/price-requests/{pr}/submit", headers=s1)
        await c.post(f"/price-requests/{pr}/price", headers=d, json={"items": [{"line_no": 1, "cost_price": 100_000, "basis": "unit"}]})
        await c.post(f"/price-requests/{pr}/approve", headers=d, json={"items": [{"line_no": 1, "sell_price": 150_000, "basis": "unit"}]})
        q = J(await c.post(f"/quotations/from-price-request/{pr}", headers=s1))["id"]
        await c.post(f"/quotations/{q}/submit", headers=s1)
        await c.post(f"/quotations/{q}/approve", headers=d, json={"notes": ""})
        qi = J(await c.get(f"/quotations/{q}", headers=s1))["items"][0]
        cpo = J(await c.post("/customer-pos", headers=s1, json={"customer_id": cust, "quotation_id": q,
            "number": f"CPO-{n}-{TAG}", "items": [{"description": qi["description"], "qty": qty, "uom": "pcs",
            "unit_price": qi["unit_price"], "line_no": 1}], "is_downpayment": False}))
        await c.post(f"/quotations/{q}/won", headers=d)
        proj = J(await c.post(f"/customer-pos/{cpo['id']}/approve", headers=d, json={"notes": ""}))["project_id"]
        sku = J(await c.get(f"/price-requests/{pr}", headers=d))["items"][0]["sku"]
        return proj, pr, sku

    async def receive(proj, code):
        async with SessionLocal() as db:
            p = await db.get(Project, uuid.UUID(proj)); p.status = "production"; await db.commit()
        wo = J(await c.post(f"/operation/projects/{proj}/work-orders", headers=adm, json={"code": code, "stage": "receiving"}))
        await c.patch(f"/operation/work-orders/{wo['id']}", headers=adm, params={"completed": True})

    async def deliver(proj, qty, sku):
        async with SessionLocal() as db:
            p = await db.get(Project, uuid.UUID(proj)); p.status = "packaging"
            p.qc_passed_at = datetime.now(UTC); p.qc_decision = "pass"; await db.commit()
        r = await c.post(f"/operation/projects/{proj}/delivery-order", headers=adm,
                         json={"items": [{"description": PART, "qty": qty, "uom": "pcs", "sku": sku}]})
        return r

    async def pay(proj):
        r = await c.post(f"/operation/projects/{proj}/issue-invoice", headers=adm, data={"invoice_type": "single"})
        inv = J(r).get("invoice") or {}
        await c.post(f"/finance/invoices/{inv['id']}/approve", headers=fin, data={"faktur_pajak_no": ""})
        inv = J(await c.get(f"/finance/invoices/{inv['id']}", headers=fin))
        return await c.post("/finance/payments", headers=d, params={"invoice_id": inv["id"],
                            "amount": inv["total"], "method": "transfer", "reference": f"T-{TAG}"})

    async def item():
        inv = J(await c.get("/inventory", headers=d, params={"q": TAG}))
        return next((x for x in inv.get("items", []) if x["name"] == PART), {})

    print("\n── job A: buys 10, needs 7 ──")
    pa, pra, sku = await job(7, "A")
    po_a = J(await c.post("/purchasing/po", headers=d, json={"supplier_id": sup, "project_id": pa, "price_request_id": pra,
        "items": [{"description": PART, "sku": sku, "qty": 10, "uom": "pcs", "unit_price": 100_000, "line_no": 1}]}))
    await receive(pa, f"WO-A-{TAG}")
    r = await deliver(pa, 7, sku)
    check("job A delivers 7", r.status_code == 201, f"{r.status_code} {why(r)}")
    it = await item()
    check("3 are left on the shelf, all free", it.get("current_stock") == 3 and it.get("free") == 3 and it.get("held") == 0, str(it)[:200])
    r = await pay(pa)
    check("job A is paid", r.status_code in (200, 201), f"{r.status_code} {why(r)}")
    async with SessionLocal() as db:
        poa = await db.get(SupplierPO, uuid.UUID(po_a["id"]))
    check("job A's HPP is the 7 it used (700.000), not all 10", abs(float(poa.cogs_posted or 0) - 700_000) < 0.01,
          str(poa.cogs_posted))

    print("\n── job B: needs 5, takes 3 from stock ──")
    pb, prb, _ = await job(5, "B")
    v = J(await c.get("/inventory/allocations", headers=pur, params={"project_id": pb}))
    ln = (v.get("lines") or [{}])[0]
    check("the order card sees the item: 3 on hand, 3 free", (ln.get("item") or {}).get("free") == 3 and v.get("may_allocate"), str(ln)[:200])
    r = await c.post("/inventory/allocations", headers=pur, json={"project_id": pb, "line_no": 1, "qty": 4})
    check("taking 4 when 3 are free is refused", r.status_code == 409 and "free" in why(r), f"{r.status_code} {why(r)}")
    r = await c.post("/inventory/allocations", headers=s1, json={"project_id": pb, "line_no": 1, "qty": 3})
    check("sales can't take stock — purchasing does", r.status_code == 403, str(r.status_code))
    r = await c.post("/inventory/allocations", headers=pur, json={"project_id": pb, "line_no": 1, "qty": 3})
    check("purchasing takes 3 from stock", r.status_code == 200 and J(r).get("status") == "held", f"{r.status_code} {why(r)}")
    it = await item()
    check("...held for job B: 3 on hand, 3 held, 0 free", it.get("current_stock") == 3 and it.get("held") == 3 and it.get("free") == 0, str(it)[:200])
    pc, _, _ = await job(2, "C")
    r = await c.post("/inventory/allocations", headers=pur, json={"project_id": pc, "line_no": 1, "qty": 1})
    check("another job can't take what is held", r.status_code == 409, f"{r.status_code} {why(r)}")
    h = J(await c.get(f"/inventory/{it['id']}/history", headers=d))
    check("the item's page lists the hold for job B", any(x["outstanding"] == 3 for x in h.get("holds", [])), str(h.get("holds")))

    print("\n── job B buys only the rest ──")
    pf = J(await c.get("/purchasing/po/prefill", headers=pur, params={"project_id": pb}))
    l1 = (pf.get("items") or [{}])[0]
    check("the PO form offers the 2 still to buy, saying 3 come from stock",
          l1.get("qty") == 2 and l1.get("from_stock") == 3 and not l1.get("covered_by_stock"), str(l1)[:200])
    po_b = J(await c.post("/purchasing/po", headers=d, json={"supplier_id": sup, "project_id": pb, "price_request_id": prb,
        "items": [{"description": PART, "sku": sku, "qty": 2, "uom": "pcs", "unit_price": 110_000, "line_no": 1}]}))
    rep = J(await c.get("/consistency", headers=d, params={"project_id": pb}))
    sp = next((x for x in rep.get("checks", []) if x.get("key") == "supplier_po_qty"), {})
    mine = [l for l in sp.get("lines", []) if l.get("line_no") == 1]
    check("the deal check counts the stock: the line isn't missing or short (2 bought + 3 from stock = 5)",
          not [l for l in mine if l.get("change") == "only_left"
               or any(f.get("field") == "qty" for f in l.get("fields", []))], str(mine)[:240])
    check("...while it still notices the supplier charged 110.000 against a costing of 100.000",
          any(f.get("field") == "cost" and f.get("right") == 110_000 for l in mine for f in l.get("fields", [])), str(mine)[:240])

    print("\n── job B's delivery uses up the hold ──")
    await receive(pb, f"WO-B-{TAG}")
    it = await item()
    check("the 2 arrive: 5 on hand, 3 still held", it.get("current_stock") == 5 and it.get("held") == 3, str(it)[:200])
    r = await deliver(pb, 5, sku)
    do = J(r).get("delivery_order") or {}
    it = await item()
    check("delivering 5 empties the shelf and the hold", it.get("current_stock") == 0 and it.get("held") == 0, str(it)[:200])
    r = await c.delete(f"/operation/deliveries/{do.get('id')}", headers=d)
    it = await item()
    check("withdrawing the delivery puts the 5 back and the hold with it",
          r.status_code == 204 and it.get("current_stock") == 5 and it.get("held") == 3, f"{r.status_code} {it}"[:200])
    r = await deliver(pb, 5, sku)
    check("delivered again", r.status_code == 201, f"{r.status_code} {why(r)}")

    print("\n── job B paid: its HPP ──")
    r = await pay(pb)
    check("job B is paid", r.status_code in (200, 201), f"{r.status_code} {why(r)}")
    async with SessionLocal() as db:
        pob = await db.get(SupplierPO, uuid.UUID(po_b["id"]))
        al = (await db.scalars(select(StockAllocation).where(StockAllocation.project_id == uuid.UUID(pb)))).first()
    check("the 2 bought: 220.000", abs(float(pob.cogs_posted or 0) - 220_000) < 0.01, str(pob.cogs_posted))
    check("the 3 from stock, at the stock card's 100.000: 300.000",
          al and al.status == "delivered" and abs(sum(float(v) for v in (al.cogs_by or {}).values()) - 300_000) < 0.01,
          str(al and (al.status, al.cogs_by, al.unit_cost)))
    # Persediaan for the part: 1.000.000 + 220.000 in, 700.000 + 220.000 + 300.000 out.
    in_ = 1_000_000 + 220_000
    out = float(poa.cogs_posted or 0) + float(pob.cogs_posted or 0) + sum(float(v) for v in (al.cogs_by or {}).values())
    check("Persediaan for the part comes back to nothing", abs(in_ - out) < 0.01, f"in {in_} out {out}")

    await c.aclose()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED: " + "; ".join(FAIL)); sys.exit(1)

asyncio.run(main())
