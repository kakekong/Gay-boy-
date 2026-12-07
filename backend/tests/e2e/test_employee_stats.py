"""The employee page's sales figures follow the customer's salesperson.

* Sales One wins a deal for a customer, ordered in two batches (two customer
  POs, two projects). The customer is then handed to Sales Two without
  moving the open work, so the quotation keeps Sales One's name.
* On Sales Two's page: Won counts that quotation, Won revenue is the two
  POs' value before PPN, and both agree with the Projects / POs list and its
  total. On Sales One's page, none of it.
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


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    from app.main import app
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=180)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return r.json()["access_token"]
    d = {"Authorization": f"Bearer {await login('director@demo.local')}"}
    s1 = {"Authorization": f"Bearer {await login('sales1@demo.local')}"}
    users = J(await c.get("/users", headers=d))
    users = users if isinstance(users, list) else users.get("items", users.get("data", []))
    uid = {u["email"]: u["id"] for u in users}
    one, two = uid["sales1@demo.local"], uid.get("sales2@demo.local")
    check("there is a second salesperson to hand the customer to", bool(two), str(list(uid))[:200])

    before1 = J(await c.get(f"/users/{one}/stats", headers=d))
    before2 = J(await c.get(f"/users/{two}/stats", headers=d))

    cust = J(await c.post("/customers", headers=s1, json={"company_name": f"PT HANDOVER {TAG}", "industry": "mining"}))["id"]
    pr = J(await c.post("/price-requests", headers=s1, json={"customer_id": cust, "items": [
        {"description": f"GEAR A {TAG}", "qty": 2, "uom": "pcs"},
        {"description": f"GEAR B {TAG}", "qty": 1, "uom": "pcs"}]}))["id"]
    await c.post(f"/price-requests/{pr}/submit", headers=s1)
    await c.post(f"/price-requests/{pr}/price", headers=d, json={"items": [
        {"line_no": 1, "cost_price": 100_000, "basis": "unit"}, {"line_no": 2, "cost_price": 100_000, "basis": "unit"}]})
    await c.post(f"/price-requests/{pr}/approve", headers=d, json={"items": [
        {"line_no": 1, "sell_price": 500_000, "basis": "unit"}, {"line_no": 2, "sell_price": 300_000, "basis": "unit"}]})
    q = J(await c.post(f"/quotations/from-price-request/{pr}", headers=s1))["id"]
    await c.post(f"/quotations/{q}/submit", headers=s1)
    await c.post(f"/quotations/{q}/approve", headers=d, json={"notes": ""})
    qi = J(await c.get(f"/quotations/{q}", headers=s1))["items"]
    projects = []
    for n, i in enumerate(qi, 1):           # one batch PO per line
        cpo = J(await c.post("/customer-pos", headers=s1, json={"customer_id": cust, "quotation_id": q,
            "number": f"CPO-{n}-{TAG}", "is_downpayment": False,
            "items": [{"description": i["description"], "qty": i["qty"], "uom": "pcs",
                       "unit_price": i["unit_price"], "line_no": i.get("line_no") or n}]}))
        if n == 1:
            await c.post(f"/quotations/{q}/won", headers=d)
        r = J(await c.post(f"/customer-pos/{cpo.get('id')}/approve", headers=d, json={"notes": ""}))
        projects.append(r.get("project_id"))
    check("the deal is ordered in two batches: two projects", all(projects) and len(set(projects)) == 2, str(projects))

    r = await c.post("/customers/reassign", headers=d, json={"customer_ids": [cust], "sales_pic_id": two,
                                                              "move_open_work": False})
    qn = J(await c.get(f"/quotations/{q}", headers=d))
    check("the customer is handed over; the quotation keeps the old name",
          r.status_code == 200 and qn.get("sales_pic_id") == one, f"{r.status_code} {qn.get('sales_pic_id')}")

    s2 = J(await c.get(f"/users/{two}/stats", headers=d))
    p2 = J(await c.get(f"/users/{two}/projects", headers=d))
    q2 = J(await c.get(f"/users/{two}/quotations", headers=d))
    s1now = J(await c.get(f"/users/{one}/stats", headers=d))
    mine = [p for p in p2 if p["id"] in projects]
    check("the new salesperson's page lists both projects", len(mine) == 2, str(len(mine)))
    check("...and counts the quotation as won (one quotation, two projects)",
          s2["won"] - before2["won"] == 1 and s2["projects_total"] - before2["projects_total"] == 2,
          f"won +{s2['won'] - before2['won']}, projects +{s2['projects_total'] - before2['projects_total']}")
    po_total = sum(float(p["po_value"] or 0) for p in p2)
    check("Won revenue is the Projects / POs total", abs(s2["won_revenue"] - po_total) < 0.01,
          f"{s2['won_revenue']} vs {po_total}")
    check("...before PPN: the two POs add 1.300.000, not 1.443.000",
          abs((s2["won_revenue"] - before2["won_revenue"]) - 1_300_000) < 0.01, str(s2["won_revenue"] - before2["won_revenue"]))
    check("the quotation is on the new salesperson's list", any(x["id"] == q for x in q2), str(len(q2)))
    check("the old salesperson's page no longer counts it",
          s1now["won"] == before1["won"] and abs(s1now["won_revenue"] - before1["won_revenue"]) < 0.01,
          f"won {before1['won']}→{s1now['won']}, rev {before1['won_revenue']}→{s1now['won_revenue']}")

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
