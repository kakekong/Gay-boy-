"""Part search defers past a word that finds nothing.

* Every word typed narrows the list, in any order.
* A word no part contains ("gigi" when the catalogue says sprocket) is
  skipped instead of emptying the list, and named in the answer.
* Words that each exist but never together: the first is dropped, then the
  next, until something matches.
* Nothing matching any word is an honest empty list.
* The Inventory page's own search and the product search box agree.
"""
import asyncio, os, sys, uuid
os.environ.update(DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:55432/transmisi_test",
    APP_ENV="dev", DEMO_SEED_PASSWORD="test-pass-123",
    STORAGE_LOCAL_DIR="/tmp/storage_test", JWT_SECRET="e2e-test-secret")
sys.path.insert(0, "/home/user/Gay-boy-/backend")
import httpx, logging; logging.disable(logging.INFO)
NM = "".join(chr(65 + int(c, 16)) for c in uuid.uuid4().hex[:6])   # letters only
PASS, FAIL = [], []
def check(n, c, d=""):
    (PASS if c else FAIL).append(n); print(("  PASS " if c else "  FAIL ")+n+(f"  [{d}]" if d and not c else ""))


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    from app.main import app
    from app.core.db import SessionLocal
    from app.models.inventory import InventoryItem

    async with SessionLocal() as db:
        db.add_all([InventoryItem(sku=f"S60-{NM}", name=f"SPROCKET 60 X 10 {NM}", uom="pcs"),
                    InventoryItem(sku=f"S40-{NM}", name=f"SPROCKET 40 X 10 {NM}", uom="pcs"),
                    InventoryItem(sku=f"C60-{NM}", name=f"ROLLER CHAIN 60 {NM}", uom="roll")])
        await db.commit()
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=120)
    r = await c.post("/auth/login", json={"email": "director@demo.local", "password": "test-pass-123"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    async def box(q):
        d = (await c.get("/inventory/suggest", headers=h, params={"q": f"{q} {NM}", "limit": 50})).json()
        return {i["sku"].split("-")[0] for i in d["items"]}, d.get("dropped")
    async def page(q):
        d = (await c.get("/inventory", headers=h, params={"q": f"{q} {NM}", "limit": 50})).json()
        return {i["sku"].split("-")[0] for i in d["items"]}, d.get("dropped")

    got, dr = await box("sprocket 60")
    check("all words found: they narrow together", got == {"S60"} and dr == [], (got, dr))
    got, dr = await box("60 sprocket")
    check("…in any order", got == {"S60"}, got)
    got, dr = await box("gigi 60")
    check("'gigi 60': the word no part has is skipped and the 60s are found",
          got == {"S60", "C60"} and dr == ["gigi"], (got, dr))
    got, dr = await box("gigi 60 x 10")
    check("'gigi 60 x 10' finds the 60 × 10 sprocket, not the 40 × 10", got == {"S60"}, (got, dr))
    got, dr = await box("sprocket gigi")
    check("a skipped word in the middle or end works the same", got == {"S60", "S40"} and dr == ["gigi"], (got, dr))
    got, dr = await box("chain 40")
    check("words that exist but never together: the first is dropped", got == {"S40"} and dr == ["chain"], (got, dr))
    d = (await c.get("/inventory/suggest", headers=h, params={"q": f"qqzzx{NM} wwyyv{NM}"})).json()
    check("nothing matches any word: an honest empty list", d["items"] == [] and d["dropped"] == [], d)

    got, dr = await page("gigi 60")
    check("the Inventory page search defers the same way", got == {"S60", "C60"} and dr == ["gigi"], (got, dr))
    got, dr = await page("60 sprocket")
    check("…and no longer needs the words as one exact phrase", got == {"S60"}, got)
    d = (await c.get("/inventory", headers=h, params={"limit": 5})).json()
    check("with nothing typed the page lists as before", len(d["items"]) > 0 and d["dropped"] == [], d.get("dropped"))

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        sys.exit(1)

asyncio.run(main())
