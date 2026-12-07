"""Jobs filled from stock: the shorter road.

* Job S is wholly from stock. The job says so (not to sales), purchasing
  isn't told to source it, and the logistics card asks for no supplier
  documents: a date and "Pick from stock", which opens a pick list instead
  of a receiving work order. Ticking every line completes it.
* Job M is mixed: one line from stock, one bought. Its logistics card still
  wants the supplier's papers. The stock part can be picked, pass its own QC
  and go out first on a delivery order carrying only the held goods — and
  that shipment being delivered doesn't count as the job delivered.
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
    from app.models.inventory import InventoryItem
    from app.models.operation import DeliveryOrder, Project
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=180)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    d, s1, pur, adm = [await login(f"{x}@demo.local") for x in ("director", "sales1", "purchasing", "admin")]
    A, B = f"CHAIN RS80 {TAG}", f"BEARING UCP212 {TAG}"
    cust = J(await c.post("/customers", headers=s1, json={"company_name": f"PT JOB {TAG}", "industry": "mining"}))["id"]

    async def shelf(sku, name, qty, cost):
        async with SessionLocal() as db:
            it = (await db.scalars(select(InventoryItem).where(InventoryItem.sku == sku))).first()
            if it is None:
                it = InventoryItem(sku=sku, name=name, uom="pcs"); db.add(it)
            it.current_stock, it.unit_cost, it.cost_currency, it.location = qty, cost, "IDR", "Rack B-2"
            await db.commit()

    async def job(lines, holds, n):
        pr = J(await c.post("/price-requests", headers=s1, json={"customer_id": cust,
            "items": [{"description": x, "qty": q, "uom": "pcs"} for x, q in lines]}))["id"]
        await c.post(f"/price-requests/{pr}/submit", headers=s1)
        p = J(await c.get(f"/price-requests/{pr}", headers=d))
        for (no, qty, stock, cost) in holds:
            await shelf(p["items"][no - 1]["sku"], lines[no - 1][0], stock, cost)
            r = await c.post("/inventory/allocations", headers=pur, json={"price_request_id": pr, "line_no": no, "qty": qty})
            assert r.status_code == 200, why(r)
        await c.post(f"/price-requests/{pr}/price", headers=pur, json={"items": [
            {"line_no": i + 1, "cost_price": 100_000, "basis": "unit"} for i in range(len(lines))]})
        await c.post(f"/price-requests/{pr}/approve", headers=d, json={"items": [
            {"line_no": i + 1, "sell_price": 150_000, "basis": "unit"} for i in range(len(lines))]})
        q = J(await c.post(f"/quotations/from-price-request/{pr}", headers=s1))["id"]
        await c.post(f"/quotations/{q}/submit", headers=s1)
        await c.post(f"/quotations/{q}/approve", headers=d, json={"notes": ""})
        qi = J(await c.get(f"/quotations/{q}", headers=s1))["items"]
        cpo = J(await c.post("/customer-pos", headers=s1, json={"customer_id": cust, "quotation_id": q,
            "number": f"CPO-{n}-{TAG}", "is_downpayment": False, "items": [
                {"description": x["description"], "qty": x["qty"], "uom": "pcs", "unit_price": x["unit_price"],
                 "line_no": i + 1} for i, x in enumerate(qi)]}))
        await c.post(f"/quotations/{q}/won", headers=d)
        proj = J(await c.post(f"/customer-pos/{cpo['id']}/approve", headers=d, json={"notes": ""}))["project_id"]
        return proj, p

    print("\n── job S: wholly from stock ──")
    ps, prs = await job([(A, 2)], [(1, 2, 3, 250_000)], "S")
    full = J(await c.get(f"/operation/projects/{ps}/full", headers=d))["project"]
    check("the job knows it's from stock", full.get("stock_source") == "stock", str(full.get("stock_source")))
    sfull = J(await c.get(f"/operation/projects/{ps}/full", headers=s1))
    check("...sales isn't told", "stock_source" not in (sfull.get("project") or {}), str((sfull.get("project") or {}).keys())[:200])
    notes = J(await c.get("/notifications", headers=pur))
    items = notes.get("items", []) if isinstance(notes, dict) else []
    check("purchasing isn't told to source it", not any(i.get("id") == f"project-new:{ps}" for i in items),
          str([i.get("id") for i in items if str(i.get("id", "")).startswith("project-new")])[:200])
    await c.post(f"/operation/projects/{ps}/skip-drawing", headers=d, json={"reason": "catalogue part"})
    lg = J(await c.patch(f"/operation/projects/{ps}/logistics", headers=pur, json={}))
    check("no supplier documents are asked for", lg.get("from_stock") is True and lg.get("required_docs") == []
          and lg.get("docs_approved") is True, str(lg)[:250])
    r = await c.post(f"/operation/projects/{ps}/confirm-delivery", headers=pur)
    check("picking needs the date to deliver first", r.status_code == 409 and "date" in why(r), f"{r.status_code} {why(r)}")
    await c.patch(f"/operation/projects/{ps}/logistics", headers=pur, json={"est_delivery_date": "2026-12-20"})
    r = await c.post(f"/operation/projects/{ps}/confirm-delivery", headers=pur)
    b = J(r)
    check("Pick from stock opens a pick list, not a receiving work order",
          r.status_code == 200 and b.get("receiving_work_order") is None and (b.get("pick_work_order") or {}).get("code", "").endswith("-PICK"),
          f"{r.status_code} {str(b)[:200]}")
    full = J(await c.get(f"/operation/projects/{ps}/full", headers=d))
    check("...and the job moves on to picking (production)", full["project"]["status"] == "production", full["project"]["status"])
    check("...with only the pick list on the board", [w["stage"] for w in full.get("work_orders", [])] == ["warehousing"],
          str([w["stage"] for w in full.get("work_orders", [])]))
    pk = J(await c.get(f"/operation/projects/{ps}/picking", headers=adm))
    ln = (pk.get("lines") or [{}])[0]
    check("the pick list names the item, where it sits and how many", ln.get("location") == "Rack B-2"
          and ln.get("qty") == 2 and ln.get("picked") is False, str(ln))
    r = await c.get(f"/operation/projects/{ps}/picking", headers=s1)
    check("sales can't open the pick list", r.status_code == 403, str(r.status_code))
    pk = J(await c.post(f"/operation/projects/{ps}/picking", headers=adm, json={"all": True}))
    check("ticking every line completes the pick list", all(l["picked"] for l in pk.get("lines", []))
          and (pk.get("work_order") or {}).get("completed_at"), str(pk)[:200])
    pk = J(await c.post(f"/operation/projects/{ps}/picking", headers=adm,
                        json={"allocation_ids": [ln["allocation_id"]], "picked": False}))
    check("unticking reopens it", not (pk.get("work_order") or {}).get("completed_at"), str(pk.get("work_order")))
    r = await c.post(f"/operation/projects/{ps}/qc", headers=adm, json={"decision": "pass", "part": "stock"})
    check("a job wholly from stock has no separate stock part to QC", r.status_code == 409, f"{r.status_code} {why(r)}")
    r = await c.post(f"/operation/projects/{ps}/qc", headers=adm, json={"decision": "pass"})
    check("full QC as usual", r.status_code == 200 and J(r).get("status") == "qc", f"{r.status_code} {why(r)}")
    r = await c.post(f"/operation/projects/{ps}/delivery-order", headers=adm)
    check("...and the delivery order follows", r.status_code == 201, f"{r.status_code} {why(r)}")

    print("\n── job M: mixed ──")
    pm, prm = await job([(A, 1), (B, 2)], [(1, 1, 3, 250_000)], "M")
    full = J(await c.get(f"/operation/projects/{pm}/full", headers=d))["project"]
    check("the job knows it's mixed", full.get("stock_source") == "mixed", str(full.get("stock_source")))
    notes = J(await c.get("/notifications", headers=pur))
    items = notes.get("items", []) if isinstance(notes, dict) else []
    check("...and purchasing is still told to source it — part of it is bought",
          any(i.get("id") == f"project-new:{pm}" for i in items),
          str([i.get("id") for i in items if str(i.get("id", "")).startswith("project-new")])[:200])
    await c.post(f"/operation/projects/{pm}/skip-drawing", headers=d, json={"reason": "catalogue part"})
    lg = J(await c.patch(f"/operation/projects/{pm}/logistics", headers=pur, json={}))
    check("the bought part still needs its supplier documents", lg.get("from_stock") is False
          and [x["key"] for x in lg.get("required_docs", [])] == ["invoice", "packing_list"], str(lg)[:200])
    r = await c.post(f"/operation/projects/{pm}/delivery-order", headers=adm)
    check("nothing goes out before any QC", r.status_code == 409, f"{r.status_code} {why(r)}")
    r = await c.post(f"/operation/projects/{pm}/pick-stock", headers=pur)
    check("purchasing opens the pick list for the stock part now", r.status_code == 200 and J(r).get("created"), f"{r.status_code} {why(r)}")
    r = await c.post(f"/operation/projects/{pm}/qc", headers=pur, json={"decision": "pass", "part": "stock"})
    check("purchasing can't record QC", r.status_code == 403, str(r.status_code))
    r = await c.post(f"/operation/projects/{pm}/qc", headers=adm, json={"decision": "pass", "part": "stock"})
    full = J(await c.get(f"/operation/projects/{pm}/full", headers=d))["project"]
    check("the stock part passes its own QC, without moving the job", r.status_code == 200
          and full.get("stock_qc_passed_at") and not full.get("qc_passed_at") and full["status"] == "drawing_approved",
          f"{r.status_code} {full.get('status')} {full.get('qc_passed_at')}")
    pf = J(await c.get(f"/operation/projects/{pm}/delivery-order/prefill", headers=adm))
    qtys = [(x["description"], x["qty"]) for x in pf.get("items", [])]
    check("the delivery order form offers only the stock part", pf.get("stock_part") is True
          and qtys == [(A, 1), (B, 0)], str(qtys))
    r = await c.post(f"/operation/projects/{pm}/delivery-order", headers=adm,
                     json={"items": [{"description": B, "qty": 1, "uom": "pcs"}]})
    check("a bought line can't go ahead of the whole job's QC", r.status_code == 409 and "stock" in why(r), f"{r.status_code} {why(r)}")
    r = await c.post(f"/operation/projects/{pm}/delivery-order", headers=adm)
    do = (J(r).get("delivery_order") or {})
    check("the stock part goes out on its own delivery order", r.status_code == 201
          and [(i["description"], i["qty"]) for i in do.get("items", [])] == [(A, 1)], f"{r.status_code} {str(do)[:200]}")
    full = J(await c.get(f"/operation/projects/{pm}/full", headers=d))["project"]
    check("...remembered as sent ahead", full.get("stock_first_dos") == [do.get("number")], str(full.get("stock_first_dos")))
    async with SessionLocal() as db:
        x = (await db.scalars(select(DeliveryOrder).where(DeliveryOrder.number == do["number"]))).first()
        x.status = "delivered"; await db.commit()
        from app.services.project_stage import delivery_done
        p = await db.get(Project, uuid.UUID(pm))
        done = await delivery_done(db, p)
    check("that shipment delivered isn't the whole job delivered", done is False, str(done))

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
