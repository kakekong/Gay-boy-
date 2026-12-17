# Transmisi Eng — Complete System Guide

**Enterprise CRM + ERP for project-based industrial engineering**
Built for PT Transmisi Uplindo · live at `transmisisuplindo.com` · v0.2

This is the full reference for the system: what it is, how it is built, and — in detail — how every workflow inside it operates, from a customer's first inquiry to a closed, fully-paid project. It supersedes the v0.1 guide.

**How to read this document**
- New staff: read §1, §3 (your role's row), §14 (the happy path), then the in-app **Role Guide**.
- Managers/directors: §4–§10 are the heart — pipeline, pricing, quotations, orders, production, finance, approvals.
- Whoever operates the deployment: §2, §15, §16.

---

## 1. What the system is

Transmisi Eng is a single web application that runs the entire commercial and operational life of an engineering trading/fabrication business:

- **CRM** — customers, contacts (PICs), a staged deal pipeline, activities, follow-ups, reminders, WhatsApp deep-links.
- **Pre-sales pricing** — a price-request workflow where sales never invents a price: purchasing costs the items, the director sets the sell price.
- **Quotations** — generated from approved price requests, director-gated, exportable to PDF/Excel, revisable with a full version chain.
- **Order intake** — customer POs (regular and down-payment variants) that spawn projects.
- **Operations / ERP** — projects with a strict production pipeline, work orders, technical drawings, logistics & import documents, a three-leg shipping timeline, QC, delivery orders.
- **Finance** — invoices (DP and final), faktur pajak (Indonesian tax invoice), payment claims and verification, manual payment entry, AR aging, a transaction journal over a 109-account Indonesian chart of accounts, a printable financial-reports suite, payroll.
- **HR** — employee directory, personnel documents (KTP, contract, NPWP, BPJS), attendance with late tracking.
- **External portals** — a stripped-down customer portal (order status, drawing approval, payment claims) and supplier portal (assigned POs, drawing upload, ETA entry).
- **Communication** — internal chat (DMs + group channels) and discussion threads on deal documents, both with instant device notifications.
- **Cross-cutting** — role-scoped notifications (bell, banners with chime, device push), an approvals inbox, calendar, audit logging, custom roles, full English/Indonesian bilingual UI, installable as a phone app (PWA).

The design philosophy: **every consequential action is gated, scoped, and leaves a paper trail.** Sales can't invent prices; purchasing can't see customers; nobody below director can change a customer-visible date silently; every stage move, edit, and payment is either approved or audited.

---

## 2. Architecture & stack

### 2.1 Components

| Layer | Technology | Hosting |
|---|---|---|
| Frontend | React 18 + Vite + TypeScript, TanStack Query, Tailwind CSS, Zustand, lucide-react | Vercel (auto-deploys on every push) |
| Backend | FastAPI (Python 3.11) + SQLAlchemy 2 async + Pydantic v2 | Render (Docker, `render.yaml`; auto-deploys on every push and seeds the schema at boot) |
| Database | PostgreSQL | Neon (serverless Postgres) |
| File storage | Cloudflare R2 (S3-compatible), filed by document number — see §16 | — |
| Push delivery | Web Push (VAPID) direct to each browser/phone | keys auto-generated, stored in the DB |

### 2.2 Repository layout

```
backend/
  app/
    api/v1/endpoints/   # one file per domain: customers, quotations, price_requests,
                        # customer_pos, operation, finance, financial_reports, ledger,
                        # payments, approvals, notifications, push, calendar, chat,
                        # comments, feedback, attachments, users, audit, ai, …
    core/               # config, db, deps (auth), permissions, approval engine,
                        # audit, stage_playbook, stage_tasks
    models/             # SQLAlchemy models (one file per domain)
    scripts/seed.py     # idempotent schema creation + column migrations, run on EVERY boot
    services/           # webpush, ledger posting, financial reports engine,
                        # numbering, quote import (Excel/PDF parsing), exports
  tests/                # in-process e2e suites (see §15)
frontend/
  public/               # PWA: manifest.webmanifest, sw.js (service worker), icons
  src/
    pages/              # one page component per route
    components/         # shared: AttachmentsSection, CommentThread, NotificationsBell, …
    layouts/Shell.tsx   # sidebar, topbar, role allowlists, bell, banners
    store/              # zustand stores: auth, lang (i18n), theme (dark mode)
docs/                   # this document + design docs + ROLE_GUIDES.md
```

### 2.3 Request flow

1. The browser (or installed phone app) loads the React app from Vercel.
2. Every API call goes to the FastAPI service on Render under `/api/v1/...` with a JWT bearer token (12 h access token, 30-day refresh, argon2 password hashing).
3. FastAPI resolves the current user, applies role/scope guards per endpoint, talks to Neon via async SQLAlchemy, and returns JSON (errors in a uniform `{data, errors, meta}` envelope).
4. TanStack Query caches responses client-side and invalidates after mutations, so pages refresh without reloads.

### 2.4 Boot sequence (backend)

On every container start:
1. The Render Dockerfile runs `python -m app.scripts.seed` (best-effort — `;` not `&&`, so a database hiccup during the seed cannot brick the boot), then `uvicorn app.main:app`.
2. The app's lifespan runs `ensure_schema()`: `create_all` for missing tables plus ~90 idempotent `ALTER TABLE … IF NOT EXISTS` migrations and forward-only data repairs, capped at 90 s × 3 attempts with loud `[boot]` log lines — a hung database delays boot instead of bricking it.
3. The **web-push sweeper** starts: a background loop that every ~90 seconds recomputes each user's notifications and pushes new high/medium-severity items to their subscribed devices (§10.3).
4. Prod-safety check: the app refuses to boot in `APP_ENV=prod` with default secrets or `CORS_ORIGINS=["*"]`.

**Deployment note:** both halves deploy themselves on a push — Vercel for the frontend, Render for the backend (it builds the checkout of whichever branch the service is connected to). Because the seed runs before uvicorn on every deploy, a schema change ships with the code that needs it and there is no manual migration step. If a column looks missing in production, read the Render deploy log for a `! migration skipped:` line before suspecting the code.

### 2.5 The phone app (PWA)

The frontend is a Progressive Web App: `manifest.webmanifest` + a service worker (`sw.js`) that receives pushes and opens the right page on tap.

- **Android/desktop Chrome**: "Install app" from the browser menu.
- **iPhone**: Safari → Share → **Add to Home Screen**. On iOS, device notifications *only* work from the installed home-screen app (an Apple restriction), not from a Safari tab.
- Notifications arriving while the app is closed show as native OS notifications; tapping one opens the app at the linked page.

---

## 3. Roles & access model

Nine base roles. Internal roles are capped by a sidebar/route allowlist enforced in the UI *and* re-checked server-side on every endpoint.

| Role | Scope (pages) | One-line job |
|---|---|---|
| **Sales** | CRM, price requests, quotations, customer POs, projects (shell view), ops board (read-only), calendar, chat | Owns customers from first hello to signed PO; sees **only their own** customers |
| **Purchasing** | Price requests, purchasing/suppliers, purchase orders, inventory, projects (customer-blind), calendar, attendance, chat | Prices deals, raises supplier POs, books origin shipping — never sees customer identity |
| **Admin** | Projects, operation board, inventory, attendance, chat | Runs the **customer side** of a live job: the customer's drawing, work orders, arrivals, delivery proofs, invoicing. Procurement-blind — no cost, no margin, no supplier PO, and shipments arrive without the vendor's name |
| **Finance** | Finance, financial reports, estimated finance, payment verification, chart of accounts, recent ledgers, customer POs, projects, attendance, chat | Issues + approves invoices, gates DP POs, verifies/records payments |
| **HR** | Employees, attendance, chat | Personnel documents and attendance |
| **Manager** | Everything (oversight) | Clears manual stage moves + manager-tier changes; watches every queue |
| **Director** | Everything + Salary, PO Recap, All files, Users, KPI, Audit log, System log, Feedback inbox | The approval authority for every deal document |
| **Customer** (portal) | Own quotations, projects, invoices, drawings, payment claims | External |
| **Supplier** (portal) | Own assigned POs, drawing upload, ETA entry | External |

**Custom roles** (director-built, Admin → Users): a named role = a display name + a *base tier* (the real security level) + a hand-picked page list from the page catalog. Use it for hybrid jobs ("Sales-admin" who also sees the ops board) without inventing new permission code — the base tier still governs what the API allows.

### 3.1 Information boundaries (deliberate)

- **Purchasing is customer-blind.** Projects render as "Order PRJ-…"; price requests hide the customer; the calendar, notifications and PO screens are scrubbed server-side. Purchasing prices *items*, not *customers*.
- **Admin is procurement-blind**, the mirror of purchasing's customer-blindness. They may not see what the goods cost us, the margin (which is that cost by subtraction against the PO value they *do* see, because they invoice against it), the supplier price requests, or any supplier PO. The project's shipment list still gives them every arrival date — that is their job — with the vendor stripped out of it.
- **Sales is money/ops-blind.** On a project, sales sees only the customer-facing shell (header, pipeline, shipping timeline, drawings upload). Work orders, invoices, margins, supplier POs, QC internals and the ledger are hidden. Sales never sees procurement cost on a price request.
- **Internal note scrubbing.** Lines beginning with `[purchasing]`, `[director]`, etc. in price-request notes are a staff side-channel; they are stripped before sales sees the PR and before notes are copied to a customer-facing quotation.
- **Every area is closed at the server, not just hidden in the menu.** Customers, quotations and customer POs refuse purchasing and HR; price requests and projects refuse HR. The AI tools, commissions and sidebar counts are for staff only. Within that, the all-reps deal-risk report is for manager and director, project profit for finance, manager and director, supply risk for purchasing, and a sales rep sees only their own coaching and their own customers' scores. Portal logins reach only their own portal pages.
- **Sales sees only its own records** — customers where they are the sales PIC, and the quotations/PRs/POs/projects of those customers. Enforced on every list *and* detail endpoint, not just hidden in the UI.

---

## 4. The deal pipeline (CRM)

Each customer carries a **stage**:
`lead → presentation → engineering → quotation → negotiation → po → drawing → purchasing → delivery → invoicing → payment → closed_won / closed_lost`

- **Deactivating a customer** (the director only, from the customer's page — like deactivating a user) keeps everything on file: deals, quotations, POs, projects, invoices, payments and files stay and still name them. They leave the customer list, the pipeline and every customer picker, and can't start a new price request or quotation (work already under way — including a quotation from an approved price request — carries on). The page shows a Deactivated banner with the date and reason and a **Reactivate** button; searching by name on the Customers page (or in the top search bar) still finds them, greyed out and marked *Deactivated*, and the list's Active / Deactivated / All filter lists them. Deleting a customer outright is still only in Data cleanup.
- **Company names are always in capitals** — customers and suppliers alike ("PT JAKARTA PRIMA CRANE"), however they are typed, imported or edited, with spacing tidied; the forms show capitals as you type. Names from before were capitalised on deploy. A supplier whose capitalised name would clash with another supplier's is left as it was — that pair is one company twice and wants merging. New files for a customer go to a capitalised storage folder; older files stay where they are and still open.
- **Forward moves are one stage at a time** (no skipping); backward moves are always allowed; `closed_lost` can be reached from anywhere.
- **Manual stage moves need approval.** Sales files a request (mandatory written reason + optional evidence files); a **manager or director** approves. Managers'/directors' own moves apply instantly.
- **Stage notes are permanent.** Clicking a *passed* stage on the pipeline stepper opens that stage's paper trail: every move into/out of it, the reason written at the time, who requested, who decided, and the decision note.
- **The fused pipeline** — deal documents advance the stage automatically, so sales never files a request for ground already covered:
  - quotation approved → stage `quotation`
  - Mark-Won approved → stage `negotiation`
  - customer PO approved → stage `po`
  - project progress mirrors the onward stages (`drawing`, `purchasing`, `delivery`, `invoicing`, `payment`, `closed_won`) — forward-only, never regressing.

### 4.1 Stage tasks (the playbook)

Entering a stage auto-spawns that stage's required checklist on the customer page (e.g. *lead*: "Make first contact", "Qualify need + budget"; *po*: "Collect signed PO", "Confirm payment terms"). Each task shows a hint, is owned by the right role, and can be ticked done, reopened, or annotated.

**Tasks carry no deadline by default.** A freshly spawned task is checklist-only — it does **not** appear on the calendar and does **not** generate notifications. Clicking **"+ Set deadline / note"** and picking a date is what enrolls it: from then on it shows on the calendar, warns 2 days before it's due, and escalates when overdue (red, counted in the director's team roll-up). This keeps the bell and calendar quiet unless a date was a deliberate commitment.

Task nags follow the owning role: deal chores → the owning sales rep; raise-PR / select-supplier → purchasing (customer-blind); drawing/delivery chores → admin; issue/send-invoice + payment follow-up → finance. Managers and the director see everything.

---

## 5. Pricing: the price request (PR)

Sales cannot type a price anywhere. The flow:

1. **Sales files a PR** on the customer page: line items (description, qty, UoM, spec) — no prices. Status `draft` → submit.
2. **Purchasing costs it**: procurement cost per line (entered per-unit or as line total; stored per-unit). It then goes to the director. Purchasing may attach an internal `[purchasing]` note.
3. **Director prices it**: sets the sell price per line (may correct costs), approves — or rejects with notes.
4. **Sales generates the quotation** from the approved PR — every unit price is the director's sell price, carried automatically.

Around the PR:
- **Product suggestions while typing.** The product-name box on a PR line (new or edited) suggests parts already in the catalogue as you type — every word must appear in the name or SKU, in any order, so the list narrows with each word ("6205 bearing" finds "BEARING 6205 ZZ"). Picking one fills the SKU, name, category, unit and link and shows "From the catalogue · in stock N", so a repeat order lands on the same inventory item instead of a near-duplicate. Typing over a picked name drops its SKU; "not this one" unlinks it. Typing on without picking works as before.
- **The PR number is editable at any stage** (unique, audited) — e.g. to mirror the customer's own RFQ number. Links are by id, so renames orphan nothing.
- **File uploads** ride on the PR (spec sheets, the customer's RFQ) so purchasing costs from source documents.
- **A discussion thread** (sales ↔ purchasing ↔ director) lives on the PR — and posting in it **pushes a device notification** to the other participants and the PR's stakeholders (§10.4).
- **Handoffs notify instantly**: submitting a PR pings purchasing; purchasing finishing costing pings the director; the director's decision pings the requesting sales rep — each as bell items and device pushes.
- Serialization is role-aware: purchasing never receives sell price or customer name; sales never receives cost.
- **A submitted request can still be changed, by proposal.** Nobody edits a live request in place (the director aside). Sales propose a **scope revision** — quantities, specs, lines — capped at three applied. Purchasing propose a **cost revision** when a supplier moves their price after the fact; it is uncapped and spends none of sales' three, because it is not a negotiation with the customer. **The director approves every one**, seeing the old figure beside the new one in the approval inbox, and nothing on the request moves until they do. One pending at a time either way.
- **An approved request can still be put in front of a supplier.** The vendor list used to offer only requests still waiting on a cost, which missed the case that happens most: the approved request is the one you actually buy against. The deal is won and the goods have to be ordered; the quote behind the cost has expired; the order itself changed. Approved requests now appear in **Ask suppliers for a price**, labelled *already priced*, alongside the ones still waiting (those sort first). Drafts and rejected requests stay out — one is still being written, the other is a dead deal.
- **Applying a quote to an approved request does not move the cost.** The margin was approved against the old number, so the quote is filed as a **cost revision** in the director's queue instead — the same entry in the revision log, the same approval row, the same button, as if purchasing had proposed it by hand. It used to be skipped silently, which looked exactly like a broken button. One pending revision at a time, so a second quote arriving while the first is still waiting is refused with a reason.
- The PR links forward: PR → quotation → project, all clickable on each other's pages, and the quotation links back with **View price request**.

---

### 5.x The vendor side, one click away

Opening a price request (as purchasing, a manager or the director) lists every **supplier price request** raised off it: the vendor, the status, how many of this job's lines they have answered, their lead time, and their price **in the currency they quoted** — answered and cheapest first. Each row opens the supplier request, and the supplier request's *Costing* cell links back to the price request, so the two sides of a job are one click apart in either direction.

The customer side is linked the same way. For sales, managers and the director, a price request lists **every quotation made from it** — revisions included, newest version first — with number, status and total, and the header's **Open quotation** button goes to the newest live one. The price-request list has a **Quotation** column showing that quotation, which opens it without opening the request. (Before, the only link followed the *first* quotation, so after a revision it led to the superseded R1.) Purchasing gets no quotation links: they are customer-blind and have no quotations page.

- **Joint requests count.** A request asking one vendor about several jobs has no single header link; it is found through the per-line pointers, and on each job only *that job's* lines are counted and priced — the vendor's total for the whole basket says nothing about what one customer's items cost.
- **No total until every line is answered.** A sum over half the lines reads as a cheap quote when it is an incomplete one.
- **Sales never sees the list** — which vendor serves which customer is the director's to know — and nor does anyone who could only bounce off the page it links to.

---

### 5.y When the job grows after the vendor has answered

A supplier request is a copy of the job's lines, taken when it was made and never rewritten on its own — the vendor is holding that list. When the customer request changes, the supplier request says so in an amber banner, and **Bring this list up to date** pulls the changes across by hand. What the vendor quoted is kept (their prices are per unit).

- **New items are reported.** The banner used to walk only the lines the supplier request already held, so an item *added* to the job could never appear — a job going from 12 lines to 14 produced no warning at all. It now lists each new item.
- **Closed requests can be brought up to date.** Refreshing a closed one that takes new lines **reopens** it — as *quoted* if the vendor had answered anything, as a *draft* ready to send if not — because a closed request refuses a quote and the new lines would otherwise be stranded unpriced. A closed request with nothing to catch up on stays closed. Cancelled requests stay void.
- **Only a request that was the whole job takes new items.** Asking a vendor "about the job" means its new items are theirs to price. A split (this vendor lines 1–3, another the rest) or a request for hand-picked lines does not claim them — a new item is nobody's until somebody assigns it. The shape is recorded when the request is made (`meta.scope`); older requests are inferred: whole only if they hold an unbroken run of the job's lines from the first **and** no other supplier request on the job holds a line they lack.

---

## 6. Quotations

### 6.1 Lifecycle

`draft → pending_approval → approved → (sent) → won / lost`, plus `rejected`, `cancelled`, and `superseded` (see revisions).

- **Creation**: sales only via *generate from approved PR* (direct creation returns 409 for sales). Director/manager/admin retain a direct-creation path for off-system negotiated deals. Numbers are auto-generated (`QT-TSE-YYYY-NNNN`) with an editable token, or fully custom — uniqueness enforced.
- **Submit**: every quotation requires **director approval** — there is no discount-based auto-approve. Submitting creates an approval request.
- **Unsubmit**: while pending, the owner (or director) can withdraw — the quote returns to draft and the pending request is deleted so a stale decision can't land.
- **Approval**: director approves/rejects (inline on the quote or in /approvals). Approval bumps the customer stage to `quotation`.
- **Editing rules**:
  - `draft` / `rejected`: fully editable by the owner or director.
  - `approved` / `sent` / **`won`**: pricing edits **queue a `quotation_edit` approval** — changes apply only when the director approves; the quote shows an "Edit awaiting director" chip meanwhile. Director edits apply instantly. `valid_until` and meta notes stay directly editable.
  - `pending_approval`: locked — unsubmit first.
  - `lost` / `cancelled` / `superseded`: locked for good. Nothing is delivered against them and nothing downstream reads them, so an edit would rewrite history and change no reality.
  - PR-backed drafts: line prices are fixed by the approved PR.

  **Why `won` is editable.** It used to sit with lost and cancelled, which read as "the deal is finished". It is the opposite: a won quotation is the *live* deal — a project runs against it, the price request behind it is kept in step with it, and purchasing buys to that request. It is exactly the document a customer rings about to add four more of item eight, and locking it meant that change had nowhere to land: the edit was refused, so nothing reached the price request or the project either. Two consequences ride along — the price request and the project's order card follow the edit automatically (§6.1b), and because winning a quotation **posts revenue to the ledger**, a change to a posted quotation's figures is **reversed and re-posted** so the accounts stop holding the old total. The original entries stay, the reversal sits beside them, the new posting follows.
- **Mark won**: sales' click files a `quotation_won` request to **finance**, not the director. Approval flips the quote to Won, posts revenue to the ledger, opens the project and bumps the stage — winning is the moment the deal becomes money, so the sign-off sits with the desk that lives with the ledger, the project and the invoice schedule that follows. Finance can also mark it Won directly from the quotation, which closes any request already queued. The request is **finance's alone**: it does not appear in the director's approval inbox, their bell or the Approvals badge. The director can still mark a deal Won directly from the quotation (which closes any queued request), and an answer they give to a request still counts — nothing waits on them for it.
- **Mark lost**: requires a written reason (feeds the Lost-deals report); blocked while a Mark-won request is pending and on won/closed quotes — the two outcomes are mutually exclusive, enforced in UI and API.
- **Exports**: PDF and Excel with the company header, PIC addressing and totals. **Every export writes an `export` activity** to the customer timeline (who, which quote, which format, when).
- **Quote import**: line items can be imported from an existing Excel/PDF quotation document instead of typed by hand.
- **Follow-ups**: logged on the quote or the customer, and recorded immediately by whoever logged them — the call has already happened, and the note is the record of it. A follow-up can schedule the next reminder at the same time. They used to route to the director; nothing was being decided, and holding the record back only made it late.

### 6.1b The order and the deal stay in step

The price request and the quotation made from it are the same order twice, so they are kept in step — but in **three different ways**, and the difference is who is already holding a copy.

| Movement | How | Why |
|---|---|---|
| **Price request → quotation** | automatic onto a quotation nobody has acted on (`draft` / `rejected`). **The director's own change** (an edit, a reprice, or an approved sales revision) also carries through to an **approved, sent or won** quotation, since the director approves the quotation anyway; a won one is re-posted to the ledger. Only a quotation **waiting for approval** is left alone, with a note. The **cost estimate** always follows, in every state, because the customer never sees it | the quotation is the deal; a request change that only the director can make is the director's decision about it |
| **Quotation → price request** | **automatic, always** | the deal is negotiated on the quotation — a quantity moves, a price moves on a call, a line is reworded — and the price request is what purchasing buys against and what the project page shows as the order. A line edit on a PR-backed quotation has already been through the director (sales cannot make one at all), so by the time it is on the quotation it *is* the decision. Purchasing's **cost** is never touched: a quotation knows the selling price and carries cost only as an estimate |
| **Price request → supplier price request** | **by hand**, on a button | the vendor has been sent a list and may have priced it. The drift is reported line by line on the supplier request ("line 2: qty 8 → 10"), and **Bring this list up to date** pulls it across. What the supplier quoted is kept — their price is per unit, so a line total simply follows the new quantity. Allowed while `draft` / `sent` / `quoted`; a closed request is the record of what was asked and answered |

**The project needs nothing.** Its Order card reads the price request live, so once the request is right the project is right.

**Discrepancies are pointed out on every document of the deal.** The price request, the quotation, the customer PO and the project's Order card each carry a **deal check**. When everything agrees, it is one small green line ("Price request, quotation and customer PO all match"). When something doesn't, an amber box says how many things don't match, and each one is spelled out in a plain sentence, e.g. *"SPROCKET: quantity is 6 on the quotation, 4 on the customer PO."* Under it is one question, **Which one is right?**, with the two documents as the answers. Picking one shows exactly what will change ("The customer PO (PO-…) will be changed to match the quotation (QT-…)") and a **Yes, change it** button. If the change needs the director's approval, it says so and the button reads **Send to director**. The pairs it compares:

- **Price request ↔ quotation:** description, qty, unit and selling price. The fix goes either way: *Make the price request match the quotation*, or *Make the quotation match the price request*.
- **Quotation ↔ customer PO:** description, unit and price. Qty is compared as well when there is a single PO, not when the customer ordered in parts. The fix goes either way: *Make the customer PO match the quotation* (the customer's PO was typed wrong), or *Make the quotation match the customer PO* (the customer ordered differently, so the quotation and then the price request follow). The customer PO is never changed automatically: it records what the customer's paper says.
- **Price request ↔ supplier price request** (purchasing, manager, director): what the vendor was asked for against what the job needs. One-click refresh, keeping the vendor's prices per unit.
- **Price request ↔ supplier POs** (purchasing, manager, director): quantity ordered against quantity needed. This one is information only, since a placed order is changed with the supplier.

Every fix follows the rules of editing that document by hand. A change to an approved, sent or won quotation by anyone but the director goes to the director for approval. An approved customer PO is the director's to change. Sales can't change prices on a quotation built from a price request. A button that isn't yours to press is greyed out and says why. Purchasing sees only the buy-side checks.

### 6.2 Revisions

"Post revision" on an approved/sent/rejected/lost quote clones it into a **new editable draft** numbered `<base>-R<n>` (version bumped, parent linked, items/prices/PR link copied). The revision walks the normal submit → director approval path. **When the revision is approved, the original flips to `superseded`** so only one version of the offer is ever live. One open revision at a time; the header shows the whole revision chain as links.

### 6.3 Ledger link

Winning (or posting) a quotation writes to the chart of accounts: Piutang Usaha ↑, Penjualan ↑, PPN Keluaran ↑ (11 % default), Diskon ↑ — visible in the Linked Accounts panel (hidden from sales) with per-quote account overrides and a reversal mechanism (reversal entries, never hard deletes).

---

## 7. Order intake: customer POs

Filed from the Won quotation's "Next step" card: attach the customer's PO file, pick which quoted items they actually ordered (with price edits if negotiated), set the PO number/date, and optionally tick **"This PO is a down payment"**.

### 7.1 Regular PO path
`pending_approval` → **director** approves → **project spawns** carrying PO number, date, value and ordered items. Rejection stores a reason shown inline on the quotation and customer page.

### 7.2 Down-payment (DP) path
1. Sales files the PO with the DP flag → status `pending_finance`. **Finance** (not the director) is pinged.
2. Finance reviews on the Customer PO page → **Finance approve DP** (or reject with a reason) → status `pending_sales_confirm`.
3. Finance issues the **DP invoice against the PO itself** — the project doesn't exist yet.
4. Finance approves the DP invoice with the faktur pajak number.
5. The customer pays; **sales clicks "Confirm deposit received"** — this spawns the project, and every invoice on the PO is re-linked to it.

The director still sees DP POs in the approvals feed for visibility; a decision there is DP-aware (it advances the DP state machine, never spawns the project early). All approval requests are closed on decision so duplicates can't spawn.

---

## 8. Projects & production

### 8.1 Project pipeline

`new → purchasing → drawing → drawing_approved → production → qc → packaging → delivered → invoiced → paid → closed`

Delivered comes before invoiced — goods reach the customer, the invoice follows. Advancing is forward-only, so a job invoiced before delivery stays at `invoiced` when it is delivered, and a delivered job moves to `invoiced` when finance invoices it. Reversing a payment drops a paid job back to `invoiced`.

- Advancement is **one stage at a time, forward-only**; boot-time repairs guarantee a restart can never regress a project's stage.
- **Every stage carries a "how to move on" guide.** The card under the stage chips names the exact action that advances the project, who may do it, where the button lives, and any hard prerequisite the API enforces (e.g. import documents must be director-approved before Confirm delivery). It follows the project's own stage by default; clicking any chip reads that stage's guide instead, so you can look ahead without changing anything.
- The project header links the whole traceability chain: customer → quotation → customer PO → **PR number** — all clickable (role-permitting).
- Only the **director can delete a project** (soft-delete; the PO/quotation/invoice history stays; the customer PO is unlinked for potential re-approval).
- Editable header dates are role-gated; **target delivery is the promise**, actual delivery the measured outcome — the gap drives on-time reporting and missed-deadline alerts to management.

### 8.2 Work orders (ops board)

Work orders progress through **Receiving → Warehousing → QC → Packaging → Delivery** on the Operation board.
- Only **purchasing, admin, director** create/advance WOs.
- WOs are **stage-gated to the project**: receiving/warehousing/QC WOs require `production`; packaging requires `qc`; delivery requires `packaging`.
- Sales sees the board read-only with WO codes, notes and buttons hidden.

### 8.3 Drawings

- **Two drawings, two audiences.** The **supplier drawing** is what the vendor sent us to make the part from; the **customer drawing** is what the customer approves, drawn up *from* the supplier's rather than being the same sheet forwarded on. The **director** files the supplier's for now; purchasing read it and see only that (the customer drawing carries the customer). Admin file the customer's and see only that. Sales *read* the customer's — they show it to the customer — and file neither. Manager/director see both and are the ones who turn a supplier drawing into the customer one, which keeps a link back to the sheet it came off. Suppliers upload via their portal (mirrored to the project).
- Only the **customer** drawing's approval advances the project to `drawing_approved`; signing off a supplier sheet is an internal step and moves nothing.
- Submitted drawings are approved internally (manager/director/admin) and/or by the customer on their portal. Drawing approval advances the project (`drawing → drawing_approved`).
- **Signed off from the customer PO too.** The customer PO page shows its project's drawings (customer and supplier, whatever this role may open) with the same **Approve / Revise** buttons as the project page, and a count of those waiting. It is the same action on the same record — approving there moves the project exactly as on the project page. Uploading stays on the project page.

### 8.3b Supplier PO money — the lines own it

A supplier PO's money lives with its **items**, not in the header above them. Open **Edit items** and the editor carries, beside the lines: the **currency**, the **rate (Rp per unit of it)**, and a live "lines add up to" with its rupiah equivalent. Save once and the lines, the currency and the rate go up together; the header's Currency / Total / Rate then read back what the lines say.

It was the other way around, and on an order with several lines that is the wrong end of the document: switching currency in the header silently re-labelled every price further down, out of sight, and the total typed there could disagree with the lines that summed to something else — a PO could read `TOTAL (CNY) 355` over lines adding to CNY 115,259,228.

Rules worth knowing:
- **Nothing is converted.** Switching currency re-denominates what was agreed with the vendor; the editor says so in amber and clears the rate box, because a rate belongs to the currency it was quoted against.
- **A rate alone still applies immediately** (it is not a decision anyone approves — it moves when the bank says so). **A currency alone still waits for the director**, and dropping the old rate with it. **Submitted together they queue together and land together**, so a PO is never left reading a new rate against an old currency.
- **Finance** may set the rate and correct prices here; the currency selector is disabled for them — what was agreed with the vendor is purchasing's.

### 8.3c What the approval box shows about money

A purchasing PO can be raised in yen, dollars or yuan, and the director's approval preview used to print every figure as rupiah regardless — a ¥1.200.000 order read as "Rp 1.200.000": the same digits, the wrong symbol, about a hundredfold out, on a screen whose only two buttons are approve and reject.

The preview now carries the document's **currency**, its **fx rate**, and the **rupiah equivalent** of the total. Line prices, line totals and the total print in the currency they are in; a foreign total shows `≈ Rp X at <rate>` beneath it, because what a foreign order costs *us* is the figure the decision actually turns on. Rupiah documents are unchanged.

On an **edit** that changes the currency, the money shown is the money being decided on — the proposed currency and rate — and the value it replaces stays in the old one, so `Total: JPY 1,200,000.00 → USD 8,000.00` reads as the change it is. Quotations carry a currency too and are covered by the same mechanism; everything with no money of its own answers `IDR`.

### 8.3e One customer PO per deal

A quotation takes **one** customer PO — including across its revisions. Filing a second is refused and the message names the PO already on file (a rejected one says to fix and resubmit it). On the quotation page the *Submit customer PO* button disappears once a PO exists.

The **director** can delete a customer PO from its page. **The project stays**: the project is opened by marking the quotation Won, so it belongs to the deal, not to the paper. If the project's printed PO number, date and value came from the deleted PO they switch to the PO that is left, or the number and date clear (the value is kept) when none is. Invoices issued against the deleted PO move to the remaining one; with no PO left to take them, the delete is refused until the invoice is dealt with. The *Delete records* maintenance tool follows the same rule — deleting a PO there no longer takes its project.

### 8.3d A PO without a project, given one later

A purchasing PO no longer needs a project to exist. Stock gets ordered ahead of a job, a vendor's minimum order covers more than one, a PO goes out while the customer's paper is still being signed — the order is real before anyone knows which job it belongs to. On both *New PO* forms the project is now **optional** ("No project yet — assign later"); the director's approval row says "no project yet", and the PO list shows an amber **unassigned** chip in the Project column.

On the PO page the Project cell carries **Assign project** (or **Change** once it has one). Everything raising the PO against the job would have done happens at that moment instead:
- the lines are stamped with the job — the project page and the per-job cost roll-up read the lines, not the header, so a header-only link would be a link in name only;
- `project_ids` (every job the PO feeds) is recomputed from the lines;
- the PO picks up the job's price request if it had none, so its cost can be traced;
- the job moves to **purchasing**, forward only.

Moving a PO to another job takes the lines that followed the old job (or had none) with it; a line placed on a third job on purpose stays where it was put. Choosing *No project* clears it again.

Who: which vendor serves which job is the **director's** call, so purchasing's assignment queues as an ordinary PO change ("project none → PRJ-…" in the approval preview, one live request per PO) and the director's applies at once. **Finance** does not get the control. The shared logic is `services/po_project.py`.

### 8.4 Logistics & imports

For import orders, purchasing maintains the required import documents (invoice, packing list, B/L, PIB, …) per delivery mode on the project's logistics card — expected complete before goods land. Document scans go through a director check.

**One document set per supplier.** A job bought from two vendors ships twice, so every supplier with a live PO on the job (cancelled or rejected orders excluded) gets its own checklist on the logistics card, headed by the supplier's name and PO numbers:

- **Its own delivery mode.** One vendor local and the other imported is an ordinary job. With several suppliers the mode is chosen on each supplier's set; with one, it is the single selector at the top as before.
- **Its own documents.** A local or agent shipment needs an invoice and a packing list. A direct import also needs Form E and a bill of lading. Two suppliers therefore mean two invoices and two packing lists, and, when imported, two sets of customs papers. Filing one supplier's invoice never replaces the other's.
- **Signed off one by one.** The director approves each document. Purchasing cannot replace an approved one; the director can. The approvals inbox names whose documents are waiting, e.g. "Invoice (GUI ZHOU …), Form E (GUI ZHOU …)".
- **Delivery waits for all of them.** *Confirm delivery* stays blocked until every supplier's set is approved, and the refusal lists what is still open and for whom.

Documents filed before a job had any supplier PO (or before this existed) belong to the **first** supplier ordered from.

The project's **Supplier purchase orders** card shows each order in its own currency, with the rupiah conversion at the order's rate under a foreign one ("CNY 127,273.30 ≈ Rp 381.819.900"). The supplier portal shows the vendor its PO total in the order's currency.

### 8.5 Shipping timeline (three legs)

Origin → our warehouse → customer's site; each leg has estimated + actual dates, shown identically on the customer portal.

Lane ownership:
- **Purchasing**: Est. + Actual *shipped-from-origin*, the import flag, origin location.
- **Admin**: Est. + Actual *arrival at our warehouse* and *at the customer*.
- **Manager / Director**: any field; director edits apply instantly.
- Any non-director date change is **queued for director approval** — these dates are customer-visible promises; the timeline updates only when approved.

### 8.6 QC and delivery

- Operations records the QC decision (pass/fail with findings). **Passing QC unlocks the final invoice + delivery order** (issued by finance).
- **Releasing a delivery order is finance's alone.** It sits in finance's Approvals inbox (not the director's), and nobody else — admin, manager or director — can release it, from the button or the inbox. Only a released delivery order prints.
- **The delivery work order comes after the delivery order.** Filing a delivery WO, moving a WO into delivery, or completing one is refused until the job has a delivery order that finance has released. The work-order form hides the delivery stage until then and says why.
- Admin uploads the **delivery proof** (POD/courier slip); **finance verifies** it (finance only — the director, managers and admin no longer can; finance can verify and mark delivered in one click); then delivery can be confirmed ("customer received") → `delivered`. Every delivery-order sign-off is finance's: releasing it, verifying its proof, closing it out. Proofs waiting for verification show on finance's Approvals page, not the director's.

---

## 9. Finance

### 8.7 Receiving, stock and utang usaha

- **Stock enters on receiving, not on ordering.** A purchasing PO opening registers its parts in the catalogue (with a SKU) and moves no quantity. The **receiving work order** records what actually arrived — that goes into inventory, against the goods receipt. A **delivery order** takes it out again. Existing stock was re-based once, on deploy, to what the goods receipts say arrived (`data_fixes` key `stock_enters_on_receiving`).
- **Received goods become utang usaha.** Each receipt posts its value — quantity that arrived × the PO line's price × the rate, in rupiah — to Persediaan (110401) and Utang Usaha (210101), and adds it to the PO's `payable_amount`. Finance sees it on the Finance page (**Utang usaha — owed to suppliers**) and in their bell, and records the payment there (Utang Usaha and the bank go down together). Purchasing cannot open it. Receipts from before this change were not back-filled as payables.
- **Completing the receiving work order receives the goods.** Ticking it complete receives every line on the job's supplier POs that nobody counted in the receiving panel, at its ordered quantity — stock in, and owed to the supplier. Lines counted by hand stay as counted. (An order for 200 ticked off as received used to put nothing on the shelf, so a delivery order shipping 100 left the item at none.)
- **A job past receiving has received its goods.** When a project reaches QC or later (QC recorded, a QC/packaging work order, delivery, invoicing) or a delivery order is raised, every supplier-PO line on it that nobody recorded is received at its ordered quantity — stock in, owed to the supplier. Lines counted by hand are left as counted. Existing projects already past receiving (QC or later, or receiving work order complete) were brought in line once on deploy (`receive_past_receiving_projects`), dated when the receiving work order was completed where there is one. A PO's finance status follows its receipts, and this is what keeps the two in step with the project.
- **Every purchasing PO shows under utang usaha** — received or not — with its order value (in its currency and in rupiah), received (owed), paid, owed now, and a status (owed / part paid / not received yet / paid ahead / paid). Filters: not fully paid, owed now, paid, all. Finance can pay ahead of delivery (a supplier down payment) up to the order's value. Orders received before receiving posted payables were brought in once from their goods receipts (`data_fixes` key `payables_from_receipts`), with ledger entries dated on the receipt. The PO page shows its utang usaha to finance and management.
- **Merging duplicate items** (Inventory → *Merge duplicates*, director only). Items whose names are the same once case, spacing and punctuation are ignored are grouped; each group can be switched off, its kept item changed, members left out, and pairs the guess missed added by hand. **Preview** shows, per group: stock before and after, the history entries moving over, blanks filled from the duplicate, the old SKU/name kept as aliases, warnings (different units or categories), and every document that will switch to the kept SKU (price requests, quotations, customer POs, supplier price requests, purchase requests, supplier POs, goods receipts, delivery orders — by SKU, or by name where a line had none). Typing `MERGE n` runs it: movements move to the kept item, stock is added, the duplicate is deleted and a zero "Duplicate merged in" entry records it. The kept item's page lists what was merged in, and a line typed later with the old SKU or spelling lands on it — matching falls back to aliases and to letters-and-digits-only names, so the duplicate does not come back.
- **Each stock item has its own page** (`/inventory/:id`): the item, and every movement newest-first with the balance after it, the document it came from (linked to the PO or delivery order), who, and notes. The inventory list's item name opens it.
- **A price keeps the currency it was bought in.** An item priced off an RMB (CNY) PO shows CNY with the rupiah equivalent at the order's rate; the total stock value is in rupiah. Existing items were labelled from their PO lines once (`inventory_cost_currency`).
- **One work order per stage** per project — a second receiving/QC/packaging/delivery WO is refused, and the form only offers stages not already on the board.
- **Every way of receiving goes through receiving.** Marking a purchasing PO **Received** or **Closed** by hand (directly or through an approved change) receives the lines nobody recorded, at their ordered quantity: stock in, and owed to the supplier. The PO page's goods-receipt form does the same for the lines it names. Cancelling a PO, however it happens, takes its received goods back off the shelf. On deploy, POs already marked received with nothing receipted were brought in line once (`receive_orders_marked_received`).
- **Delivery orders take stock out whatever path made them.** Editing a DO's lines puts the old lines back and takes the new ones out; renaming a DO carries its stock history over to the new number. The older "add delivery" form now files a proper delivery order (approval request included) with no lines, for the admin to type them in. Existing DOs that never took their goods off the shelf were caught up once on deploy (`delivery_orders_stock_out`). Typed DO lines take a part code only by name, never by position, so a PULLEY line can't be given GEAR's code and take GEAR out of stock.
- **Requests already waiting follow the new desk.** Pending mark-won and delivery-order approvals that were addressed to the director before those moved to finance are re-addressed to finance on every boot.
- **Data health** (Settings → Data cleanup, director only) lists what the system can't fix on its own because it needs a person's decision: deals with more than one customer PO, projects with more than one final or DP invoice, projects with repeated work orders, foreign-currency POs without an exchange rate, jobs past receiving with lines still unreceived, open POs with no project, negative stock, items whose count disagrees with their movement history, and delivered jobs with an approved invoice still not at Invoiced. Each row links to the record.

### 8.8 The paperwork

- **Invoice sheet:** the goods, with KODE BARANG (the part's SKU, taken from the quotation or price request when the customer's PO line has none), not a single "Pekerjaan PRJ-…" line. When the lines add up to more than the billed amount (a quotation discount), it prints JUMLAH, **POTONGAN HARGA**, then SUB BRUTO / PPN / SUB TOTAL, as the faktur pajak does; only an amount the lines cannot reach falls back to one line. KEPADA carries the office address, NPWP and its address, and phone.
- **Delivery order:** the ship-to address is **picked when it is raised** (customer's site, office or tax address, one used on an earlier DO, or typed), with a **U/P** contact (defaults to the primary contact). The sheet is made out to that address, prints the part code before each description, and **"Prepared by" is whoever raised it**, not the approver. **Page two is the Surat Jalan Ekspedisi**: to the expedition company (the courier field), "N (terbilang) peti", one row per peti (listed when raising the DO, or one per line if none), the consignee with U/P, three signature boxes, and the return-the-white-copy note (`COMPANY_DO_RETURN_NOTE`).
- **Delivered → Invoiced:** a job at Delivered moves to Invoiced when its invoice is approved, however it reached Delivered.

### 9.1 Invoices

- **Finance owns invoice issuing** (director as backstop). Two flavours:
  - **DP invoice** — issued from the *customer PO page* before any project exists; re-linked to the project at sales-confirm.
  - **Final invoice** — issued from the project page after QC passes, together with the delivery order.
- **One invoice per project.** A project is billed once: one final (or single) invoice, and at most one down-payment invoice beside it — the deposit it balances. A second is refused with the number of the one already there, and there is no override; a rejected invoice does not count, so it can be replaced. The Issue buttons on the project page grey out once the project has its invoice. If one is wrong, delete it and issue it again.
- **Faktur pajak** is entered at the *approval* step, not at issue: Finance → Pending invoices → enter FP number + upload the FP file → Approve.
- Finance can **delete** a duplicate/mistaken invoice with its FP record — blocked once any payment is verified against it. The bin sits in three places, all the same delete: the project's invoice card, the invoice's own screen, and — because a duplicate announces itself as two rows for the same customer and the same figure — **Finance → Money in**, where each row carries its own Delete beside Record. The row only offers it when the server would allow it (finance or director, nothing paid against the invoice), and the invoice number on the row opens the invoice so you can check which of the pair you are binning. Once money has landed the row goes read-only: the way out is the director's payment reversal, then the bin.

### 9.2 Payments — two paths, one outcome

1. **Portal claim**: the customer clicks "I paid this" on their portal, attaching proof → finance **verifies or rejects** (reason shown to the customer) on Payment verification.
2. **Manual entry**: finance opens the project's invoice card → **"Enter payment manually"**: amount (prefilled to outstanding), date, method, reference, notes, optional proof upload — recorded *and* verified in one stroke, audit-tagged "recorded by finance".

Both paths: create a Payment row, post cash-up/receivable-down to the journal (attributed to the customer's sales rep), recompute the invoice status (`partial` until covered), and **when fully paid, auto-advance the project `paid → closed`**.

### 9.2b Reversing a payment (director only)

"Paid" is not a field anybody edits — it is derived from the sum of the payments recorded against the invoice. So taking it back acts on the money, not on the word: on the invoice's own screen, the director gets a **Reverse** button beside each receipt (nobody else does, finance included — recording the money and taking it back off are not the same authority). It asks for a reason, which goes on the record.

What it does: writes a **second payment row for the negative amount** pointing at the receipt it undoes, and posts the mirror entry to the ledger (cash down, receivable back up — reversing the lines that were actually posted, so a receipt booked to a non-default bank account unwinds correctly). Everything else falls out of arithmetic that was already there: the invoice drops to `partial` if something else still stands against it or back to `approved` if nothing does, it reappears in the collections queue and the manual-payment picker, and the project that payment had walked to `paid → closed` comes back to **`delivered`** — the goods went out, the money didn't arrive. (`advance_project_status` is forward-only and cannot do this, so the reversal sets it explicitly, and only from `paid`/`closed`.)

Nothing is deleted: both rows stay on the invoice — the receipt struck through and marked *taken back*, the reversal beside it in amber with who did it and why. A receipt cannot be reversed twice, and a reversal row cannot itself be reversed (record a fresh payment instead). This is also the door the delete guard has always pointed at: an invoice with a payment against it refuses to be deleted "until the payment is reversed" — now that is something you can actually do. Reversing the deposit that started a job deliberately does **not** unwind the project, the work done since, or the documents filed against it; that is a bigger decision than a mis-keyed receipt.

### 9.2c Sales commission

A rep's share of a job. Two doors onto the same figures: the rep's own **My commission** page (sidebar → People, `/my-commission`), and the **employee page** the director and HR already use — whose Projects / POs card carries the book's total beside the label, what has been **collected** across it, and a **Commission** column per job.

The rule the whole thing turns on is *when*: **only once finance has the money.** Not the deal being won, not the goods going out, not the invoice being raised — the payment being in the bank. Commission against an outstanding invoice is a payout on a promise, and the promise is the part that sometimes does not arrive.

- **The gate** is the collected figure: `SUM(payments.amount)` across every live invoice on the project, which is the same number the AR screens read. Every invoice must be settled — a deposit on a job still being built is money in the bank but not the job being paid for.
- **The basis** is what was collected, and the **baseline rate is 2 %**. Both are frozen onto the claim when it is filed rather than recomputed on read, so reversing a payment or re-pricing an order months later cannot quietly restate somebody's approved pay.
- **The column says which state a job is in**: *not invoiced yet* · *Rp X still owed* · a green **Claim Rp X** button · or the claim's own chip (waiting on the director / approved / paid / refused).
- **Who does what**: the rep files their own (management may file on their behalf; another rep or admin cannot). The **director approves or refuses** — and may settle a different percentage than the baseline, with the amount recomputed from the frozen basis. **Finance marks it paid** once it has gone out with payroll. A refusal needs a reason; it is somebody's pay.
- **The gate is re-checked at approval.** A claim can sit in the queue for a week and a payment can be reversed in that week, so approving re-asks whether the money is still in and refuses if it is not.
- One live claim per job (pending/approved/paid). A **rejected** claim does not block a fresh one.
- **HR sees none of it** — they run the personnel side and get the project list without deal value or commission, exactly as before.

**The rep's page** (`GET /commissions/summary`) answers one question — *where is my money right now?* — and its four figures are that question as a sequence: **ready to claim → with the director → agreed, in payroll → paid**. Under them sit the three lists that matter: jobs to claim (each with a Claim button that says the amount), claims filed (status chip per row; a refusal opens a band with the director's own words and a **Claim again** button, since a rejected claim puts its job straight back on offer), and the payout history, which a period select narrows by year. Claimable and in-flight figures are never year-filtered — that money is owed today, whenever the job started.

Two rules hold this together. The page is derived from the **same** collected figure the claim gate uses, so a Claim button can never offer what the server would refuse — reverse a receipt and the job leaves the list at the same moment the door shuts. And a job is either claimable or **absent**: nothing is greyed out, because a greyed-out button with no explanation is how a rep concludes the system is broken. The sidebar badge counts jobs claimable today. Pay is private: a rep reads their own; the director, a manager or finance can read anybody's (`?user_id=`), another rep gets a 403.

### 9.3 The journal & chart of accounts

Every financial movement (quotation posting, payments, payroll) writes signed journal lines against the 109 pre-seeded Indonesian chart of accounts (admin/director can extend it). Reversals are matching journal entries, never deletes.

**Correcting the cash figure.** "Cash on hand" on Financial reports is the sum of the Cash & Bank balances, each of which is the sum of everything ever posted to it — so it is corrected, not typed over. Finance or the director clicks the figure and gets every cash and bank account with what the books say; type what an account **actually** holds and the difference posts as an ordinary journal entry (`source_type: adjustment`) — the cash account one side, **Equitas Saldo Awal (300001)** the other, or another account if one is named (a bank charge belongs on the charge account, and then the expense rises as the bank falls). Dated, numbered `JU-…`, visible in the general journal, and reversible there. It refuses a non-cash account, a heading, a figure already on the books, and cash on both sides — that last one is money moving between two of our own accounts, which is a transfer on the Cash & bank page. **Recent ledgers** shows the live feed of the latest postings; the **Linked Accounts** panel on each quotation shows exactly which accounts that deal touches.

### 9.4 Financial reports suite

Printable, period-aware reports (Finance/management; sales never sees them):

| Report | Contents |
|---|---|
| **Transactions** | the raw journal for a period |
| **Cash** | cash in/out and running balance |
| **Profit & Loss** | revenue − COGS − expenses, by month/quarter/year |
| **Balance sheet** | assets / liabilities / equity as of a date |
| **Assets** / **Liabilities** | detail drill-downs |
| **By salesperson** | won revenue and cash collected per sales rep, with a per-rep drill-down |

Every report exports to **PDF and Excel**. A separate **Estimated finance** page projects expected cash from open deals; **AR aging** buckets receivables (current / 0-30 / 31-60 / 61-90 / 90+); a **tax report** covers PPN.

### 9.5 Payroll

Director-only: generate the monthly run → post to ledger → mark paid.

**Pay follows attendance.** The working day is **08:30–17:00, Monday–Friday** (Jakarta time; settings `WORK_START`, `WORK_END`, `WORK_DAYS`). A salary record is worked from the month's attendance when it is created, again when its base salary changes, and on **Refresh from attendance** (the ↻ on a draft):
- **Late** — clocking in up to **15 minutes** late is free (`LATE_GRACE_MINUTES`); past that, *every* minute late is deducted at the per-minute wage (base ÷ 173 ÷ 60).
- **Absent** — a working day with no clock-in costs **one day's wage** (base ÷ working days that month); a half day costs half. Days HR marks leave, sick, holiday or WFH are excused, as are days before the employee's join date and days not yet over.
- **Overtime is recorded by the director, by hand** (Attendance → **Overtime**: employee, date, hours and minutes, what it was for). It is not read off clock-out times — those carry too many human errors, and a forgotten clock-out is hours of "overtime"; a late clock-out only shows as a hint ("70 min past the end") on the attendance row and beside each entry. The director's entry is the approval and is paid on the month's salary: the day's minutes rounded to the nearest hour, the first hour at **1.5×** and each further hour at **2×** the hourly wage (base ÷ 173). **Revoke** an entry approved by mistake — it stays on record with the reason and stops being paid; **delete** a test entry outright. Refresh a draft salary (↻) to pick changes up. HR and managers see everyone's overtime, others their own; only the director records, revokes or deletes. Overtime filed from clock-outs before this change was moved over once: approved ones became entries (still paid), ones still waiting were closed with a note.
Only the base salary is used for these rates, not allowances. **Breakdown** under each name on the Salary list opens the full payslip with its working: every earning and deduction, the rates (day's wage, hourly, per minute) and each day that moved the pay with its sum ("20 min × Rp 833,33"); days inside the grace and excused days are listed as costing nothing. **How attendance changes pay** on the same page shows three worked examples — late, absent, late clock-out — on last month's calendar, worked out by the same code as real payslips (`GET /salaries/examples`, nothing saved). The salary form shows the month's late minutes, absent days and approved overtime (with a day-by-day list) as it is filled in, and the list shows them per person. The attendance page marks each late clock-in and each overtime clock-out with its approval status. Clock-in now uses the office date, not the server's (a 06:45 clock-in used to land on the day before).

---

## 10. Approvals & notifications

### 10.1 The approvals engine

A single `ApprovalRequest` table (target type + id, requester, required role, reason, JSON payload, decision fields) drives every gate. Decisions enforce who may decide (director-required → director only; manager → manager or director; finance → finance or director) and apply the effect atomically: quotation status + stage bump, queued quotation edits, customer stage changes + checklist spawn, customer-PO project spawn (DP-aware), supplier-PO effects, revision superseding.

**The bell and the inbox count the same things.** A pending request whose document has moved on (a quote marked Won from its page, a customer PO approved on its page, a cancelled supplier order) is dropped from the approvals inbox — and from the bell and the sidebar badge by the same rule (`approval.drop_settled`), so "Approval needed" always has a row behind it. A new supplier PO counts as decided only once it is open, closed or cancelled: **receiving goods on an order the director hasn't signed leaves it waiting** (it used to flip to "received", which hid the request), and approving such an order marks it received rather than winding it back to open. Orders already stuck at "received" with an undecided request are back in the inbox.

**Who approves what**

| Decision | Approver |
|---|---|
| Quotation submit, customer PO (regular), supplier PO, price-request pricing, shipping/delivery date changes, quotation edits | **Director only** |
| **Mark-won** | **Finance** only — not shown in the director's inbox |
| Down-payment customer PO | **Finance** (director may also settle) |
| DP customer PO, faktur pajak, payment verification | **Finance** (director backstop) |
| Manual CRM stage moves, manager-tier data changes | **Manager or director** |

The **/approvals inbox** (manager/director) lists pending requests **plus a documents queue** for status-based gates: submitted drawings, import-document scans, and price requests pending director pricing — each deep-linked. Finance's documents queue carries the delivery-order ones instead: sheets never released and delivery proofs awaiting verification.

### 10.1b One live proposal per document

Somebody settling a figure edits, looks at it, and edits again. Every one of those used to file a fresh approval, so the director held a stack of near-identical rows against one document with no way to tell which was current — and approving an older one applied a **stale** intent while the newer one sat there still waiting.

There is now **one pending request per document**. A second edit rewrites the first in place: same row, current values, the clock reset to the latest change, and a `revised N×` chip so the director can see the row has moved rather than assuming it is new (hovering it gives the time it was first raised). Approving it applies what was typed last. Supplier POs, project shipping dates and quotation edits all behave this way — quotation edits always did; the shared `file_or_revise()` helper in `core/approval.py` is what gives it to the rest.

**The reason line says what moved.** It used to name the field keys — `Update PO PO-001: items, total` — which is the same sentence for every edit ever made to that order. It now reads `Update PO PO-001: total CNY 400.00 → CNY 2,850.00, Belt b0c2d5: CNY 40.00 → CNY 950.00`, in the document's own currency, so two edits to one order can be told apart without opening either.

---

### 10.2 The notification bell

Notifications are computed live per user (nothing is stored stale) and surfaced four ways: the **bell dropdown**, **sidebar badges**, **banner pop-ups with a chime** for new arrivals, and **device push** (§10.3).

Every item is routed **only to who can act on it**, with a severity that controls its color and whether it reaches your phone:

| Kind | Who gets it | Severity |
|---|---|---|
| `approval` — request waiting | manager (manager-tier) / director (all) | high (director-tier) / medium |
| `approval_decided` — *your* request decided, with reason | the requester | low (approved) / medium (rejected) |
| `price_request` — PR handoff (submitted → purchasing; costed → director) | the next actor | high for the one who must act |
| `project_new` — a new job to source (customer-blind; clears once something is ordered for it) | purchasing | high |
| `project_created` — a new project: customer, customer PO, value (3 days; not for the director who opened it) | director | medium |
| `price_request_decided` — PR approved/rejected | the requesting sales rep | low / medium |
| `at_risk_deal` — open quote idle ≥ 7 days | owning sales + management | high ≥ 14 d / medium |
| `payment_due` — invoice due ≤ 3 days or overdue | finance + owning sales + management | high (overdue) / medium |
| `stage_task` — dated checklist task due/overdue | the owning role (§4.1) | high (overdue) / medium |
| `missed_deadline` — project past target delivery | management | high |
| `drawing_pending` — drawing awaiting decision | approvers | low |
| `attendance` — attendance gaps | management | low/medium |
| `feedback` — new feedback to the director | director | medium |
| `team_rollup` — team workload summary | director | low |
| `chat` — unread messages roll-up | the recipient | low |
| `chat_oversight` — cross-department chat digest | director | low |

Work queues (price requests waiting for cost or price, customer POs and DP POs waiting) list the **newest first**, up to 100. They used to keep the oldest 20, so once a queue held twenty items every new arrival fell off the end and nobody was told. A rejection of your own request is always listed before routine "approved" notices.

Housekeeping: every item has an **✕ dismiss** — dismissed items stay gone until their underlying state changes (e.g. new unread messages revive the chat row). High-severity items are red; the bell badge shows the count.

### 10.3 Device push (your phone)

Turn on **Device notifications** in the bell menu (per device). From then on, high/medium-severity items are pushed to that device by a background sweeper (~90 s cadence) even when the site is closed — approvals, PR handoffs, overdue invoices, at-risk deals, dated stage tasks. Low-severity housekeeping never buzzes your phone.

- Works on Android/desktop browsers directly; on **iPhone only from the installed home-screen app** (§2.5).
- A **"Send test notification"** button in the bell menu verifies the pipe end-to-end.
- Dead subscriptions (uninstalled app, cleared browser) are cleaned automatically.

### 10.4 Instant pushes

These skip the sweeper and push **immediately**:
- **A new price request** (when sales submits it): to purchasing, as "New price request to cost: PR-…". It shows the number of lines, never the customer.
- **A new project**: to the director, with the customer, customer PO and value, and to purchasing, as "New job to source: PRJ-…" (customer-blind). It is sent once the project is saved, and never to the person who opened it.
- **Chat**: every message pushes to the other members of the conversation — sender's name (+ group name) as the title, the message as the body, tap opens the chat. Multiple messages in one conversation collapse into a single re-alerting notification.
- **Discussions**: a comment on a price request / quotation / customer PO / supplier PO pushes to everyone already in the thread **plus** the document's natural stakeholders (requester, coster, approver) — so the *first* comment already reaches the right person. Title carries the document number; tap deep-links to it.

### 10.5 The calendar

A month grid aggregating the same material with identical role routing and purchasing blindness: reminders (with recurrence — daily/weekly/biweekly/monthly until an end date), activities, quotation expiries, invoice dues, target deliveries, and **dated** stage tasks. Each event type has a color and a toggle filter; clicking a day opens its detail; "New reminder" creates personal or customer-linked reminders.

---

## 11. Chat & discussions

- **Chat** (internal): DMs and named group channels with unread badges in the sidebar and header.
  - **Any internal account can DM any other**, across departments, with no approval. This used to need the director's sign-off; it doesn't, because gating whether a conversation may happen only pushed it onto WhatsApp. External portal logins (customer, supplier) still cannot reach an internal inbox.
  - The **director has a monitor mode**: silently read (not join) cross-department conversations; a digest of cross-dept activity appears in their bell. That oversight is what was kept — knowing what was said, rather than approving that it may be said.
  - Messages can be edited/deleted (soft-delete leaves "message deleted").
  - On phones the chat is **WhatsApp-style**: full-screen list, tap opens a full-screen thread with a back arrow, composer pinned to the bottom.
  - Every message triggers an instant device push to the other members (§10.4).
- **Discussions**: threaded comments on price requests, quotations, customer POs, supplier POs, **projects and invoices** — the async paper-trail companion to chat, with stakeholder pushes. A thread is only readable by people who can open the document behind it.
- **@mentions**: typing `@` in any discussion opens a picker of every internal colleague, marking those who cannot open that page. Mentioning one of them grants **that conversation and nothing else** — they read and reply from their **Mentions** inbox, and never gain the document, its prices or the customer record. Mentions raise a high-severity bell item and a device push; ordinary replies on a thread you are part of raise a medium one.
- **Feedback**: every account can write feedback directly to the director (suggestion box); the director gets notified, reads them in an inbox, and marks items resolved.

---

## 11b. Finding things (⌘K)

The header search box, and `⌘K` / `Ctrl-K` anywhere. It searches **customers, price requests, quotations, customer POs, projects, invoices, suppliers, supplier price requests, purchasing POs, inventory, employees and the chart of accounts** — each group scoped to the roles that can open the page it links to, because a result nobody can open is a dead end, and a result nobody *should* open is a leak.

**It only offers what you could open.** Each group follows the same rules as the pages:
- customers and quotations are for sales, manager and director;
- customer POs also go to finance;
- price requests and projects go to purchasing, without the customer's name or the customer's PO number;
- HR gets employees only;
- suppliers and supplier requests go to purchasing, manager and director;
- the chart of accounts goes to finance, manager and director.

Portal accounts can't search at all.

Two things it does that are worth knowing:

- **A number is matched however it was typed.** `PR-2026-0012`, `pr 2026 0012`, `PR20260012` and `0012` all find the same request: separators are stripped from both the query and the stored number before comparing. Same for quotation, PO, invoice, faktur-pajak, project and account numbers.
- **A product name finds every document the line appears on.** Searching a part number surfaces the price request, the quotation, the customer PO, the supplier price request and the purchasing PO that carry it — not just the inventory row. The lines are stored two different ways (a JSONB `items` array on most documents, the `quotation_items` table on quotations) and both are searched. The matching line is printed in the result's subtitle, with its quantity, so a hit can be recognised without opening it.

A **supplier's page** answers the same question from the other side: alongside the PO history it lists every price request sent to that supplier — what we asked about, when it went, and whether they have answered — with a chip counting the ones still awaiting their price.

---

## 12. People (HR) & other modules

- **Employees**: directory with tags, per-employee KPI page, and a four-slot **documents card: KTP, employment contract, NPWP, BPJS** (uploads by HR; visible to HR/finance/management; empty slots highlight what's missing).
- **Attendance**: clock-in/out, manual corrections (HR), leave/sick/holiday/WFH statuses; late = after 09:15 WIB; monthly summaries feed payroll conversations; gaps alert management.
- **Salary** (director-only): monthly payroll runs posted to the ledger.
- **Sales targets**: director sets per-rep monthly targets; each rep's dashboard shows an achieved-vs-target progress bar; feeds the by-salesperson report.
- **Inventory**: item catalog with categories, stock adjustments with movement history, and reorder requests (edits: admin/director).
- **KPI / Executive / Reports** (management): per-department KPI dashboards (sales, operation, purchasing, finance) with PDF/Excel export; an executive overview; the director-only Reports page (P&L, AR aging, sales-by-person, pipeline-by-stage, lost deals by industry/reason) with per-tab CSV and page-level PDF/Excel export.
- **AI assists**: lead scoring (0–100 with drivers, on the customer page), at-risk-deal detection, Bahasa Indonesia follow-up suggestions (copy-to-clipboard), auto-quotation drafting, document parsing, upsell hints, loss-pattern analysis, a sales coach, and the AI Command Center ("your day, ranked"). Requires an OpenAI API key configured server-side; budget-capped monthly.

---

## 13. Portals

- **Customer portal**: own quotations, projects with the three-leg shipping timeline (forecast amber, actual green), drawings to approve/reject, invoices, and "I paid this" claims with proof upload. No sidebar, no internal data.
- **Supplier portal**: only POs assigned to that vendor; upload drawing PDFs (mirrored to the project for customer approval); set warehouse ETA and ship dates that flow to the customer timeline instantly.
- Portal accounts are created by the director (Admin → Users) and hard-linked to one customer/supplier record — they can never see anyone else's data.

---

## 14. The happy path, end to end

1. **Sales** creates the customer (3-step wizard: basics → PICs → tax/NPWP), logs the first contact, advances Lead → Presentation (manager/director approve, reason recorded).
2. **Sales** files a **price request**. **Purchasing** costs it (pinged instantly). **Director** sets sell prices and approves (pinged when costing lands). Sales is notified of the decision.
3. **Sales** generates the **quotation** from the PR, submits; **director approves** (stage auto-bumps); sales exports the PDF (activity logged) and sends it. Questions along the way live in the PR/quotation discussion threads.
4. Customer says yes → **Mark won** → finance approves (revenue posts to the journal, the project opens). If terms change later: **Post revision** → edit → resubmit → the old version supersedes on approval.
5. **Sales files the customer PO** with the file + ordered items.
   - *Regular*: director approves → **project spawns**.
   - *DP*: finance approves → DP invoice on the PO → customer pays → sales confirms deposit → **project spawns**.
6. **Purchasing** raises the supplier PO (director approves), books origin shipping (director approves dates), completes import documents. **Supplier** uploads the drawing and ETA via the portal.
7. Drawing approved → production → **work orders** flow Receiving → Warehousing → QC on the ops board.
8. **QC passes** → **finance issues the final invoice + delivery order**; **admin stamps arrivals**, uploads the **delivery proof**, **finance verifies**, admin confirms "customer received" → `delivered`.
9. **Finance approves the invoice with the faktur pajak number.** The customer pays — portal claim or manual entry.
10. Full payment auto-advances the project **`paid → closed`**; the deal stage lands on `closed_won`. Every step is traceable backwards: project → PO → quotation → PR, with notes at each gate — and every actor was notified at their moment, on their phone.

---

## 15. Security, audit & testing

- **Auth**: JWT (12 h access / 30-day refresh), argon2 password hashing, per-IP login rate limiting, "Keep me signed in" opt-in (session-only storage by default — safe on shared computers).
- **Unsaved typing is kept on the device.** Long forms — a new price request, a supplier's quoted prices, a purchase order's lines, an unsent discussion message — mirror what is typed into `localStorage` as it is typed, under a per-user prefix that a sign-out deliberately does not clear. Reopen the form and the typing is put back, with an amber notice saying so, dated, and a **Discard it** that restores the record's own values. Drafts clear themselves the moment the form saves for real, and expire after a week. This is the second half of the answer to the app signing somebody out on its own (the first half being the refresh handling in `api/client.ts`): it does not stop it happening, it stops it costing the work. Files are the exception — a browser will not hand a `File` back across a reload, so attachments must be re-picked.
- **Audit log** (admin/director): every consequential mutation writes actor / action / entity / before / after / IP — powering the audit page and the stage-history feature.
- **System log** (director only, Insights → System log): who has been in the system and what each person did.
  - **People**: every account with *last seen* (any use of the app, not only a sign-in, since a session lasts for days), last sign-in with device and IP, and 30-day counts of sign-ins, failed attempts (in red) and changes made. Click a person for their **history**: sign-ins, sign-outs, failed attempts and every change they made, newest first. Where the audit log has the before/after for a change, it opens under that change.
  - **All sign-ins**: every attempt by everyone. Each one is *signed in*, *failed* (wrong password, no such account, or account deactivated), *blocked* (too many attempts in a minute), *signed out*, or *viewed as* (the director opened the account with "View as"). Filter by event, date range, or search by person, email, IP or device.
  - **All activity**: every create, edit, delete or action (submit, approve, …) anyone made, including refused ones with their error code. Each entry links to the record where it has a page. A change made while the director was viewing as someone is labelled "by Director … viewing as …" and is not counted as that person's.
  - The log is read-only and can't be edited or cleared from the app. Passwords are never recorded, not even wrong ones. Someone who tries a wrong password still sees only "Invalid credentials"; the reason is shown to the director alone.
- **Attachments**: polymorphic, per-owner-type role visibility, authenticated downloads (no bare links), 20 MB cap. Director has an "All files" overview.
- **Testing**: in-process e2e suites drive the real ASGI app against a scratch Postgres with per-role clients — DP flow, permissions, financial math, notification routing, push targeting, stage-task dating, exports/won-lost/revisions.

---

## 16. Operations runbook

| Topic | What to know |
|---|---|
| **Frontend deploys** | automatic on every git push (Vercel), live in ~1 minute |
| **Backend deploys** | automatic on every git push (Render builds the repo it checked out), live in a few minutes |
| **Uploaded files** | live in the Cloudflare R2 bucket and survive deploys. Anything uploaded during the old Hugging Face Space era is gone — that storage was wiped on every rebuild |
| **Database** | Neon Postgres; suspends when idle — first request after a quiet period is slow; boot logs `[boot]…` progress and never hangs silently |
| **Keeping the database asleep** | Neon bills for every hour the database is awake and sleeps after 5 minutes with no queries. To let it sleep: the sidebar badges come from **one** request (`/nav/badges`) once a minute instead of eight requests every 15–30 seconds; **every screen stops polling after 10 minutes with no mouse, keyboard or touch activity** and catches up the moment someone comes back; and the push-notification sweeper only runs **07:00–19:00, Monday–Saturday** (Jakarta time; `WEBPUSH_ACTIVE_HOURS` / `WEBPUSH_ACTIVE_DAYS` on Render). Pushes caused by an action still go out at any hour, the moment it happens: a mention, a chat message, a new job or price request, an approval filed (to its role) or rejected (to whoever asked), an invoice waiting for finance, a signed DO to verify, a commission to pay, and a job passing QC (to admin). The sweeper carries everything else, every **5 minutes** (`WEBPUSH_SWEEP_SECONDS`, default 300), and never repeats one already pushed. |
| **Migrations** | none to run by hand — the Render start command runs the idempotent `seed.py` before uvicorn on every deploy (create-all + `IF NOT EXISTS` column adds + forward-only data repairs), so a schema change ships with the code that needs it |
| **Push keys (VAPID)** | auto-generated on first use, stored in the DB — nothing to configure |
| **Key env vars** | `DATABASE_URL`, `JWT_SECRET`, `APP_ENV` (`prod` enforces safety checks), `CORS_ORIGINS`, `STORAGE_LOCAL_DIR`, optional `OPENAI_API_KEY` (AI features), `DEMO_SEED_PASSWORD` (dev-only demo users) |
| **Demo users** | seeded only in dev when `DEMO_SEED_PASSWORD` is set: director/manager/admin/hr/sales1/sales2 `@demo.local` |
| **Locale** | currency IDR (`Rp`, dot separators), timezone Asia/Jakarta, PPN 11 % default, bilingual EN/ID toggle persisted per device |

---

*Generated from the codebase. When workflows change, update this document together with the in-app Role Guide and Help pages.*
