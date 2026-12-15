"""Home dashboards: the director's cockpit and purchasing's buying desk.

Director:
* An approved quote with no contact for 20 days counts as "going cold" for
  the customer's salesperson; a PDF export doesn't change that; a logged call
  does. A won quote isn't watched at all.
* A job past its promised date is "late" in Projects at risk.
* Salespeople can't open either dashboard.

Purchasing:
* A price request waiting for purchasing is in "to cost".
* Missing work orders: a job at QC with none is red; a job with a supplier PO
  and an estimated delivery date is amber "ready"; without the date it's grey
  "blocked" and says why; a job with no supplier PO is in "jobs to order".
* Purchasing never sees customer names (the director calling the same
  endpoint does).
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
    from app.models.crm import Activity, Customer
    from app.models.operation import Project, WorkOrder
    from app.models.price_request import PriceRequest
    from app.models.purchasing import Supplier, SupplierPO
    from app.models.quotation import Quotation
    from app.models.user import User
    from sqlalchemy import select

    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=120)
    async def login(e):
        r = await c.post("/auth/login", json={"email": e, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    d, pur, s1 = await login("director@demo.local"), await login("purchasing@demo.local"), await login("sales1@demo.local")

    now = datetime.now(UTC)
    today = date.today()
    async with SessionLocal() as db:
        sales1 = await db.scalar(select(User).where(User.email == "sales1@demo.local"))
        cust = Customer(company_name=f"PT DASH {TAG}", industry="mining", sales_pic_id=sales1.id, stage="quotation")
        sup = Supplier(name=f"Dash Supplier {TAG}")
        db.add_all([cust, sup]); await db.flush()
        old = now - timedelta(days=20)
        q_cold = Quotation(number=f"QT-DASH-{TAG}-1", customer_id=cust.id, sales_pic_id=sales1.id,
                           status="approved", total=150_000_000, created_at=old)
        q_won = Quotation(number=f"QT-DASH-{TAG}-2", customer_id=cust.id, sales_pic_id=sales1.id,
                          status="won", total=90_000_000, created_at=old)
        db.add_all([q_cold, q_won])
        db.add(Activity(customer_id=cust.id, user_id=sales1.id, type="export", direction="internal",
                        occurred_at=now, notes="PDF"))
        late = Project(code=f"PRJ-DASH-{TAG}-LATE", customer_id=cust.id, status="production",
                       target_delivery=today - timedelta(days=3), po_value=50_000_000, po_date=today)
        qc_no_wo = Project(code=f"PRJ-DASH-{TAG}-QC", customer_id=cust.id, status="qc")
        # Ready = what "Confirm delivery" itself demands: a delivery date and
        # the supplier's documents approved (a local job still needs them).
        from app.api.v1.endpoints.operation import REQUIRED_DOCS
        ready = Project(code=f"PRJ-DASH-{TAG}-RDY", customer_id=cust.id, status="drawing_approved",
                        est_delivery_date=today + timedelta(days=20), delivery_mode="local",
                        import_docs={f"{k}@{sup.id}": {"collected": True, "attachment_id": str(uuid.uuid4()),
                                                        "status": "approved"} for k in REQUIRED_DOCS["local"]})
        blocked = Project(code=f"PRJ-DASH-{TAG}-BLK", customer_id=cust.id, status="drawing_approved",
                          delivery_mode="local")
        no_po = Project(code=f"PRJ-DASH-{TAG}-NPO", customer_id=cust.id, status="new")
        db.add_all([late, qc_no_wo, ready, blocked, no_po]); await db.flush()
        # The late job already has its work order, so it isn't in the missing list.
        db.add(WorkOrder(project_id=late.id, code=f"WO-{late.code}-RCV", stage="receiving"))
        for i, p in enumerate((ready, blocked)):
            db.add(SupplierPO(number=f"SPO-DASH-{TAG}-{i}", supplier_id=sup.id, project_id=p.id,
                              status="open", total=10_000_000, currency="IDR", items=[]))
        # On another customer: a new price request is contact, and would warm PT DASH up.
        other = Customer(company_name=f"PT DASH OTHER {TAG}", industry="mining", sales_pic_id=sales1.id)
        db.add(other); await db.flush()
        pr = PriceRequest(number=f"PR-DASH-{TAG}", customer_id=other.id, sales_pic_id=sales1.id,
                          status="pending_purchasing", items=[{"description": "Chain"}, {"description": "Sprocket"}])
        db.add(pr)
        await db.commit()
        ids = {"q_cold": str(q_cold.id), "late": str(late.id), "qc": str(qc_no_wo.id), "ready": str(ready.id),
               "blocked": str(blocked.id), "no_po": str(no_po.id), "pr": str(pr.id), "cust": cust.id,
               "sales1": sales1.id}

    # ── Director ──
    r = await c.get("/dashboard/director", headers=d, params={"limit": 1000})
    check("director dashboard loads", r.status_code == 200, r.text[:200])
    dd = r.json()
    me = next((t for t in dd["team"] if t["name"] == "Sales One"), None)
    base_cold = me["going_cold"] if me else None
    from app.api.v1.endpoints.role_dashboards import watched_quotes
    async with SessionLocal() as db:
        wq = {q["id"]: q for q in await watched_quotes(db, datetime.now(UTC))}
    check("an approved quote with no contact for 20 days is going cold",
          ids["q_cold"] in wq and wq[ids["q_cold"]]["days"] >= 14 and wq[ids["q_cold"]]["state"] == "going_cold",
          str(wq.get(ids["q_cold"])))
    check("…a PDF export today did not reset it", wq.get(ids["q_cold"], {}).get("days", 0) >= 14)
    check("a won quote isn't watched", not any(q["number"].endswith(f"{TAG}-2") for q in wq.values()))
    check("…and it counts for the customer's salesperson in the team table", me is not None and base_cold >= 1, str(me))
    risk = {p["id"]: p for p in dd["at_risk"]}
    check("a job past its promised date is late in Projects at risk",
          ids["late"] in risk and risk[ids["late"]]["level"] == "late", str(dd["at_risk"])[:300])
    check("the door counts it", dd["doors"]["projects_at_risk"]["late"] >= 1)

    async with SessionLocal() as db:
        db.add(Activity(customer_id=ids["cust"], user_id=ids["sales1"], type="call", direction="outbound",
                        occurred_at=datetime.now(UTC), notes="Called about the quote"))
        await db.commit()
    async with SessionLocal() as db:
        wq = {q["id"]: q for q in await watched_quotes(db, datetime.now(UTC))}
    dd2 = (await c.get("/dashboard/director", headers=d, params={"limit": 1000})).json()
    me2 = next((t for t in dd2["team"] if t["name"] == "Sales One"), None)
    check("a logged call resets the clock: the quote is warm again",
          wq[ids["q_cold"]]["days"] == 0 and wq[ids["q_cold"]]["state"] == "warm", str(wq[ids["q_cold"]]))
    check("…and the rep's going-cold count drops by one", me2["going_cold"] == base_cold - 1, f"{base_cold} → {me2['going_cold']}")

    # ── Behind the figures: each tile's page adds up to the tile ──
    r = await c.get("/dashboard/director/detail", headers=d)
    check("the figures page loads", r.status_code == 200, r.text[:200])
    det, k = r.json(), dd2["kpis"]
    near = lambda a, b: abs((a or 0) - (b or 0)) < 0.01
    check("won-this-month rows add up to the tile",
          near(sum(x["value"] for x in det["won"] if x["period"] == det["this_period"]), k["won_month"]))
    check("pipeline rows add up to the tile",
          near(sum(x["total"] for x in det["pipeline"]), k["pipeline"]) and len(det["pipeline"]) == k["pipeline_quotes"])
    wins = len([x for x in det["decided"] if x["outcome"] == "won"])
    check("win-rate rows give the tile's rate",
          len(det["decided"]) == k["decided"] and k["win_rate"] == (round(100 * wins / len(det["decided"])) if det["decided"] else None))
    check("cash rows add up to the tile", near(sum(x["amount"] for x in det["cash"]), k["cash_mtd"]))
    check("overdue rows add up to the tile", near(sum(x["left"] for x in det["overdue"]), k["overdue"]))
    check("projects-at-risk page lists every one the door counts",
          len(det["at_risk"]) == dd2["doors"]["projects_at_risk"]["n"] and any(x["id"] == ids["late"] for x in det["at_risk"]))
    rr = (await c.get("/dashboard/director/detail", headers=d, params={"rep": me2["id"]})).json()
    check("a salesperson's page shows the same line as the team table", rr["rep"] == me2, f"{rr['rep']} vs {me2}")
    check("…its won rows add up to their Won figure",
          near(sum(x["value"] for x in rr["won"] if x["period"] == rr["this_period"]), me2["won_mtd"]))
    check("…its pipeline rows add up to their Pipeline figure",
          near(sum(x["total"] for x in rr["pipeline"]), me2["pipeline"]) and all(x["rep_id"] == me2["id"] for x in rr["pipeline"]))
    check("…and only their customers' quotes are on it",
          any(x["id"] == ids["q_cold"] for x in rr["pipeline"]))
    check("sales can't open the figures page", (await c.get("/dashboard/director/detail", headers=s1)).status_code == 403)

    # ── Purchasing ──
    r = await c.get("/dashboard/purchasing", headers=pur, params={"limit": 1000})
    check("purchasing dashboard loads", r.status_code == 200, r.text[:200])
    pd = r.json()
    check("the price request waiting for purchasing is in 'to cost' with its line count",
          any(x["id"] == ids["pr"] and x["lines"] == 2 for x in pd["to_cost"]), str(pd["to_cost"])[:200])
    mw = {x["id"]: x for x in (await c.get("/dashboard/purchasing", headers=pur, params={"limit": 1000})).json()["missing_wo"]}
    # The lists are capped at 8 rows; read the full picture through the director.
    full = (await c.get("/dashboard/purchasing", headers=d, params={"limit": 1000})).json()
    check("a job at QC with no work order is red", mw.get(ids["qc"], {}).get("level") == "red"
          or any(x["id"] == ids["qc"] and x["level"] == "red" for x in full["missing_wo"]), str(list(mw.values()))[:300])
    from app.api.v1.endpoints import role_dashboards as rd
    async with SessionLocal() as db:
        u = await db.scalar(select(User).where(User.email == "purchasing@demo.local"))
        res = await rd.purchasing_dashboard(db=db, me=u, limit=1000)
    check("a job with a supplier PO and a delivery date is amber 'ready'",
          any(x["id"] == ids["ready"] and x["level"] == "amber" and x["action"] == "Confirm delivery"
              for x in full["missing_wo"] + res["missing_wo"]), str([x for x in res["missing_wo"] if "RDY" in x["code"]]))
    blk = next((x for x in full["missing_wo"] + res["missing_wo"] if x["id"] == ids["blocked"]), None)
    check("without a delivery date it's grey 'blocked' and says why",
          blk is not None and blk["level"] == "grey" and "estimated delivery date" in blk["why"], str(blk))
    check("a job with no supplier PO is in 'jobs to order'",
          any(x["id"] == ids["no_po"] for x in full["jobs_to_order"] + res["jobs_to_order"]), str(res["jobs_to_order"])[:200])
    check("purchasing never sees customer names",
          all(x["customer"] is None for x in pd["missing_wo"] + pd["jobs_to_order"]), str(pd["missing_wo"])[:200])
    check("…the director calling the same endpoint does",
          any(x["customer"] == f"PT DASH {TAG}" for x in full["missing_wo"] + full["jobs_to_order"]))

    # ── Behind the buying desk: each list matches its door or tile ──
    r = await c.get("/dashboard/purchasing/detail", headers=pur)
    check("the buying-desk figures page loads", r.status_code == 200, r.text[:200])
    pdet = r.json()
    ps = (await c.get("/dashboard/purchasing", headers=pur)).json()
    dr, pk = ps["doors"], ps["kpis"]
    check("every door counts the rows of its list",
          len(pdet["to_cost"]) == dr["to_cost"]["n"] and len(pdet["awaited"]) == dr["quotes_awaited"]["n"]
          and len(pdet["jobs_to_order"]) == dr["jobs_to_order"]["n"] and len(pdet["missing_wo"]) == dr["missing_wo"]["n"]
          and len(pdet["picks"]) == dr["picks"]["n"], str(dr))
    check("…and each panel says how many rows it holds in all",
          ps["missing_wo_total"] == dr["missing_wo"]["n"] and ps["to_cost_total"] == dr["to_cost"]["n"])
    check("open supplier POs add up to the tile",
          len(pdet["open_pos"]) == pk["open_pos"] and near(sum(x["value_idr"] for x in pdet["open_pos"]), pk["open_pos_value"]))
    check("arriving this week lists the tile's shipments",
          len(pdet["arriving_week"]) == pk["arriving_week"]
          and len([x for x in pdet["arriving_week"] if x["level"] == "red"]) == pk["arriving_week_late"])
    rows = pdet["turnaround"]
    avg = round(sum(x["days_taken"] for x in rows) / len(rows), 3) if rows else None
    check("cost turnaround is the average of the listed requests",
          len(rows) == pk["turnaround_n"] and (avg is None and pk["turnaround_days"] is None or abs(avg - pk["turnaround_days"]) < 0.002),
          f"{avg} vs {pk['turnaround_days']}")
    check("purchasing's figures page never carries customer names",
          all(x.get("customer") is None for x in pdet["missing_wo"] + pdet["jobs_to_order"] + pdet["picks"]))
    check("sales can't open the buying-desk figures page",
          (await c.get("/dashboard/purchasing/detail", headers=s1)).status_code == 403)

    # ── Gates ──
    check("sales can't open the director's dashboard", (await c.get("/dashboard/director", headers=s1)).status_code == 403)
    check("…or purchasing's", (await c.get("/dashboard/purchasing", headers=s1)).status_code == 403)
    check("purchasing can't open the director's", (await c.get("/dashboard/director", headers=pur)).status_code == 403)

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
