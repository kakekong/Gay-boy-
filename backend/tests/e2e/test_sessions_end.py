"""Sessions can be ended, and uploaded pages can't run.

Sessions:
* A token from before session numbers existed is refused (one sign-out on deploy).
* "Sign out everywhere" kills the 12-hour token AND the 30-day renewal token.
* A new password, a role change, deactivation, or the director's "Sign out"
  end the person's sessions; signing in again works.
* A director's View-as session ends with the director's own sessions.

Downloads:
* An HTML upload comes back as plain text and as a download, with
  nosniff and a sandbox policy; a PDF keeps its own type.
"""
import asyncio, os, sys, uuid
from datetime import UTC, datetime, timedelta
os.environ.update(DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:55432/transmisi_test",
    APP_ENV="dev", DEMO_SEED_PASSWORD="test-pass-123",
    STORAGE_LOCAL_DIR="/tmp/storage_test", JWT_SECRET="e2e-test-secret")
sys.path.insert(0, "/home/user/Gay-boy-/backend")
import httpx, jwt, logging; logging.disable(logging.INFO)
PASS, FAIL = [], []
def check(n, c, d=""):
    (PASS if c else FAIL).append(n); print(("  PASS " if c else "  FAIL ")+n+(f"  [{d}]" if d and not c else ""))
def J(r):
    try: return r.json()
    except Exception: return {"_": r.text[:200]}
PW = "test-pass-123"


