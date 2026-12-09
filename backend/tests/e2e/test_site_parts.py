"""Installed parts on a customer: station → parts → types (items + files/links).

* The whole table saves in one go and comes back grouped by station, in the
  order it was entered, with each type's items.
* Ids the form made up in the browser are kept, so a file or link attaches to
  a type straight after the save.
* Removing a type removes its files; a row without a station or part name, a
  QTY that isn't a number, or an id from another customer is refused.
* Another rep can't read or attach to it; purchasing can read and open files.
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
U = lambda: str(uuid.uuid4())


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    from app.main import app
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=120)
    async def login(email):
        r = await c.post("/auth/login", json={"email": email, "password": "test-pass-123"})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    s1, s2, pur = await login("sales1@demo.local"), await login("sales2@demo.local"), await login("purchasing@demo.local")
    cust = J(await c.post("/customers", headers=s1, json={"company_name": f"PT ADARO {TAG}", "industry": "mining"}))["id"]
    other = J(await c.post("/customers", headers=s1, json={"company_name": f"PT LAIN {TAG}", "industry": "mining"}))["id"]
    url = f"/customers/{cust}/site-parts"

    r = await c.get(url, headers=s1)
    check("a new customer has an empty table", r.status_code == 200 and J(r)["stations"] == [], str(J(r))[:200])

    chain, pin, sprk = U(), U(), U()
    t1, t2, t3 = U(), U(), U()
    body = {"parts": [
        {"id": chain, "station": "Feeder", "part": "Chain", "qty": "2", "unit": "strand",
         "life_time": "12 months", "last_change": "2026-03-01", "note": "Check the slack monthly",
         "types": [{"id": t1, "name": "Type 1", "items": ["RS120 chain", "Connecting link", " "]},
                   {"id": t2, "name": "", "items": ["Offset link"]}]},
        {"id": sprk, "station": "Reclaimer", "part": "Sprocket", "qty": 4,
         "types": [{"id": t3, "name": "Type A", "items": ["Z12 hardened"]}]},
        {"id": pin, "station": "feeder", "part": "Pin", "types": []},
    ]}
    r = await c.put(url, headers=s1, json=body)
    out = J(r)
    st = out.get("stations", [])
    check("saved: grouped by station, in the order entered (Feeder, Reclaimer)",
          r.status_code == 200 and [s["station"] for s in st] == ["Feeder", "Reclaimer"], str(out)[:300])
    check("a station holds many parts (Feeder: Chain, Pin)",
          [p["part"] for p in st[0]["parts"]] == ["Chain", "Pin"] if st else False)
    ch = st[0]["parts"][0] if st else {}
    check("the row keeps QTY, unit, life time, last change and note",
          ch.get("qty") == 2 and ch.get("unit") == "strand" and ch.get("life_time") == "12 months"
          and ch.get("last_change") == "2026-03-01" and ch.get("note") == "Check the slack monthly", str(ch)[:300])
    check("a part has many types, each with its items (blank lines dropped)",
          [t["name"] for t in ch.get("types", [])] == ["Type 1", "Type 2"]
          and ch["types"][0]["items"] == ["RS120 chain", "Connecting link"], str(ch.get("types"))[:300])
    check("ids made in the browser are kept", ch.get("id") == chain and ch["types"][0]["id"] == t1)

    r = await c.post("/attachments", headers=s1, data={"owner_type": "customer_part_type", "owner_id": t1},
                     files={"file": ("chain-drawing.pdf", b"%PDF-1.4 chain", "application/pdf")})
    check("a file attaches to Type 1 straight after the save", r.status_code == 201, str(J(r))[:200])
    file_id = J(r).get("id")
    r = await c.post("/attachments/link", headers=s1,
                     json={"owner_type": "customer_part_type", "owner_id": t1, "url": "drive.google.com/x", "label": "Catalogue"})
    check("a link attaches too", r.status_code == 201, str(J(r))[:200])
    r = await c.post("/attachments", headers=s1, data={"owner_type": "customer_part_type", "owner_id": t3},
                     files={"file": ("sprocket.pdf", b"%PDF-1.4 s", "application/pdf")})
    t3_file = J(r).get("id")
    ty = J(await c.get(url, headers=s1))["stations"][0]["parts"][0]["types"][0]
    check("the table lists the type's files and links",
          sorted(a["filename"] for a in ty["attachments"]) == ["Catalogue", "chain-drawing.pdf"]
          and any(a["is_link"] for a in ty["attachments"]), str(ty)[:300])

    r = await c.get(url, headers=s2)
    check("another rep can't read it", r.status_code == 403, str(r.status_code))
    r = await c.post("/attachments", headers=s2, data={"owner_type": "customer_part_type", "owner_id": t1},
                     files={"file": ("x.pdf", b"x", "application/pdf")})
    check("another rep can't attach to it", r.status_code == 403, str(r.status_code))
    r = await c.get(f"/attachments/{file_id}/download", headers=s2)
    check("another rep can't open its files", r.status_code == 403, str(r.status_code))
    r = await c.get(url, headers=pur)
    check("purchasing can read it", r.status_code == 200 and J(r)["part_count"] == 3, str(r.status_code))
    r = await c.get(f"/attachments/{file_id}/download", headers=pur)
    check("purchasing can open its files", r.status_code == 200 and r.content.startswith(b"%PDF"), str(r.status_code))

    # Edit: drop the sprocket row (and its type's file), rename Type 2.
    body["parts"] = [body["parts"][0], body["parts"][2]]
    body["parts"][0]["types"][1]["name"] = "Type 2 — heavy duty"
    r = await c.put(url, headers=s1, json=body)
    st = J(r)["stations"]
    check("a removed row disappears; the rest stay as they were",
          [s["station"] for s in st] == ["Feeder"] and st[0]["parts"][0]["types"][1]["name"] == "Type 2 — heavy duty"
          and len(st[0]["parts"][0]["types"][0]["attachments"]) == 2, str(st)[:300])
    r = await c.get(f"/attachments/{t3_file}/download", headers=s1)
    check("its type's files go with it", r.status_code == 404, str(r.status_code))

    d = await login("director@demo.local")
    r = await c.post("/attachments", headers=d, data={"owner_type": "customer_part_type", "owner_id": U()},
                     files={"file": ("x.pdf", b"x", "application/pdf")})
    check("nobody can attach to a type that was never saved (no orphan files)", r.status_code == 404, str(r.status_code))
    r = await c.put(url, headers=s1, json={"parts": [{"station": "Feeder", "part": " ", "types": []}]})
    check("a row without a part name is refused", r.status_code == 400, str(r.status_code))
    r = await c.put(url, headers=s1, json={"parts": [{"station": "Feeder", "part": "Chain", "qty": "dua"}]})
    check("a QTY that isn't a number is refused", r.status_code == 400, str(r.status_code))
    r = await c.put(f"/customers/{other}/site-parts", headers=s1,
                    json={"parts": [{"id": chain, "station": "X", "part": "Y"}]})
    check("a row id from another customer is refused", r.status_code == 400, str(r.status_code))
    r = await c.put(url, headers=s2, json={"parts": []})
    check("another rep can't save it", r.status_code == 403, str(r.status_code))
    r = await c.get(url, headers=s1)
    check("refused saves changed nothing", J(r)["part_count"] == 2, str(J(r).get("part_count")))

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
