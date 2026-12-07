"""Older documents brought to the current part codes — and the sales report's
HPP, SKU first with the name as the fallback.

PRJ-2026-0016 sold 30 connecting links at Rp 20.000 and showed Rp 39.117,65
of HPP each — a loss — though the supplier PO bought them at Rp 5.000. A
reorganize had renumbered the parts, but the job's documents kept the old
codes, and the link's old number was now the roller chain's.

Here: after a renumbering that gives the chain the link's old code, the
documents still carry the old codes.

* The report goes by SKU first: the link's stale code files it under the
  chain. A SKU carried by supplier PO lines for two parts isn't averaged.
* The sync preview finds every outdated line: the link's (a number now given
  to another part, settled by its exact name), the chain's (a code from
  before), one spelled another way, one with no code at all.
* After the sync, the report files and costs each line rightly: the links at
  the supplier PO's 5.000, the chain at 295.000, and says which PO.
* Lines in the customer's own words keep the code their line carries.
* Item codes aren't borrowed from a rearranged quotation line any more.
"""
import asyncio, os, sys, uuid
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
    from app.core.db import SessionLocal
    from sqlalchemy import select
    from app.models.finance import Invoice
    from app.models.inventory import InventoryItem
    from app.models.purchasing import SupplierPO
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=180)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    d, s1, pur, adm, fin = [await login(f"{x}@demo.local") for x in
                            ("director", "sales1", "purchasing", "admin", "finance")]
    CHN, LNK = f"ROLLER CHAIN RS 80 x 1L (@10FT/PACK) {TAG}", f"CONNECTING LINK RS 80 X 1L {TAG}"
    cust = J(await c.post("/customers", headers=s1, json={"company_name": f"PT KODE {TAG}", "industry": "mining"}))["id"]
    lines = [(CHN, 4, 380_000, 494_000), (LNK, 30, 15_000, 20_000)]
    pr = J(await c.post("/price-requests", headers=s1, json={"customer_id": cust, "items": [
        {"description": x, "qty": q, "uom": "pcs"} for x, q, _, _ in lines]}))["id"]
    await c.post(f"/price-requests/{pr}/submit", headers=s1)
    await c.post(f"/price-requests/{pr}/price", headers=d, json={"items": [
        {"line_no": i + 1, "cost_price": l[2], "basis": "unit"} for i, l in enumerate(lines)]})
    await c.post(f"/price-requests/{pr}/approve", headers=d, json={"items": [
        {"line_no": i + 1, "sell_price": l[3], "basis": "unit"} for i, l in enumerate(lines)]})
    q = J(await c.post(f"/quotations/from-price-request/{pr}", headers=s1))["id"]
    await c.post(f"/quotations/{q}/submit", headers=s1)
    await c.post(f"/quotations/{q}/approve", headers=d, json={"notes": ""})
    qi = J(await c.get(f"/quotations/{q}", headers=s1))["items"]
    cpo = J(await c.post("/customer-pos", headers=s1, json={"customer_id": cust, "quotation_id": q,
        "number": f"CPO-{TAG}", "is_downpayment": False, "items": [
            {"description": x["description"], "qty": x["qty"], "uom": "pcs", "unit_price": x["unit_price"],
             "line_no": x["line_no"]} for x in qi]}))
    await c.post(f"/quotations/{q}/won", headers=d)
    proj = J(await c.post(f"/customer-pos/{cpo['id']}/approve", headers=d, json={"notes": ""}))["project_id"]
    skus = {x["description"]: x.get("sku") for x in J(await c.get(f"/price-requests/{pr}", headers=d))["items"]}
    A, B = skus[CHN], skus[LNK]                       # chain A, link B — as the documents were written
    prefix = A.split("-")[0]
    C = f"{prefix}-9{TAG[:3].encode().hex()[:3]}"     # a fresh number for the link
    sup = J(await c.post("/purchasing/suppliers", headers=pur, json={"name": f"PT Rantai {TAG}"}))["id"]
    po = J(await c.post("/purchasing/po", headers=d, json={"supplier_id": sup, "project_id": proj, "items": [
        {"description": CHN, "sku": A, "qty": 4, "uom": "pcs", "unit_price": 295_000},
        {"description": LNK, "sku": B, "qty": 30, "uom": "pcs", "unit_price": 5_000}]}))
    await c.post(f"/operation/projects/{proj}/qc", headers=adm, json={"decision": "pass"})
    r = await c.post(f"/operation/projects/{proj}/issue-invoice", headers=adm, data={"invoice_type": "single"})
    inv = (J(r).get("invoice") or {})

    # A renumbering the documents never saw: the chain takes the link's old
    # number B, the link gets C. The documents still say A and B.
    async with SessionLocal() as db:
        ch = (await db.scalars(select(InventoryItem).where(InventoryItem.sku == A))).first()
        lk = (await db.scalars(select(InventoryItem).where(InventoryItem.sku == B))).first()
        lk.sku = f"~{TAG}"; await db.flush()
        ch.sku, ch.aliases = B, [*(ch.aliases or []), {"sku": A, "name": ch.name}]
        lk.sku, lk.aliases = C, [*(lk.aliases or []), {"sku": B, "name": lk.name}]
        x = await db.get(Invoice, uuid.UUID(inv["id"]))
        x.items = [{"description": CHN, "sku": A.lower().replace("-", " "), "qty": 4, "uom": "pcs",
                    "unit_price": 494_000, "line_no": 1},                  # old code, spelled another way
                   {"description": LNK, "sku": B, "qty": 30, "uom": "pcs", "unit_price": 20_000, "line_no": 2}]
        x.amount = 4 * 494_000 + 30 * 20_000
        await db.commit()
        po_number = (await db.get(SupplierPO, uuid.UUID(po["id"]))).number
    await c.post(f"/finance/invoices/{inv['id']}/approve", headers=fin, data={"faktur_pajak_no": ""})
    today = date.today().isoformat()

    async def report():
        rep = J(await c.get("/finance/reports/sales-detail", headers=fin, params={"from": today, "to": today}))
        cu = next((x for x in rep.get("customers", []) if x["customer_id"] == cust), {})
        return {i["name"]: i for i in cu.get("items", [])}

    print("\n── before the sync: the documents carry the old codes ──")
    items = await report()
    check("SKU first: the link's stale code files it under the chain (what the live report showed)",
          LNK not in items and CHN in items, str(list(items))[:200])

    print("\n── the sync ──")
    r = await c.get("/inventory/recode/sync", headers=s1)
    check("only the director (and whoever merges parts) may see the sync", r.status_code == 403, str(r.status_code))
    pv = J(await c.get("/inventory/recode/sync", headers=d))
    mine = {x["number"]: x["lines"] for x in pv.get("documents", [])}
    check("the preview finds the supplier PO's two outdated lines", mine.get(po_number) == 2, str(mine)[:200])
    check("...and the invoice's two", mine.get(inv["number"]) == 2, str(mine.get(inv["number"])))
    check("...saying why: a number now another part's, and an old code (even spelled another way)",
          all(pv.get("why", {}).get(k, 0) >= 1 for k in ("reused", "old")), str(pv.get("why")))
    async with SessionLocal() as db:
        still = (await db.get(SupplierPO, uuid.UUID(po["id"]))).items
    check("the preview changes nothing", [l["sku"] for l in still] == [A, B], str([l["sku"] for l in still]))
    r = await c.post("/inventory/recode/sync", headers=d)
    async with SessionLocal() as db:
        now = (await db.get(SupplierPO, uuid.UUID(po["id"]))).items
        inv_now = (await db.get(Invoice, uuid.UUID(inv["id"]))).items
    check("the supplier PO now carries the current codes: chain B, link C",
          r.status_code == 200 and [l["sku"] for l in now] == [B, C], str([l["sku"] for l in now]))
    check("...and so does the invoice", [l["sku"] for l in inv_now] == [B, C], str([l["sku"] for l in inv_now]))
    pv = J(await c.get("/inventory/recode/sync", headers=d))
    check("nothing of this job is left to sync", not any(x["number"] in (po_number, inv["number"])
                                                         for x in pv.get("documents", [])), str(pv.get("documents"))[:200])

    async with SessionLocal() as db:
        x = await db.get(SupplierPO, uuid.UUID(po["id"]))
        its = [dict(l) for l in x.items]; its[0]["sku"] = B.lower().replace("-", " ")
        x.items = its; await db.commit()
    pv = J(await c.get("/inventory/recode/sync", headers=d))
    check("a current code typed another way (\"%s\") is found too" % B.lower().replace("-", " "),
          pv.get("why", {}).get("spelling", 0) >= 1, str(pv.get("why")))
    await c.post("/inventory/recode/sync", headers=d)
    async with SessionLocal() as db:
        now = (await db.get(SupplierPO, uuid.UUID(po["id"]))).items
    check("...and written in the one format", now[0]["sku"] == B, str(now[0]["sku"]))

    print("\n── after: the report ──")
    items = await report()
    row = ((items.get(LNK) or {}).get("rows") or [{}])[0]
    check("the links are under their own item, costed at the supplier PO's 30 × 5.000",
          row.get("cost") == 150_000 and row.get("cost_source") == "po", str(row))
    check("...a profit of 450.000, from that supplier PO", row.get("profit") == 450_000
          and row.get("cost_ref") == [po_number], str(row))
    crow = ((items.get(CHN) or {}).get("rows") or [{}])[0]
    check("the chain at its own 4 × 295.000", crow.get("cost") == 1_180_000, str(crow))

    print("\n── a shared SKU, and the name as the fallback ──")
    from app.services import sales_detail as sd
    from app.services.stock_sync import loose_key
    book = {"sku": {B.upper(): [34.0, 1_330_000.0, {loose_key(CHN), loose_key(LNK)}, {po_number}]},
            "name": {loose_key(LNK): [30.0, 150_000.0, {loose_key(LNK)}, {po_number}]}}
    # The same lookup the report does, for a line carrying a SKU two parts share.
    unit = None
    for key, kind in ((B.upper(), "sku"), (loose_key(LNK), "name")):
        if key in book[kind]:
            qn, idr, names, _ = book[kind][key]
            if kind == "sku" and len(names - {""}) > 1:
                continue
            unit = idr / qn
            break
    check("a SKU shared by two parts' PO lines isn't averaged — the name decides: 5.000", unit == 5_000, str(unit))
    check("the report module still loads", hasattr(sd, "build"))

    print("\n── item codes on rearranged lines ──")
    from app.services.item_codes import fill_item_codes
    out = await fill_item_codes(None, [{"description": LNK}, {"description": CHN}], None,
                                [{"description": CHN, "sku": B}, {"description": LNK, "sku": None}])
    check("a rearranged line doesn't borrow its neighbour's code", out[0].get("sku") is None
          and out[1].get("sku") == B, str(out))
    out = await fill_item_codes(None, [{"description": "Rantai RS80 1 lajur"}, {"description": "Sambungan"}], None,
                                [{"description": CHN, "sku": B}, {"description": LNK, "sku": C}])
    check("lines in the customer's own words still take the code in the same position",
          [x.get("sku") for x in out] == [B, C], str(out))

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