async def main():
    from app.scripts.seed import ensure_schema; await ensure_schema()
    from app.main import app
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1", timeout=120)

    async def login(email, pw=PW):
        r = await c.post("/auth/login", json={"email": email, "password": pw})
        return r.json() if r.status_code == 200 else None
    H = lambda tok: {"Authorization": f"Bearer {tok}"}
    async def works(tok):
        return (await c.get("/auth/me", headers=H(tok))).status_code == 200
    async def renews(rt):
        return (await c.post("/auth/refresh", json={"token": rt})).status_code == 200

    d = await login("director@demo.local")
    me = J(await c.get("/auth/me", headers=H(d["access_token"])))
    s2 = await login("sales2@demo.local")
    s2_id = J(await c.get("/auth/me", headers=H(s2["access_token"])))["id"]

    # A token minted the old way: no session number.
    now = datetime.now(UTC)
    old = jwt.encode({"sub": s2_id, "role": "sales", "type": "access", "iat": now,
                      "exp": now + timedelta(hours=1)}, "e2e-test-secret", algorithm="HS256")
    r = await c.get("/auth/me", headers=H(old))
    check("a token from before session numbers is refused", r.status_code == 401, str(r.status_code))
    check("…with a clear message", "session has ended" in str(J(r)).lower(), str(J(r))[:160])

    # Sign out everywhere, from the person's own account.
    a, b = await login("sales2@demo.local"), await login("sales2@demo.local")
    check("two devices signed in", await works(a["access_token"]) and await works(b["access_token"]))
    r = await c.post("/auth/sign-out-everywhere", headers=H(a["access_token"]))
    check("Sign out everywhere answers 204", r.status_code == 204, str(r.status_code))
    check("…the other device's 12-hour token stops working", not await works(b["access_token"]))
    check("…and its 30-day renewal token too", not await renews(b["refresh_token"]))
    check("…and this device's own", not await works(a["access_token"]))
    s2 = await login("sales2@demo.local")
    check("signing in again works", s2 and await works(s2["access_token"]))

    # The director sets a new password.
    r = await c.patch(f"/users/{s2_id}", headers=H(d["access_token"]), json={"password": "temp-pass-456"})
    check("director sets a new password", r.status_code == 200, str(J(r))[:160])
    check("…the old sessions end", not await works(s2["access_token"]) and not await renews(s2["refresh_token"]))
    s2 = await login("sales2@demo.local", "temp-pass-456")
    check("…the new password signs in", bool(s2))
    await c.patch(f"/users/{s2_id}", headers=H(d["access_token"]), json={"password": PW})
    s2 = await login("sales2@demo.local")

    # A role change.
    r = await c.patch(f"/users/{s2_id}", headers=H(d["access_token"]), json={"role": "purchasing"})
    check("a role change ends the sessions", r.status_code == 200 and not await works(s2["access_token"]), str(r.status_code))
    await c.patch(f"/users/{s2_id}", headers=H(d["access_token"]), json={"role": "sales"})
    s2 = await login("sales2@demo.local")
    r = await c.patch(f"/users/{s2_id}", headers=H(d["access_token"]), json={"full_name": "Sales Two"})
    check("an ordinary edit (name) doesn't", await works(s2["access_token"]))

    # The director's "Sign this person out".
    s1 = await login("sales1@demo.local")
    r = await c.post(f"/users/{s2_id}/sign-out", headers=H(s1["access_token"]))
    check("only the director can sign someone else out", r.status_code == 403, str(r.status_code))
    r = await c.post(f"/users/{s2_id}/sign-out", headers=H(d["access_token"]))
    check("the director signs Sales Two out", r.status_code == 204 and not await works(s2["access_token"]), str(r.status_code))
    check("…the director's own session is untouched", await works(d["access_token"]))
    s2 = await login("sales2@demo.local")

    # Deactivation (already refused by is_active; the number moves too).
    r = await c.patch(f"/users/{s2_id}", headers=H(d["access_token"]), json={"is_active": False})
    check("deactivation ends the sessions", not await works(s2["access_token"]))
    await c.patch(f"/users/{s2_id}", headers=H(d["access_token"]), json={"is_active": True})
    s2 = await login("sales2@demo.local")
    check("reactivated: signs in again", bool(s2) and await works(s2["access_token"]))

    # View-as ends with the director's own sessions.
    d2 = await login("director@demo.local")
    r = await c.post(f"/auth/impersonate/{s2_id}", headers=H(d2["access_token"]))
    va = J(r)
    check("director views as Sales Two", r.status_code == 200 and await works(va["access_token"]), str(r.status_code))
    await c.post("/auth/sign-out-everywhere", headers=H(d2["access_token"]))
    check("director signs out everywhere: the View-as token stops", not await works(va["access_token"]))
    check("…and can't be renewed", not await renews(va["refresh_token"]))
    check("…Sales Two's own session is untouched", await works(s2["access_token"]))
    d = await login("director@demo.local")

    # Downloads of uploaded pages.
    s1 = await login("sales1@demo.local")
    cust = J(await c.post("/customers", headers=H(s1["access_token"]),
                          json={"company_name": f"PT SEC {uuid.uuid4().hex[:5]}", "industry": "mining"}))["id"]
    r = await c.post("/attachments", headers=H(s1["access_token"]),
                     data={"owner_type": "customer", "owner_id": cust},
                     files={"file": ("spec.html", b"<script>alert(1)</script>", "text/html")})
    att = J(r)["id"]
    r = await c.get(f"/attachments/{att}/download", params={"inline": 1}, headers=H(s1["access_token"]))
    ct, cd = r.headers.get("content-type", ""), r.headers.get("content-disposition", "")
    check("an HTML upload comes back as plain text", ct.startswith("text/plain"), ct)
    check("…as a download even when asked inline", cd.startswith("attachment"), cd)
    check("…with nosniff and a sandbox policy",
          r.headers.get("x-content-type-options") == "nosniff"
          and "sandbox" in r.headers.get("content-security-policy", ""), str(dict(r.headers))[:300])
    r = await c.post("/attachments", headers=H(s1["access_token"]),
                     data={"owner_type": "customer", "owner_id": cust},
                     files={"file": ("drawing.pdf", b"%PDF-1.4 x", "application/pdf")})
    r = await c.get(f"/attachments/{J(r)['id']}/download", params={"inline": 1}, headers=H(s1["access_token"]))
    check("a PDF keeps its own type and still opens inline",
          r.headers.get("content-type", "").startswith("application/pdf")
          and r.headers.get("content-disposition", "").startswith("inline"), str(dict(r.headers))[:200])

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    for f in FAIL:
        print("  ✗", f)
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
