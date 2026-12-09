"""A customer's contacts, filed under four teams.

* Left on Auto, a contact's team comes from their position: Purchasing →
  procurement, Planner → engineering, Produksi dan Market Jetty →
  maintenance, Internal Audit → others.
* A team chosen by hand wins over the position; a team that isn't one of the
  four is refused; clearing it goes back to Auto.
* A contact added with the new customer can carry a team too.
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
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=120)
    r = await c.post("/auth/login", json={"email": "sales1@demo.local", "password": "test-pass-123"})
    s1 = {"Authorization": f"Bearer {r.json()['access_token']}"}
    cust = J(await c.post("/customers", headers=s1, json={
        "company_name": f"PT HASNUR {TAG}", "industry": "mining",
        "contacts": [{"name": "Rizka Nur Azizah", "position": "AP & Treasury", "contact_group": "procurement"}]}))["id"]
    base = f"/customers/{cust}/contacts"
    for name, pos in [("Pak Faisal", "Purchasing"), ("Ibu Planner", "Planner"),
                      ("Kamaru Zaman", "Produksi dan Market Jetty"), ("Julha Putra Sasura", "Internal Audit Officer")]:
        await c.post(base, headers=s1, json={"name": name, "position": pos})
    rows = {x["name"]: x for x in J(await c.get(base, headers=s1))}
    check("Auto: Purchasing → Procurement / Purchasing", rows["Pak Faisal"]["group"] == "procurement"
          and not rows["Pak Faisal"]["group_chosen"], str(rows["Pak Faisal"]))
    check("Auto: Planner → Planner / Engineering", rows["Ibu Planner"]["group"] == "engineering")
    check("Auto: Produksi dan Market Jetty → Maintenance / User", rows["Kamaru Zaman"]["group"] == "maintenance")
    check("Auto: Internal Audit Officer → Others", rows["Julha Putra Sasura"]["group"] == "others")
    check("a contact added with the new customer keeps the team chosen for it",
          rows["Rizka Nur Azizah"]["group"] == "procurement" and rows["Rizka Nur Azizah"]["group_chosen"],
          str(rows["Rizka Nur Azizah"]))
    jid = rows["Julha Putra Sasura"]["id"]
    r = await c.patch(f"{base}/{jid}", headers=s1, json={"name": "Julha Putra Sasura", "contact_group": "procurement"})
    check("a team chosen by hand wins over the position", J(r).get("group") == "procurement" and J(r).get("group_chosen"),
          str(J(r))[:200])
    r = await c.patch(f"{base}/{jid}", headers=s1, json={"name": "Julha Putra Sasura", "contact_group": "finance"})
    check("a team that isn't one of the four is refused", r.status_code == 400, str(r.status_code))
    r = await c.patch(f"{base}/{jid}", headers=s1, json={"name": "Julha Putra Sasura", "contact_group": None})
    check("clearing it goes back to Auto (Others)", J(r).get("group") == "others" and not J(r).get("group_chosen"),
          str(J(r))[:200])

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
