"""Items import with "change the code of parts already here".

* A row whose name is a part already in Inventory (exactly, or with spacing
  and punctuation ignored) gives that part the file's code instead of
  creating a second part; without the box ticked nothing is re-coded.
* Quotation lines using the old code follow it; the old code stays on the part
  as an alias; the part's stock is left as it was.
* A part already carrying the file's code is "already here", and a second run
  changes nothing.
"""
import asyncio, io, os, sys, uuid
os.environ.update(DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:55432/transmisi_test",
    APP_ENV="dev", DEMO_SEED_PASSWORD="test-pass-123",
    STORAGE_LOCAL_DIR="/tmp/storage_test", JWT_SECRET="e2e-test-secret")
sys.path.insert(0, "/home/user/Gay-boy-/backend")
import httpx, logging; logging.disable(logging.INFO)
TAG = uuid.uuid4().hex[:5].upper()
PASS, FAIL = [], []
def check(n, c, d=""):
    (PASS if c else FAIL).append(n); print(("  PASS " if c else "  FAIL ")+n+(f"  [{d}]" if d and not c else ""))


def workbook(rows):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.append(["Kode Barang", "Nama Barang", "Jenis Barang", "Satuan", "Kuantitas Saldo Awal", "Harga Beli"])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO(); wb.save(buf); return buf.getvalue()


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    from app.main import app
    from app.core.db import SessionLocal
    from app.models.crm import Customer
    from app.models.inventory import InventoryItem
    from app.models.quotation import Quotation, QuotationItem
    from app.services.stock_sync import ItemIndex
    from sqlalchemy import func, select

    exact, loose, same, new = (f"ROLLER CHAIN {TAG} SOLID BUSHING", f"Split Pin 8x80, P/N 17 {TAG}",
                               f"RANTAI {TAG}", f"WIRE MESH {TAG}")
    async with SessionLocal() as db:
        a = InventoryItem(sku=f"STK-R{TAG}", name=exact, uom="roll", current_stock=3)
        b = InventoryItem(sku=f"GPM-R{TAG}", name=loose, uom="pcs")
        c = InventoryItem(sku=f"14{TAG}", name=same, uom="roll")
        cu = Customer(company_name=f"PT RECODE {TAG}", industry="x", stage="won")
        db.add_all([a, b, c, cu]); await db.flush()
        q = Quotation(number=f"QT-RECODE-{TAG}", customer_id=cu.id, status="draft", total=1)
        db.add(q); await db.flush()
        db.add(QuotationItem(quotation_id=q.id, line_no=1, sku=a.sku, description=exact, qty=1, unit_price=1))
        await db.commit()
        ids = {"a": a.id, "b": b.id, "q": q.id, "old": a.sku}

    data = workbook([
        [f"11{TAG}", exact, "INV", "ROL", 4, 581154],
        [f"1404 U GPM {TAG}", f"SPLIT PIN 8 X 80  P/N 17 {TAG}", "INV", "PCS", 10, 9125],
        [f"14{TAG}", same, "INV", "ROL", 10, 80400],
        [f"15{TAG}", new, "INV", "MTR", 90, 1128509.44],
    ])
    cl = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=300)
    r = await cl.post("/auth/login", json={"email": "director@demo.local", "password": "test-pass-123"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    up = lambda: {"file": ("stok.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}

    off = (await cl.post("/imports/items/preview", headers=h, files=up())).json()
    check("without the box nothing is re-coded", "recode" not in off["counts"], off["counts"])
    p = (await cl.post("/imports/items/preview", headers=h, files=up(), data={"recode": "true"})).json()
    rows = {x["sku"]: x for x in p["rows"]}
    check("an exact-name part is to be re-coded", rows[f"11{TAG}"]["action"] == "recode"
          and rows[f"11{TAG}"]["current_sku"] == ids["old"], rows[f"11{TAG}"])
    check("…so is one whose name differs only in spacing and punctuation",
          rows[f"1404 U GPM {TAG}"]["action"] == "recode", rows[f"1404 U GPM {TAG}"])
    check("a part already carrying the file's code is already here", rows[f"14{TAG}"]["action"] == "existing")
    check("a part not in the system is created", rows[f"15{TAG}"]["action"] == "create")

    r = await cl.post("/imports/items/commit", headers=h, files=up(),
                      data={"recode": "true", "limit": "100", "confirm": "IMPORT"})
    d = r.json()
    check("the import re-codes two and creates one", r.status_code == 200 and d.get("recoded") == 2
          and d.get("created") == 1, str(d)[:200])
    async with SessionLocal() as db:
        a = await db.get(InventoryItem, ids["a"]); b = await db.get(InventoryItem, ids["b"])
        lines = (await db.scalars(select(QuotationItem).where(QuotationItem.quotation_id == ids["q"]))).all()
        check("the parts carry the file's codes", a.sku == f"11{TAG}" and b.sku == f"1404 U GPM {TAG}", f"{a.sku} | {b.sku}")
        check("…keep the old code as an alias", any(x.get("sku") == ids["old"] for x in a.aliases or []))
        check("…and keep their stock", float(a.current_stock) == 3, a.current_stock)
        check("the quotation line follows the new code", [x.sku for x in lines] == [f"11{TAG}"], [x.sku for x in lines])
        n = await db.scalar(select(func.count()).select_from(InventoryItem).where(InventoryItem.name == exact))
        check("no second copy of the part", n == 1, n)
        idx = ItemIndex((await db.scalars(select(InventoryItem))).all())
        check("a line typed with the old code still lands on the part", (idx.find(ids["old"]) or a).id == a.id
              and idx.find(ids["old"]) is not None)
    p2 = (await cl.post("/imports/items/preview", headers=h, files=up(), data={"recode": "true"})).json()
    check("running it again changes nothing", set(p2["counts"]) == {"existing"}, p2["counts"])

    # ── Same part, other words: suggested, then linked by hand ─────────────
    import json
    NM = "".join(chr(65 + int(c, 16)) for c in TAG)  # letters only: no stray sizes
    async with SessionLocal() as db:
        j = InventoryItem(sku=f"STK-J{NM}", name=f"ROLLER CHAIN 415S {NM}", uom="roll", current_stock=7)
        k = InventoryItem(sku=f"STK-K{NM}", name=f"COTTER PIN SS 8X80MM {NM}", uom="pcs")
        m = InventoryItem(sku=f"STK-M{NM}", name=f"BOLT M20 {NM}", uom="pcs")
        db.add_all([j, k, m]); await db.commit()
        J, K, M = str(j.id), str(k.id), str(m.id)
    data2 = workbook([
        [f"21{NM}", f"RANTAI 415S {NM}", "INV", "ROL", 10, 80400],          # row 2: other words
        [f"22{NM}", f"SPLIT PIN 8 X 80 {NM}", "INV", "PCS", 10, 9125],      # row 3: other words
        [f"23{NM}", f"BOLT M20 {NM}", "INV", "PCS", 5, 1000],               # row 4: same name
        [f"24{NM}", f"CONVEYOR ROLLER {NM}", "INV", "PCS", 1, 1],           # row 5: link to M too
    ])
    up2 = lambda: {"file": ("stok2.xlsx", data2, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    p = (await cl.post("/imports/items/preview", headers=h, files=up2(), data={"recode": "true"})).json()
    r2 = {x["row_no"]: x for x in p["rows"]}
    check("a part named in other words is not linked automatically", r2[2]["action"] == "create")
    check("…but it is suggested, best first", (r2[2]["suggestions"] or [{}])[0].get("id") == J, r2[2]["suggestions"])
    check("jargon is read across: split pin ↔ cotter pin is suggested",
          any(x["id"] == K for x in r2[3]["suggestions"]), r2[3]["suggestions"])
    links = {"2": J, "3": K, "4": "new", "5": M}
    p = (await cl.post("/imports/items/preview", headers=h, files=up2(),
                       data={"recode": "true", "matches": json.dumps(links)})).json()
    r2 = {x["row_no"]: x for x in p["rows"]}
    check("linked by hand, the row re-codes that part",
          r2[2]["action"] == "recode" and r2[2]["item_id"] == J and r2[2]["manual"]
          and r2[3]["action"] == "recode" and r2[3]["item_id"] == K)
    check("'add as new' overrides a same-name match", r2[4]["action"] == "create", r2[4]["action"])
    check("…so the part it matched can be linked to another row", r2[5]["action"] == "recode"
          and r2[5]["item_id"] == M, r2[5])
    clash = {"2": J, "3": J}
    p = (await cl.post("/imports/items/preview", headers=h, files=up2(),
                       data={"recode": "true", "matches": json.dumps(clash)})).json()
    r3 = {x["row_no"]: x for x in p["rows"]}
    check("one part can't be linked to two rows", r3[2]["action"] == "recode"
          and r3[3]["action"] == "duplicate_in_file", (r3[2]["action"], r3[3]["action"]))
    r = await cl.post("/imports/items/commit", headers=h, files=up2(),
                      data={"recode": "true", "matches": json.dumps(links), "limit": "100", "confirm": "IMPORT"})
    d = r.json()
    async with SessionLocal() as db:
        j = await db.get(InventoryItem, uuid.UUID(J)); k = await db.get(InventoryItem, uuid.UUID(K))
        m = await db.get(InventoryItem, uuid.UUID(M))
        check("importing follows the links: the linked parts take the file's codes",
              (j.sku, k.sku, m.sku) == (f"21{NM}", f"22{NM}", f"24{NM}"), (j.sku, k.sku, m.sku, str(d)[:200]))
        check("…and keep their stock", float(j.current_stock) == 7)
        n = await db.scalar(select(func.count()).select_from(InventoryItem).where(InventoryItem.sku == f"23{NM}"))
        check("the row marked new came in as a new part", n == 1, n)

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        sys.exit(1)

asyncio.run(main())
