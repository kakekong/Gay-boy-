"""Rincian Penjualan Bersih Barang per Pelanggan.

* An invoice counts once finance has approved it; before that it is not a sale.
* Per customer → item → invoice line: quantity, net sales (before PPN), HPP,
  gross profit, with totals per item, per customer and overall.
* HPP comes from what the job's supplier PO paid for the item; an item with no
  supplier PO falls back to its stock-card cost or the price request's costing.
* An invoice billing less than its lines (a discount) scales them down, so the
  lines add up to what was invoiced.
* Down-payment invoices are not item sales.
* Filters by customer and by item; exports as PDF and Excel in the Accurate
  layout; admin can't see it (it shows costs).
"""
import asyncio, io, os, sys, uuid
from datetime import date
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
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    d, s1, pur, adm, fin = [await login(f"{x}@demo.local") for x in
                            ("director", "sales1", "purchasing", "admin", "finance")]
    SPR, CHN, PIN = f"SPROCKET TYPE B {TAG}", f"ROLLER CHAIN RS80 {TAG}", f"PIN SS {TAG}"
    cust = J(await c.post("/customers", headers=s1, json={"company_name": f"PT LAPORAN {TAG}", "industry": "mining"}))["id"]

    async def job(lines, cpo_no):
        """lines: (desc, qty, uom, cost, sell)"""
        pr = J(await c.post("/price-requests", headers=s1, json={"customer_id": cust, "items": [
            {"description": dsc, "qty": q, "uom": u} for dsc, q, u, _, _ in lines]}))["id"]
        await c.post(f"/price-requests/{pr}/submit", headers=s1)
        await c.post(f"/price-requests/{pr}/price", headers=d, json={"items": [
            {"line_no": i + 1, "cost_price": l[3], "basis": "unit"} for i, l in enumerate(lines)]})
        await c.post(f"/price-requests/{pr}/approve", headers=d, json={"items": [
            {"line_no": i + 1, "sell_price": l[4], "basis": "unit"} for i, l in enumerate(lines)]})
        q = J(await c.post(f"/quotations/from-price-request/{pr}", headers=s1))["id"]
        await c.post(f"/quotations/{q}/submit", headers=s1)
        await c.post(f"/quotations/{q}/approve", headers=d, json={"notes": ""})
        qi = J(await c.get(f"/quotations/{q}", headers=s1))["items"]
        cpo = J(await c.post("/customer-pos", headers=s1, json={"customer_id": cust, "quotation_id": q,
            "number": cpo_no, "items": [{"description": x["description"], "qty": x["qty"], "uom": x["uom"],
            "unit_price": x["unit_price"], "line_no": x["line_no"]} for x in qi], "is_downpayment": False}))
        await c.post(f"/quotations/{q}/won", headers=d)
        proj = J(await c.post(f"/customer-pos/{cpo['id']}/approve", headers=d, json={"notes": ""}))["project_id"]
        skus = {x["description"]: x.get("sku") for x in J(await c.get(f"/price-requests/{pr}", headers=d))["items"]}
        return proj, skus

    async def report(**params):
        today = date.today().isoformat()
        return J(await c.get("/finance/reports/sales-detail", headers=fin,
                             params={"from": today, "to": today, **params}))
    def mine(rep):
        return next((x for x in rep.get("customers", []) if x["customer_id"] == cust), None)

    print("\n── a job: two items, one bought on a supplier PO ──")
    p1, sk1 = await job([(SPR, 2, "pcs", 973_000, 1_400_000), (CHN, 10, "meter", 100_000, 150_000)], f"CPO-A-{TAG}")
    sup = J(await c.post("/purchasing/suppliers", headers=pur, json={"name": f"PT Gear {TAG}"}))["id"]
    po = J(await c.post("/purchasing/po", headers=d, json={"supplier_id": sup, "project_id": p1,
        "items": [{"description": SPR, "sku": sk1.get(SPR), "qty": 2, "uom": "pcs", "unit_price": 900_000}]}))
    check("the supplier PO for the sprockets is raised", bool(po.get("id")), str(po)[:160])
    await c.post(f"/operation/projects/{p1}/qc", headers=adm, json={"decision": "pass"})
    r = await c.post(f"/operation/projects/{p1}/issue-invoice", headers=adm, data={"invoice_type": "single"})
    inv1 = (J(r).get("invoice") or {})
    check("the invoice is issued", r.status_code == 201 and bool(inv1.get("id")), f"{r.status_code} {J(r)}"[:200])
    check("before finance approves it, it isn't a sale yet", mine(await report()) is None)
    r = await c.post(f"/finance/invoices/{inv1['id']}/approve", headers=fin, data={"faktur_pajak_no": ""})
    check("finance approves it", r.status_code in (200, 201), f"{r.status_code}")

    rep = await report()
    cu = mine(rep)
    check("the customer is in the report", cu is not None, str([x["name"] for x in rep.get("customers", [])])[:200])
    its = {x["name"]: x for x in (cu or {}).get("items", [])}
    spr, chn = its.get(SPR, {}), its.get(CHN, {})
    srow = (spr.get("rows") or [{}])[0]
    check("sprocket: invoice number, date and 'Faktur Penjualan' on the line",
          srow.get("number") == inv1.get("number") and srow.get("date") == date.today().isoformat()
          and srow.get("type") == "Faktur Penjualan", str(srow))
    check("sprocket: 2 pcs, net sales Rp 2.800.000", srow.get("qty") == 2 and srow.get("sales") == 2_800_000, str(srow))
    check("...HPP from what the supplier PO paid: 2 × 900.000 = 1.800.000",
          srow.get("cost") == 1_800_000 and srow.get("cost_source") == "po", str(srow))
    check("...gross profit Rp 1.000.000", srow.get("profit") == 1_000_000, str(srow))
    crow = (chn.get("rows") or [{}])[0]
    check("chain (no supplier PO): HPP from its costing, 10 × 100.000",
          crow.get("cost") == 1_000_000 and crow.get("cost_source") in ("item", "pr"), str(crow))
    check("the customer's total: 12 qty, Rp 4.300.000 sales, Rp 2.800.000 HPP, Rp 1.500.000 profit",
          cu and cu["qty"] == 12 and cu["sales"] == 4_300_000 and cu["cost"] == 2_800_000
          and cu["profit"] == 1_500_000, str({k: (cu or {}).get(k) for k in ("qty", "sales", "cost", "profit")}))
    check("the item code is the item's SKU", spr.get("code") == sk1.get(SPR), f"{spr.get('code')} vs {sk1.get(SPR)}")

    print("\n── an invoice billing less than its lines ──")
    p2, _ = await job([(PIN, 10, "pcs", 50_000, 100_000)], f"CPO-B-{TAG}")
    await c.post(f"/operation/projects/{p2}/qc", headers=adm, json={"decision": "pass"})
    r = await c.post(f"/operation/projects/{p2}/issue-invoice", headers=adm,
                     data={"invoice_type": "dp", "amount": "300000"})
    dp = (J(r).get("invoice") or {}).get("id")
    if dp:
        await c.post(f"/finance/invoices/{dp}/approve", headers=fin, data={"faktur_pajak_no": ""})
    r = await c.post(f"/operation/projects/{p2}/issue-invoice", headers=adm,
                     data={"invoice_type": "final", "amount": "900000"})
    inv2 = (J(r).get("invoice") or {}).get("id")
    await c.post(f"/finance/invoices/{inv2}/approve", headers=fin, data={"faktur_pajak_no": ""})
    cu = mine(await report())
    pin = next((x for x in (cu or {}).get("items", []) if x["name"] == PIN), {})
    rows = pin.get("rows") or []
    check("the down payment isn't an item sale: one row, from the final invoice",
          len(rows) == 1 and rows[0]["number"] != (dp and J(await c.get(f"/finance/invoices/{dp}", headers=fin)).get("number")),
          str(rows))
    check("10 pins at 100.000 invoiced for 900.000: net sales 900.000, HPP 500.000, profit 400.000",
          rows and rows[0]["sales"] == 900_000 and rows[0]["cost"] == 500_000 and rows[0]["profit"] == 400_000, str(rows))

    print("\n── filters and exports ──")
    rep = await report(q="sprocket " + TAG)
    cu = mine(rep)
    check("searching for an item keeps only that item", cu and [x["name"] for x in cu["items"]] == [SPR],
          str(cu and [x["name"] for x in cu["items"]]))
    rep = await report(customer_id=cust)
    check("one customer only", [x["customer_id"] for x in rep.get("customers", [])] == [cust])
    today = date.today().isoformat()
    x = await c.get("/finance/reports/sales-detail/export.xlsx", headers=fin,
                    params={"from": today, "to": today, "customer_id": cust})
    from openpyxl import load_workbook
    cells = [str(v) for row in load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True)
             for v in row if v is not None] if x.status_code == 200 else []
    check("the Excel export carries the title, the lines and 'Total dari' rows",
          "Rincian Penjualan Bersih Barang per Pelanggan" in cells and any(c_.startswith("Total dari") for c_ in cells)
          and any(inv1.get("number", "?") in c_ for c_ in cells), f"{x.status_code} {cells[:12]}")
    pdf = await c.get("/finance/reports/sales-detail/export.pdf", headers=fin,
                      params={"from": today, "to": today, "customer_id": cust})
    check("the PDF export is a PDF", pdf.status_code == 200 and pdf.content[:4] == b"%PDF", str(pdf.status_code))
    r = await c.get("/finance/reports/sales-detail", headers=adm)
    check("admin can't see it — it shows costs", r.status_code == 403, str(r.status_code))
    cat = J(await c.get("/finance/reports/catalogue", headers=fin))
    check("it's in the report catalogue", any(e["key"] == "sales-detail" for e in cat.get("reports", [])))

    await c.aclose()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED: " + "; ".join(FAIL)); sys.exit(1)

asyncio.run(main())
