"""The salesperson's home page, "My day".

* Its figures equal the salesperson's line on the director's cockpit.
* Today's follow-ups: a quote going cold, a reminder due, a priced request
  with no quotation, and an invoice due within 7 days each put the customer
  on the list; logging contact takes the customer off it, closes the
  reminder, and resets the going-cold clock.
* An installed part due within 3 weeks shows; one due later doesn't.
* A salesperson sees only their own customers; purchasing can't open it; the
  director must name whose day to see.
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


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    from app.main import app
    from app.core.db import SessionLocal
    from app.models.crm import Customer, CustomerSitePart, Reminder
    from app.models.finance import Invoice
    from app.models.price_request import PriceRequest
    from app.models.quotation import Quotation
    from app.models.user import User
    from app.api.v1.endpoints.sales_home import parse_life_months
    from sqlalchemy import select

    check("life '12 months' / '1 tahun' / '6 bulan' / '8 minggu' read as months",
          parse_life_months("12 months") == 12 and parse_life_months("1 tahun") == 12
          and parse_life_months("6 bulan") == 6 and round(parse_life_months("8 minggu"), 1) == 1.8
          and parse_life_months("") is None and parse_life_months("—") is None)

    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=120)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    s1, s2, d, pur = (await login("sales1@demo.local"), await login("sales2@demo.local"),
                      await login("director@demo.local"), await login("purchasing@demo.local"))

    now = datetime.now(UTC)
    today = date.today()
    async with SessionLocal() as db:
        sales1 = await db.scalar(select(User).where(User.email == "sales1@demo.local"))
        cold = Customer(company_name=f"PT MYDAY COLD {TAG}", industry="mining", sales_pic_id=sales1.id,
                        stage="quotation", pic_name="Pak Test", whatsapp="081200000001")
        rem = Customer(company_name=f"PT MYDAY REM {TAG}", industry="mining", sales_pic_id=sales1.id, stage="quotation")
        pr_c = Customer(company_name=f"PT MYDAY PR {TAG}", industry="mining", sales_pic_id=sales1.id, stage="quotation")
        inv_c = Customer(company_name=f"PT MYDAY INV {TAG}", industry="mining", sales_pic_id=sales1.id, stage="quotation")
        db.add_all([cold, rem, pr_c, inv_c]); await db.flush()
        q = Quotation(number=f"QT-MYDAY-{TAG}", customer_id=cold.id, sales_pic_id=sales1.id,
                      status="approved", total=77_000_000, created_at=now - timedelta(days=20))
        r = Reminder(customer_id=rem.id, user_id=sales1.id, kind="follow_up", status="pending",
                     due_at=now - timedelta(hours=1), message=f"Ask about the drawing {TAG}")
        pr = PriceRequest(number=f"PR-MYDAY-{TAG}", customer_id=pr_c.id, sales_pic_id=sales1.id, status="approved",
                          items=[{"description": "Chain"}], approved_at=now - timedelta(days=1))
        inv = Invoice(number=f"INV-MYDAY-{TAG}", customer_id=inv_c.id, total=50_000_000, amount=50_000_000,
                      status="issued", due_date=today + timedelta(days=3))
        due_part = CustomerSitePart(customer_id=cold.id, station="Feeder", part=f"Chain {TAG}",
                                    life_time="12 bulan", last_change=today - timedelta(days=355))
        later_part = CustomerSitePart(customer_id=cold.id, station="Reclaimer", part=f"Sprocket {TAG}",
                                      life_time="12 months", last_change=today - timedelta(days=100))
        db.add_all([q, r, pr, inv, due_part, later_part])
        await db.commit()
        ids = {"cold": str(cold.id), "rem": str(rem.id), "pr": str(pr_c.id), "inv": str(inv_c.id),
               "q": str(q.id), "r": r.id, "sales1": str(sales1.id)}

    r = await c.get("/dashboard/sales", headers=s1)
    check("My day loads for a salesperson", r.status_code == 200, r.text[:200])
    h = r.json()
    check("…and it's their own day", h["person"]["id"] == ids["sales1"])

    # ── Same numbers as the director's cockpit ──
    cockpit = (await c.get("/dashboard/director", headers=d, params={"limit": 1000})).json()
    line = next(t for t in cockpit["team"] if t["id"] == ids["sales1"])
    check("their line matches the director's sales-team table", h["line"] == line, f"{h['line']} vs {line}")
    near = lambda a, b: abs((a or 0) - (b or 0)) < 0.01
    check("won this month: the list adds up to the target card",
          near(sum(x["value"] for x in h["won"]), h["target"]["won"]) and near(h["target"]["won"], line["won_mtd"]))
    check("with customer: the list adds up to the director's pipeline figure",
          near(sum(x["total"] for x in h["with_customer"]), line["pipeline"]) and len(h["with_customer"]) == line["open_quotes"])
    check("going cold: the list matches the director's going-cold figure",
          len(h["going_cold"]) == line["going_cold"] and near(h["going_cold_value"], line["going_cold_value"]))
    st = h["stages"]
    check("each pipeline stage counts its list",
          st["requests"]["n"] == len(h["requests"]) and st["drafts"]["n"] == len(h["drafts"])
          and st["awaiting"]["n"] == len(h["awaiting"]) and near(st["drafts"]["value"], sum(x["total"] for x in h["drafts"])))

    # ── Today's follow-ups ──
    fu = {x["customer_id"]: x for x in h["followups"]}
    kinds = lambda cid: [x["kind"] for x in fu.get(cid, {}).get("reasons", [])]  # noqa: E731
    check("a quote 20 days without contact puts its customer on the list", "going_cold" in kinds(ids["cold"]), str(fu.get(ids["cold"])))
    check("…with the contact details for WhatsApp and Call",
          fu.get(ids["cold"], {}).get("whatsapp") == "081200000001" and fu[ids["cold"]]["pic"] == "Pak Test")
    check("a follow-up reminder due today does", "reminder" in kinds(ids["rem"]))
    check("a priced request with no quotation does", "ready_to_quote" in kinds(ids["pr"]))
    check("an invoice due in 3 days does", "invoice" in kinds(ids["inv"]))
    check("the price request counts as ready in the pipeline", st["requests"]["ready"] >= 1)

    # Done = log contact on the customer.
    for cid in (ids["cold"], ids["rem"]):
        r = await c.post(f"/customers/{cid}/activities", headers=s1,
                         json={"type": "call", "direction": "outbound", "notes": "Spoke to them", "meta": {"source": "my_day"}})
        check(f"Done logs the contact ({'cold' if cid == ids['cold'] else 'reminder'})", r.status_code == 201, r.text[:200])
    h2 = (await c.get("/dashboard/sales", headers=s1)).json()
    left = {x["customer_id"] for x in h2["followups"]}
    check("after Done, those customers leave today's list", ids["cold"] not in left and ids["rem"] not in left)
    check("…the others stay", ids["pr"] in left and ids["inv"] in left)
    check("…the going-cold quote is warm again", not any(x["id"] == ids["q"] for x in h2["going_cold"]))
    check("…and the count of contacts today went up", h2["done_today"] >= h["done_today"] + 2)
    async with SessionLocal() as db:
        rr = await db.get(Reminder, ids["r"])
        check("…and the reminder due today is closed", rr.status != "pending", rr.status)

    # ── Replacements ──
    parts = {x["part"]: x for x in h["replacements"]}
    check("a part due within 3 weeks shows, with a price-request link",
          f"Chain {TAG}" in parts and parts[f"Chain {TAG}"]["link"] == f"/price-requests?customer={ids['cold']}")
    check("a part due months from now doesn't", f"Sprocket {TAG}" not in parts)

    # ── Who sees what ──
    other = (await c.get("/dashboard/sales", headers=s2)).json()
    check("another salesperson doesn't see these customers",
          not any(x["customer_id"] in ids.values() for x in other["followups"])
          and not any(x["id"] == ids["q"] for x in other["with_customer"]))
    check("purchasing can't open My day", (await c.get("/dashboard/sales", headers=pur)).status_code == 403)
    check("the director must say whose day", (await c.get("/dashboard/sales", headers=d)).status_code == 400)
    rd = await c.get("/dashboard/sales", headers=d, params={"rep": ids["sales1"]})
    check("…and with ?rep= sees that salesperson's", rd.status_code == 200 and rd.json()["person"]["id"] == ids["sales1"])
    rs = await c.get("/dashboard/sales", headers=s2, params={"rep": ids["sales1"]})
    check("a salesperson asking for a colleague still gets their own", rs.json()["person"]["id"] != ids["sales1"])

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
