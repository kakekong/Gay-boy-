"""Taking stock while asking suppliers for a price — and keeping it from sales.

* A request needs 5 sprockets; 3 are on the shelf. Before the customer has
  ordered, purchasing holds 3 on the request itself: nobody else can take
  them, the line keeps no cost (it is only partly from stock), and the
  supplier is asked for the other 2. The request shows no drift for it.
* A request for 2 chains with 2 on the shelf: held whole, the line is costed
  at the stock card's price, and there is nothing to ask a supplier. Letting
  the hold go takes the cost back.
* The customer's PO is approved: the request's hold moves onto the job, and
  the job's supplier PO form buys only the 2.
* A rejected request, and a lost quotation, let their holds go.
* Sales sees no stock: not on the inventory list, the item, the product
  search, nor the request's stock view.
"""
import asyncio, os, sys, uuid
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
    from app.models.inventory import InventoryItem, StockAllocation
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=180)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    d, s1, pur = [await login(f"{x}@demo.local") for x in ("director", "sales1", "purchasing")]
    SPR, CHAIN = f"SPROCKET RS60 21T {TAG}", f"CHAIN RS80 {TAG}"
    cust = J(await c.post("/customers", headers=s1, json={"company_name": f"PT HOLD {TAG}", "industry": "mining"}))["id"]
    sup = J(await c.post("/purchasing/suppliers", headers=pur, json={"name": f"PT Gear {TAG}"}))["id"]

    async def request(part, qty):
        pr = J(await c.post("/price-requests", headers=s1, json={"customer_id": cust,
            "items": [{"description": part, "qty": qty, "uom": "pcs"}]}))["id"]
        await c.post(f"/price-requests/{pr}/submit", headers=s1)
        return pr, J(await c.get(f"/price-requests/{pr}", headers=d))

    async def shelf(sku, name, qty, cost):
        """Put `qty` on the shelf for the item the request line names."""
        async with SessionLocal() as db:
            it = (await db.scalars(select(InventoryItem).where(InventoryItem.sku == sku))).first()
            if it is None:
                it = InventoryItem(sku=sku, name=name, uom="pcs")
                db.add(it)
            it.current_stock, it.unit_cost, it.cost_currency = qty, cost, "IDR"
            await db.commit()
            return str(it.id)

    async def holds(pr_id=None, project_id=None):
        async with SessionLocal() as db:
            q = select(StockAllocation)
            if pr_id:
                q = q.where(StockAllocation.price_request_id == uuid.UUID(pr_id),
                            StockAllocation.project_id.is_(None))
            if project_id:
                q = q.where(StockAllocation.project_id == uuid.UUID(project_id))
            return [(a.status, float(a.qty)) for a in (await db.scalars(q)).all()]

    async def win(pr, qty):
        await c.post(f"/price-requests/{pr}/price", headers=d, json={"items": [{"line_no": 1, "cost_price": 100_000, "basis": "unit"}]})
        await c.post(f"/price-requests/{pr}/approve", headers=d, json={"items": [{"line_no": 1, "sell_price": 150_000, "basis": "unit"}]})
        q = J(await c.post(f"/quotations/from-price-request/{pr}", headers=s1))["id"]
        await c.post(f"/quotations/{q}/submit", headers=s1)
        await c.post(f"/quotations/{q}/approve", headers=d, json={"notes": ""})
        return q

    print("\n── request 1: needs 5 sprockets, 3 on the shelf ──")
    pr1, p1 = await request(SPR, 5)
    sku1 = p1["items"][0]["sku"]
    item1 = await shelf(sku1, SPR, 3, 100_000)
    r = await c.get("/inventory/allocations", headers=s1, params={"price_request_id": pr1})
    check("sales can't see the request's stock", r.status_code == 403, str(r.status_code))
    v = J(await c.get("/inventory/allocations", headers=pur, params={"price_request_id": pr1}))
    ln = (v.get("lines") or [{}])[0]
    check("purchasing sees the line: 3 free, before any job exists",
          v.get("stage") == "request" and (ln.get("item") or {}).get("free") == 3 and v.get("may_allocate"), str(v)[:250])
    r = await c.post("/inventory/allocations", headers=pur, json={"price_request_id": pr1, "line_no": 1, "qty": 4})
    check("holding 4 when 3 are free is refused", r.status_code == 409 and "free" in why(r), f"{r.status_code} {why(r)}")
    r = await c.post("/inventory/allocations", headers=s1, json={"price_request_id": pr1, "line_no": 1, "qty": 3})
    check("sales can't hold stock", r.status_code == 403, str(r.status_code))
    r = await c.post("/inventory/allocations", headers=pur, json={"price_request_id": pr1, "line_no": 1, "qty": 3})
    check("purchasing holds 3 on the request", r.status_code == 200 and J(r).get("status") == "held", f"{r.status_code} {why(r)}")
    check("...the hold is the request's (no job yet)", await holds(pr_id=pr1) == [("held", 3.0)], str(await holds(pr_id=pr1)))
    inv = J(await c.get("/inventory", headers=d, params={"q": TAG}))
    row = next((x for x in inv.get("items", []) if x["sku"] == sku1), {})
    check("the shelf shows 3 held, 0 free", row.get("held") == 3 and row.get("free") == 0, str(row)[:200])
    h = J(await c.get(f"/inventory/{item1}/history", headers=d))
    check("the item's page names the request it is held for",
          any(x.get("price_request_number") == p1["number"] for x in h.get("holds", [])), str(h.get("holds"))[:200])
    p1 = J(await c.get(f"/price-requests/{pr1}", headers=pur))
    check("partly from stock, the line is left for the supplier's price", p1["items"][0].get("cost_price") in (None, ""),
          str(p1["items"][0].get("cost_price")))

    r = await c.post("/purchasing/price-requests", headers=pur, json={"supplier_ids": [sup], "price_request_id": pr1})
    spr = (J(r) or [{}])[0] if isinstance(J(r), list) else {}
    sl = (spr.get("items") or [{}])[0]
    check("the supplier is asked for the 2 our stock doesn't cover", r.status_code == 201 and sl.get("qty") == 2
          and sl.get("from_stock") == 3, f"{r.status_code} {str(sl)[:200]}")
    check("...and the request shows no drift for it", not spr.get("source_drift") and not spr.get("drift"),
          str({k: spr.get(k) for k in ("source_drift", "drift")})[:200])
    cov = J(await c.get(f"/purchasing/price-requests/for-price-request/{pr1}/coverage", headers=pur))
    check("coverage says 3 come from stock", (cov.get("lines") or [{}])[0].get("from_stock") == 3, str(cov.get("lines"))[:200])
    cov = J(await c.get(f"/purchasing/price-requests/for-price-request/{pr1}/coverage", headers=s1))
    check("...but not to sales", not (cov.get("lines") or [{}])[0].get("from_stock"), str(cov.get("lines"))[:200])

    print("\n── request 2: needs 2 chains, 2 on the shelf ──")
    pr2, p2 = await request(CHAIN, 2)
    sku2 = p2["items"][0]["sku"]
    await shelf(sku2, CHAIN, 2, 250_000)
    r = await c.post("/inventory/allocations", headers=pur, json={"price_request_id": pr2, "line_no": 1, "qty": 2})
    check("purchasing holds all 2", r.status_code == 200, f"{r.status_code} {why(r)}")
    l2 = J(await c.get(f"/price-requests/{pr2}", headers=pur))["items"][0]
    check("wholly from stock, the line is costed at the stock card's 250.000",
          l2.get("cost_price") == 250_000 and l2.get("cost_source") == "Stock", str(l2)[:250])
    l2s = J(await c.get(f"/price-requests/{pr2}", headers=s1))["items"][0]
    check("sales doesn't see where the cost came from", "cost_source" not in l2s and "cost_price" not in l2s, str(l2s)[:200])
    r = await c.post("/purchasing/price-requests", headers=pur, json={"supplier_ids": [sup], "price_request_id": pr2})
    check("there is nothing to ask a supplier", r.status_code == 409 and "stock" in why(r), f"{r.status_code} {why(r)}")
    r = await c.post("/inventory/allocations", headers=pur, json={"price_request_id": pr2, "line_no": 1, "qty": 0})
    l2 = J(await c.get(f"/price-requests/{pr2}", headers=pur))["items"][0]
    check("letting the hold go takes the stock cost back", r.status_code == 200 and l2.get("cost_price") in (None, "")
          and await holds(pr_id=pr2) == [("released", 0.0)], str(l2.get("cost_price")))
    await c.post("/inventory/allocations", headers=pur, json={"price_request_id": pr2, "line_no": 1, "qty": 2})
    r = await c.post(f"/price-requests/{pr2}/reject", headers=pur, json={"notes": "customer went elsewhere"})
    check("a rejected request lets its hold go", r.status_code == 200
          and all(st == "released" for st, _ in await holds(pr_id=pr2)), f"{r.status_code} {await holds(pr_id=pr2)}")

    print("\n── request 3: a lost quotation ──")
    pr3, _ = await request(CHAIN, 1)
    r = await c.post("/inventory/allocations", headers=pur, json={"price_request_id": pr3, "line_no": 1, "qty": 1})
    check("the 2 chains are free again, so 1 can be held", r.status_code == 200, f"{r.status_code} {why(r)}")
    q3 = await win(pr3, 1)
    r = await c.post(f"/quotations/{q3}/lost", headers=s1, params={"reason": "price"})
    check("a lost quotation lets its hold go", r.status_code == 200
          and all(st == "released" for st, _ in await holds(pr_id=pr3)), f"{r.status_code} {why(r)} {await holds(pr_id=pr3)}")

    print("\n── request 1 is ordered: the hold moves onto the job ──")
    q1 = await win(pr1, 5)
    qi = J(await c.get(f"/quotations/{q1}", headers=s1))["items"][0]
    cpo = J(await c.post("/customer-pos", headers=s1, json={"customer_id": cust, "quotation_id": q1,
        "number": f"CPO-H-{TAG}", "items": [{"description": qi["description"], "qty": 5, "uom": "pcs",
        "unit_price": qi["unit_price"], "line_no": 1}], "is_downpayment": False}))
    await c.post(f"/quotations/{q1}/won", headers=d)
    proj = J(await c.post(f"/customer-pos/{cpo['id']}/approve", headers=d, json={"notes": ""})).get("project_id")
    check("the customer's PO opens a job", bool(proj), str(proj))
    check("the hold is now the job's", await holds(project_id=proj) == [("held", 3.0)]
          and not [x for x in await holds(pr_id=pr1) if x[0] == "held"],
          f"{await holds(project_id=proj)} / {await holds(pr_id=pr1)}")
    v = J(await c.get("/inventory/allocations", headers=pur, params={"project_id": proj}))
    a = ((v.get("lines") or [{}])[0].get("allocation") or {})
    check("the job's order card shows 3 held", a.get("outstanding") == 3, str(a))
    pf = J(await c.get("/purchasing/po/prefill", headers=pur, params={"project_id": proj}))
    l1 = (pf.get("items") or [{}])[0]
    check("the job's PO form buys only the 2", l1.get("qty") == 2 and l1.get("from_stock") == 3, str(l1)[:200])
    v = J(await c.get("/inventory/allocations", headers=pur, params={"price_request_id": pr1}))
    check("the request's stock view now shows the job's hold", v.get("stage") == "project"
          and ((v.get("lines") or [{}])[0].get("allocation") or {}).get("outstanding") == 3, str(v)[:200])

    print("\n── sales sees no stock ──")
    inv = J(await c.get("/inventory", headers=s1, params={"q": TAG}))
    rows = inv.get("items", [])
    check("the inventory list carries no stock figures for sales", rows and not any(
        k in x for x in rows for k in ("current_stock", "held", "free", "stock_status")), str(rows[:1])[:200])
    it = J(await c.get(f"/inventory/{item1}", headers=s1))
    check("nor does the item", it.get("sku") == sku1 and "current_stock" not in it and not it.get("on_order_lines"), str(it)[:200])
    sg = J(await c.get("/inventory/suggest", headers=s1, params={"q": TAG}))
    sg = sg if isinstance(sg, list) else sg.get("items", [])
    check("nor the product search", sg and not any("current_stock" in x for x in sg), str(sg[:1])[:200])
    r = await c.get(f"/inventory/{item1}/history", headers=s1)
    check("the item's stock history is closed to sales", r.status_code == 403, str(r.status_code))
    it = J(await c.get(f"/inventory/{item1}", headers=pur))
    check("purchasing still sees it", it.get("current_stock") == 3, str(it)[:200])

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
