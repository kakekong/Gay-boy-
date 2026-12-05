"""Stock that follows the paperwork.

Asked for, across the inventory screen: *"Every purchasing PO: item become SKU
(number auto generate); Qty Order Become stock add; every Delivery order minus
the stock."*

Until now the inventory was a list somebody typed and then stopped typing.
Fifteen items, every one of them reading zero, while purchase orders and
delivery orders went past it all day carrying the actual quantities. A stock
figure nobody maintains is worse than no stock figure: people check it once,
find it wrong, and stop checking — and the page that says "check what's in
stock before promising delivery" is then a page that helps you promise wrong.

Four documents, four different jobs:

* a **submitted price request** puts the *product* in the catalogue and no
  quantity at all — a customer wanting something is not us having it;
* an **open supplier PO** registers its lines in the catalogue, creating the
  item — with a generated SKU — if the price request has not already, and
  moves **no quantity**;
* **receiving** — the receiving work order — puts what actually turned up
  into stock: order ten, five arrive, and the shelf gains five. That is the
  moment the goods exist here, against the goods receipt that says so, and it
  is the moment the supplier is owed for them (utang usaha — see
  `record_receiving`);
* a **delivery order** takes them out again.

**Stock rises on receiving, not on ordering.** It used to rise when the PO
opened, so the count read "what we have plus what is on its way" and receiving
corrected it. That was asked to change: goods go into inventory when they are
received, against the paperwork of receiving, and a delivery order takes them
out. Existing stock was re-based once to what the receipts say
(`rebase_to_receipts`).

Three decisions worth stating.

**A price request introduces the part; it never moves the count.** That split
is the point: quantity has exactly one source on the way in, the purchase
order, so there is never a question of whether a number was counted twice.

**Stock rises when the PO is open, not when it is typed.** A PO a non-director
files sits at `pending_approval` until the director releases it, and may be
cancelled instead. Counting goods from an order nobody approved would put
stock on the shelf that no supplier was ever told to send.

**An open order is a commitment, and receiving is the correction.** The count
therefore reads "what we have plus what is on its way", which is the figure
somebody promising a delivery date actually needs. What it must never do is
stay at ten when five arrived, so receiving moves each line to the quantity in
the building — a correction against the same PO number, never a second
addition on top of the order's own.

**Nothing is invented on the way back.** Cancelling a PO or withdrawing a
delivery order reverses exactly the movements that reference it, so a
document that never happened leaves the count where it found it. That is why
every change is written as a movement with the document's number on it, and
never as a bare edit to the running total.

Matching is by SKU where the line carries one, and by name where it does not.
The SKU is the exact answer — it is written onto the price request line when
the catalogue row is created, and travels from there onto the purchase order
and the delivery order. The name match is the fallback for everything typed
before that chain existed, or typed by hand: a PO line and an inventory item
are both "ATTACHMENT ; CHAIN 09061 ; 152X107X57MM", written by different
people on different days, and normalising case and spacing is all they share.
"""

from __future__ import annotations

import re
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.inventory import InventoryItem, InventoryMovement
from app.models.user import User



def _key(name: str | None) -> str:
    """A part's name, as the thing to match two documents on."""
    return re.sub(r"\s+", " ", (name or "").strip()).lower()


def loose_key(name: str | None) -> str:
    """A part's name with only its letters and digits — "Bearing-6205 ZZ" and
    "BEARING 6205ZZ" are one part typed two ways. What the duplicate finder
    groups on, and the last fallback when matching a line to the catalogue."""
    return re.sub(r"[^0-9a-z]+", "", (name or "").lower())


class ItemIndex:
    """Where a document line's SKU or name finds its catalogue row.

    In order: the SKU, then an old SKU merged into the item (its `aliases`),
    then the name, then a merged name, then the name with punctuation and
    spacing ignored. The aliases are what keep a merge merged: a line typed
    later from an old shelf label or the old spelling lands on the item that
    absorbed it, instead of quietly re-creating the duplicate.
    """

    def __init__(self, items):
        self.by_sku: dict[str, InventoryItem] = {}
        self.by_name: dict[str, InventoryItem] = {}
        self.by_loose: dict[str, InventoryItem] = {}
        # MTP-0010 typed as mtp-010 or MTP10 is still MTP-0010.
        self.by_canon: dict[str, InventoryItem] = {}
        from app.services.sku_codes import canonical
        for i in items:
            if (i.sku or "").strip():
                self.by_sku[(i.sku or "").strip()] = i
                c = canonical(i.sku)
                if c:
                    self.by_canon.setdefault(c, i)
            self.by_name.setdefault(_key(i.name), i)
            self.by_loose.setdefault(loose_key(i.name), i)
        for i in items:                   # an item's own values beat an alias
            for a in (getattr(i, "aliases", None) or []):
                if (a.get("sku") or "").strip():
                    self.by_sku.setdefault(a["sku"].strip(), i)
                    c = canonical(a["sku"])
                    if c:
                        self.by_canon.setdefault(c, i)
                if a.get("name"):
                    self.by_name.setdefault(_key(a["name"]), i)
                    self.by_loose.setdefault(loose_key(a["name"]), i)

    def find(self, sku: str | None = None, name: str | None = None):
        wanted = (sku or "").strip()
        if wanted and wanted in self.by_sku:
            return self.by_sku[wanted]
        if wanted:
            from app.services.sku_codes import canonical
            c = canonical(wanted)
            if c and c in self.by_canon:
                return self.by_canon[c]
        if name:
            hit = self.by_name.get(_key(name))
            if hit is None and loose_key(name):
                hit = self.by_loose.get(loose_key(name))
            return hit
        return None


async def po_customer(db: AsyncSession, po):
    """The customer a supplier PO buys for — its job's, else its price
    request's; None for stock."""
    if getattr(po, "project_id", None):
        from app.models.operation import Project
        pj = await db.get(Project, po.project_id)
        if pj and pj.customer_id:
            return pj.customer_id
    if getattr(po, "price_request_id", None):
        from app.models.price_request import PriceRequest
        pr = await db.get(PriceRequest, po.price_request_id)
        if pr:
            return pr.customer_id
    return None


def po_money(po) -> tuple[str, float | None]:
    """The currency a PO's prices are in, and its rupiah rate."""
    cur = (getattr(po, "currency", None) or "IDR").upper()
    if cur == "IDR":
        return "IDR", None
    rate = float(getattr(po, "fx_rate", None) or 0) or None
    return cur, rate


async def _item_for(db: AsyncSession, *, name: str, uom: str | None,
                    unit_cost: float | None, category: str | None = None,
                    supplier_hint: str | None = None, sku: str | None = None,
                    link: str | None = None, currency: str | None = None,
                    fx_rate: float | None = None, customer_id=None) -> InventoryItem:
    """The inventory item this line is about, creating it if it is new.

    A stated SKU wins over the name: it is the identifier somebody chose,
    and once a price request has put a part in the catalogue under one, that
    is what the later documents are about. The name match stays as the
    fallback, because a supplier PO typed by hand still only has the name.
    """
    wanted = (sku or "").strip()
    items = (await db.scalars(select(InventoryItem))).all()
    # A stated code finds its part anywhere. By name, a customer's line looks
    # only among that customer's parts — the same name asked for by another
    # customer is that customer's part, numbered in its series.
    found = ItemIndex(items).find(wanted, None) if wanted else None
    if found is None:
        pool = [i for i in items if i.customer_id == customer_id] if customer_id else items
        found = ItemIndex(pool).find(None, name)
    if found is not None:
        # A later order at a different price is the current price. Zero
        # means "not stated on this line", which must not wipe a price
        # somebody already knows.
        if unit_cost:
            found.unit_cost = float(unit_cost)
            # The price and its currency travel together — an RMB price must
            # never be left labelled as rupiah.
            found.cost_currency = (currency or "IDR").upper()
            found.cost_fx_rate = fx_rate if found.cost_currency != "IDR" else None
        if uom and not found.uom:
            found.uom = uom
        # Same for the details a price request supplies and a purchase order
        # does not: fill a gap, never overwrite an answer.
        if category and not found.category:
            found.category = category[:120]
        if link and not found.link:
            found.link = link[:1000]
        return found
    # A new part's code is the next in its customer's series (MTP-0012), or
    # in the stock series (STK-0004) when it is for no one — never a typed
    # one, so the format holds (services/sku_codes).
    from app.services.sku_codes import code_for_new_item
    item = InventoryItem(
        sku=await code_for_new_item(db, customer_id),
        customer_id=customer_id,
        name=(name or "").strip()[:255],
        category=(category or None) and category[:120],
        uom=(uom or "pcs")[:20],
        unit_cost=float(unit_cost or 0),
        cost_currency=(currency or "IDR").upper() if unit_cost else "IDR",
        cost_fx_rate=(fx_rate if unit_cost and (currency or "IDR").upper() != "IDR" else None),
        current_stock=0,
        supplier_hint=supplier_hint,
        link=(link or None) and link[:1000],
        is_active=True,
    )
    db.add(item)
    await db.flush()
    return item


async def catalogue_from_price_request(db: AsyncSession, pr,
                                       user: User | None = None) -> list[str]:
    """Put a submitted price request's products into the catalogue — no stock.

    Asked for: *"when a price request is submitted put the product in the
    price request into the inventory and not the quantity. For quantity it
    comes from the purchasing PR."*

    That split is the whole design. A price request says a customer wants
    something; it does not say we have any. So this creates the item and
    writes **no movement at all** — the count stays where it was, which for
    a new part is zero. Stock arrives later, when purchasing opens a supplier
    PO for it, and leaves again on a delivery order. A price request that
    added quantity would put goods on the shelf that nobody has bought.

    The SKU is written back onto the request's own line, so from here on the
    request, the purchase order and the delivery order are all talking about
    the same catalogue row by identifier rather than by matching strings.
    """
    touched: list[str] = []
    lines = [dict(i) for i in (pr.items or [])]
    changed = False
    for line in lines:
        name = (line.get("description") or "").strip()
        if not name:
            continue
        item = await _item_for(
            db, name=name, uom=line.get("uom"), unit_cost=None,
            category=line.get("category"), sku=line.get("sku"),
            link=line.get("link"), customer_id=pr.customer_id,
        )
        if line.get("sku") != item.sku or not line.get("sku_locked"):
            line["sku"] = item.sku
            # In the catalogue now: the code is this part's, fixed.
            line["sku_locked"] = True
            changed = True
        touched.append(item.sku)
    if changed:
        pr.items = lines
    await db.flush()
    return touched


async def _move(db: AsyncSession, item: InventoryItem, *, delta: float,
                reason: str, reference: str, user: User | None,
                notes: str | None = None) -> None:
    item.current_stock = float(item.current_stock or 0) + float(delta)
    db.add(InventoryMovement(
        item_id=item.id, delta=float(delta), reason=reason,
        reference=reference, user_id=user.id if user else None, notes=notes,
    ))


async def _already_moved(db: AsyncSession, reference: str, reason: str) -> bool:
    """Whether this document's effect on stock is currently standing.

    Not simply "has it ever moved stock": a PO that was cancelled and then
    reopened has both its original movements and their reversals on file, and
    the goods are back on order. Counting only the originals would refuse to
    put them back on the shelf and leave the count permanently short.
    """
    # One pass over the document's own movements rather than two counts of
    # the whole table. Both halves are the same narrow index lookup, so
    # asking for them together is a single seek instead of two scans.
    row = (await db.execute(
        select(
            func.count(func.nullif(InventoryMovement.reason != reason, True)),
            func.count(func.nullif(
                InventoryMovement.reason != f"{reason}_reversed", True)),
        ).where(InventoryMovement.reference == reference,
                InventoryMovement.reason.in_((reason, f"{reason}_reversed")))
    )).first()
    done, undone = (row[0] or 0, row[1] or 0) if row else (0, 0)
    return done > undone


async def receive_purchase_order(db: AsyncSession, po, user: User | None = None,
                                 *, move_stock: bool = False) -> list[str]:
    """Register an open supplier PO's lines in the catalogue. Returns the SKUs.

    Moves no quantity by default: goods enter stock when they are received
    (`sync_received`), not when they are ordered. `move_stock=True` keeps the
    old behaviour for anything that still needs it.
    """
    ref = po.number
    if move_stock and await _already_moved(db, ref, "po_in"):
        return []
    touched: list[str] = []
    changed = False
    lines = [dict(i) for i in (po.items or [])]
    for line in lines:
        qty = float(line.get("qty") or 0)
        name = line.get("description") or line.get("name")
        if qty <= 0 or not (name or "").strip():
            continue
        item = await _item_for(
            db, name=name, uom=line.get("uom"),
            unit_cost=line.get("unit_price") or line.get("unit_cost"),
            category=line.get("category"), sku=line.get("sku"),
            link=line.get("link"),
            currency=po_money(po)[0], fx_rate=po_money(po)[1],
            customer_id=await po_customer(db, po),
        )
        if move_stock:
            await _move(db, item, delta=qty, reason="po_in", reference=ref,
                        user=user, notes=f"Ordered on {ref}")
        # The line now says which part of the catalogue it is, so the PO can
        # be read against the shelf without matching strings a second time.
        if line.get("sku") != item.sku:
            line["sku"] = item.sku
            changed = True
        touched.append(item.sku)
    if changed:
        po.items = lines
    await db.flush()
    return touched


async def po_contribution(db: AsyncSession, po) -> dict[UUID, float]:
    """What this purchase order currently contributes to each item's count.

    The net of every movement carrying the PO's number — the original `po_in`,
    any reversal, and every receiving correction since. Reading the net rather
    than tracking a separate figure is what makes syncing idempotent: run it
    twice and the second run computes a delta of zero, because the first run's
    movement is already part of the answer.
    """
    rows = (await db.execute(
        select(InventoryMovement.item_id,
               func.coalesce(func.sum(InventoryMovement.delta), 0))
        .where(InventoryMovement.reference == po.number)
        .group_by(InventoryMovement.item_id)
    )).all()
    return {r[0]: float(r[1] or 0) for r in rows}


async def sync_received(db: AsyncSession, po, received: dict[int, float],
                        user: User | None = None) -> list[dict]:
    """Put what actually turned up into stock.

    `received` maps a PO line number to the quantity now in the building for
    that line (a running total, not this delivery alone), and this moves each
    item to exactly that: `delta = received − whatever this PO has contributed
    so far`. Nothing has been contributed before the first receipt, so the
    first receipt adds everything that arrived; a second delivery adds the
    rest; a corrected count moves the difference either way. Running it twice
    moves nothing the second time.

    Lines absent from `received` are left alone — that is the difference
    between "five arrived" and "nothing has been said about this line yet", and
    conflating them would zero out every line somebody has not got to yet.

    Returns one row per line touched, saying what it did, because the caller
    has to show a person why their stock figure changed.
    """
    contribution = await po_contribution(db, po)
    lines = [dict(i) for i in (po.items or [])]
    out: list[dict] = []
    changed = False

    for idx, line in enumerate(lines, start=1):
        if idx not in received:
            continue
        qty_in = float(received[idx] or 0)
        if qty_in < 0:
            continue
        name = line.get("description") or line.get("name")
        if not (name or "").strip():
            continue
        item = await _item_for(
            db, name=name, uom=line.get("uom"),
            unit_cost=line.get("unit_price") or line.get("unit_cost"),
            category=line.get("category"), sku=line.get("sku"),
            link=line.get("link"),
            currency=po_money(po)[0], fx_rate=po_money(po)[1],
            customer_id=await po_customer(db, po),
        )
        # A line whose part the PO has not moved yet contributes nothing, which
        # is the right starting point: the delta is then the whole receipt.
        have = contribution.get(item.id, 0.0)
        delta = qty_in - have
        if abs(delta) > 1e-9:
            await _move(
                db, item, delta=delta, reason="gr_sync", reference=po.number,
                user=user,
                notes=(f"Received {qty_in:g} of {float(line.get('qty') or 0):g} "
                       f"on {po.number}"),
            )
            # Keep the running figure right for a second line pointing at the
            # same part — two lines of the same item on one order is ordinary.
            contribution[item.id] = qty_in
        if line.get("sku") != item.sku:
            line["sku"] = item.sku
            changed = True
        out.append({
            "line_no": idx, "sku": item.sku, "name": item.name,
            "ordered": float(line.get("qty") or 0), "received": qty_in,
            "delta": delta, "stock_now": float(item.current_stock or 0),
        })

    if changed:
        po.items = lines
    await db.flush()
    return out


async def rebase_to_receipts(db: AsyncSession, user: User | None = None) -> dict:
    """Re-base every order's stock contribution on its goods receipts.

    The one-off move from "stock rises when the PO opens" to "stock rises
    when it is received". Every order ends contributing exactly what its
    receipts say arrived — nothing for an order with no receipt, however long
    it has been open — written as movements against the order's number like
    every other change, so the ledger shows the re-basing rather than a
    number that jumped.
    """
    from app.models.purchasing import GoodsReceipt, SupplierPO

    pos = (await db.scalars(select(SupplierPO))).all()
    changed_pos = moved = 0
    for po in pos:
        if not (po.number or "").strip():
            continue
        receipts = (await db.scalars(
            select(GoodsReceipt).where(GoodsReceipt.po_id == po.id)
            .order_by(GoodsReceipt.created_at.asc()))).all()
        received: dict[int, float] = {}
        for gr in receipts:
            for row in (gr.items or []):
                try:
                    received[int(row.get("line_no"))] = float(row.get("qty") or 0)
                except (TypeError, ValueError):
                    continue
        target: dict = {}
        if po.status != "cancelled":
            for idx, line in enumerate(po.items or [], start=1):
                name = line.get("description") or line.get("name")
                if not (name or "").strip():
                    continue
                qty_in = received.get(idx, 0.0)
                item = await _item_for(
                    db, name=name, uom=line.get("uom"),
                    unit_cost=line.get("unit_price") or line.get("unit_cost"),
                    category=line.get("category"), sku=line.get("sku"),
                    link=line.get("link"),
                    currency=po_money(po)[0], fx_rate=po_money(po)[1],
                    customer_id=await po_customer(db, po),
                )
                target[item.id] = target.get(item.id, 0.0) + qty_in
        have = await po_contribution(db, po)
        touched = False
        for item_id in set(have) | set(target):
            delta = target.get(item_id, 0.0) - have.get(item_id, 0.0)
            if abs(delta) < 1e-9:
                continue
            item = await db.get(InventoryItem, item_id)
            if item is None:
                continue
            await _move(db, item, delta=delta, reason="gr_sync", reference=po.number,
                        user=user,
                        notes=f"Re-based to received on {po.number} — stock "
                              "now enters on receiving, not on ordering")
            moved += 1
            touched = True
        changed_pos += touched
    await db.flush()
    return {"orders": changed_pos, "movements": moved}


async def withdraw_purchase_order(db: AsyncSession, po,
                                  user: User | None = None) -> int:
    """Take back everything this order put on the shelf — however much arrived.

    Cancelling used to reverse the `po_in` movements alone, which was exact
    while an order's only effect was its ordered quantity. It is not any more:
    order ten, receive five, cancel, and reversing the ten against a shelf
    holding five drives the count to minus five.

    So this reverses the *net*: whatever the order currently contributes, it
    contributes nothing afterwards. Written as its own movement per item, like
    everything else here, so the ledger says the order was withdrawn rather
    than the number quietly changing.

    Reopening the order re-adds the ordered quantity (`receive_purchase_order`)
    and not the receiving corrections, which are a fact about a delivery rather
    than about the order. Syncing receiving again restores them — it computes
    its delta from the net, so it lands on the right figure from wherever it
    starts.
    """
    contribution = await po_contribution(db, po)
    done = 0
    for item_id, net in contribution.items():
        if abs(net) < 1e-9:
            continue
        item = await db.get(InventoryItem, item_id)
        if item is None:
            continue
        await _move(db, item, delta=-net, reason="po_in_reversed",
                    reference=po.number, user=user,
                    notes=f"Reversed — {po.number} withdrawn")
        done += 1
    await db.flush()
    return done


async def issue_delivery_order(db: AsyncSession, do, user: User | None = None) -> list[str]:
    """Take a delivery order's lines back out of stock.

    Only for parts the catalogue already knows: a delivery order is not where
    a part is introduced, and creating an item here to immediately drive it
    negative would fill the list with entries nobody ordered.
    """
    ref = do.number
    if await _already_moved(db, ref, "do_out"):
        return []
    touched: list[str] = []
    idx = ItemIndex((await db.scalars(select(InventoryItem))).all())
    for line in (do.items or []):
        qty = float(line.get("qty") or 0)
        # By SKU where the line carries one — it came from the price request
        # that created the catalogue row, so it is the exact answer. The name
        # match stays for lines that predate a SKU or were typed by hand.
        item = idx.find(line.get("sku"), line.get("description"))
        if qty <= 0 or item is None:
            continue
        await _move(db, item, delta=-qty, reason="do_out", reference=ref,
                    user=user, notes=f"Delivered on {ref}")
        touched.append(item.sku)
    await db.flush()
    # What was held on the shelf for this job goes out with it
    # (services/stock_use), and its HPP follows the job's rule.
    from app.services.stock_use import consume_for_delivery
    await consume_for_delivery(db, do)
    if getattr(do, "project_id", None):
        from app.services.ledger import sync_allocation_cogs
        await sync_allocation_cogs(db, do.project_id, created_by=user.id if user else None)
    return touched


async def reverse(db: AsyncSession, reference: str, reason: str,
                  user: User | None = None) -> int:
    """Undo what a document did to the count, exactly.

    Applies the inverse of every movement carrying this document's number and
    writes each one down as its own movement, so the ledger reads as what
    happened rather than as a number that quietly changed.
    """
    if not await _already_moved(db, reference, reason):
        # Already reversed, or never applied. Reversing twice would take the
        # goods off the shelf a second time on a document that only moved
        # them once.
        return 0
    rows = (await db.scalars(
        select(InventoryMovement).where(
            InventoryMovement.reference == reference,
            InventoryMovement.reason == reason,
        )
    )).all()
    if not rows:
        return 0
    # Only the most recent application: a PO cancelled, reopened and
    # cancelled again has two sets of movements, and this cancel undoes one.
    per_item: dict = {}
    for m in rows:
        per_item[m.item_id] = m
    rows = list(per_item.values())
    done = 0
    for m in rows:
        item = await db.get(InventoryItem, m.item_id)
        if not item:
            continue
        await _move(db, item, delta=-float(m.delta), reason=f"{reason}_reversed",
                    reference=reference, user=user,
                    notes=f"Reversed — {reference} withdrawn")
        done += 1
    await db.flush()
    if reason == "do_out":
        # A withdrawn delivery puts back what it took from a job's hold.
        from app.services.stock_use import restore_delivery
        await restore_delivery(db, reference)
    return done


async def stock_snapshot(db: AsyncSession, item_id: UUID) -> float:
    item = await db.get(InventoryItem, item_id)
    return float(item.current_stock or 0) if item else 0.0


async def backfill_item_currency(db: AsyncSession) -> int:
    """Label existing items with the currency their price was bought in.

    Items priced off a foreign-currency order before the currency was kept
    carry that order's number as a bare "rupiah" figure. Each item takes the
    currency and rate of the latest supplier PO line naming it (by SKU, else
    by name) whose price is the one the item holds.
    """
    from app.models.purchasing import SupplierPO

    pos = (await db.scalars(
        select(SupplierPO).where(SupplierPO.currency != "IDR")
        .order_by(SupplierPO.created_at.asc()))).all()
    if not pos:
        return 0
    items = (await db.scalars(select(InventoryItem))).all()
    by_sku = {(i.sku or "").strip(): i for i in items if (i.sku or "").strip()}
    by_name = {_key(i.name): i for i in items}
    fixed = 0
    for po in pos:                         # oldest first: the latest order wins
        cur, rate = po_money(po)
        for line in (po.items or []):
            item = by_sku.get((line.get("sku") or "").strip()) \
                or by_name.get(_key(line.get("description") or line.get("name")))
            price = float(line.get("unit_price") or line.get("unit_cost") or 0)
            if item is None or not price:
                continue
            if abs(float(item.unit_cost or 0) - price) < 0.005 \
                    and (item.cost_currency or "IDR") == "IDR":
                item.cost_currency = cur
                item.cost_fx_rate = rate
                fixed += 1
    await db.flush()
    return fixed


# ─── A PO's number changing, and what is on order ────────────────────────────
#
# Stock movements name the PO they belong to by its number. A PO renamed
# after it moved stock (PO-260924-001 → PO-LMJ-260924-001) left its old
# movements under a number no order has any more — so the old "stock rises
# when ordered" movement was never taken back when receiving began, and the
# goods were counted twice (ordered +138, received +138).

async def rename_po_references(db: AsyncSession, old: str | None, new: str | None) -> int:
    """Keep a renamed PO's stock movements under its new number."""
    from sqlalchemy import update
    if not old or not new or old == new:
        return 0
    res = await db.execute(update(InventoryMovement)
                           .where(InventoryMovement.reference == old)
                           .values(reference=new))
    return res.rowcount or 0


async def repair_renamed_po_references(db: AsyncSession) -> dict:
    """Movements under a PO number that no order has any more, matched back
    to the order they belong to: the one whose number ends the same way
    (PO-260924-001 → PO-LMJ-260924-001) and that orders the same item. Only
    an unambiguous match is repaired."""
    from app.models.purchasing import SupplierPO

    numbers = set((await db.scalars(select(SupplierPO.number))).all())
    orphans = [r for r in (await db.scalars(
        select(InventoryMovement.reference).distinct()
        .where(InventoryMovement.reference.like("PO-%")))).all()
        if r and r not in numbers]
    pos = (await db.scalars(select(SupplierPO))).all()
    repaired = []
    for ref in orphans:
        tail = ref[3:]
        cands = [p for p in pos if p.number and p.number != ref
                 and (p.number.endswith("-" + tail) or p.number.endswith(tail))]
        if len(cands) > 1:
            items = {i for i in (await db.scalars(select(InventoryMovement.item_id).where(
                InventoryMovement.reference == ref))).all()}
            skus = {it.sku for it in (await db.scalars(select(InventoryItem).where(
                InventoryItem.id.in_(items)))).all()}
            cands = [p for p in cands
                     if skus & {ln.get("sku") for ln in (p.items or [])}]
        if len(cands) == 1:
            await rename_po_references(db, ref, cands[0].number)
            repaired.append((ref, cands[0].number))
    await db.flush()
    return {"repaired": repaired}


async def on_order(db: AsyncSession, item_ids: list | None = None) -> dict:
    """What each item has on order and not yet received — per purchasing PO.

    Ordered: the PO's lines for the item. Received: what the PO has put on
    the shelf (its stock movements, net). An order not fully in is "on order"
    (partly received, if some came); a closed one with less is "short" — it
    was finished under what was ordered."""
    from app.models.purchasing import Supplier, SupplierPO

    pos = (await db.scalars(select(SupplierPO).where(
        SupplierPO.status.in_(("open", "partial", "received", "closed"))))).all()
    if not pos:
        return {}
    skus = {ln.get("sku") for p in pos for ln in (p.items or []) if ln.get("sku")}
    q = select(InventoryItem).where(InventoryItem.sku.in_(skus))
    if item_ids is not None:
        q = q.where(InventoryItem.id.in_(item_ids))
    by_sku = {it.sku: it for it in (await db.scalars(q)).all()}
    if not by_sku:
        return {}
    nums = [p.number for p in pos]
    got: dict = {}
    for ref, item_id, qty in (await db.execute(
            select(InventoryMovement.reference, InventoryMovement.item_id,
                   func.coalesce(func.sum(InventoryMovement.delta), 0))
            .where(InventoryMovement.reference.in_(nums))
            .group_by(InventoryMovement.reference, InventoryMovement.item_id))).all():
        got[(ref, item_id)] = float(qty or 0)
    sups = {s.id: s.name for s in (await db.scalars(select(Supplier).where(
        Supplier.id.in_({p.supplier_id for p in pos if p.supplier_id}))))}
    out: dict = {}
    for p in pos:
        ordered: dict = {}
        for ln in p.items or []:
            it = by_sku.get(ln.get("sku"))
            if it is not None:
                ordered[it.id] = ordered.get(it.id, 0.0) + float(ln.get("qty") or 0)
        for item_id, qty in ordered.items():
            received = got.get((p.number, item_id), 0.0)
            outstanding = round(qty - received, 4)
            if outstanding <= 1e-9:
                continue
            # Receiving marks an order "received" at its first delivery, so
            # only a closed order is done: what it is still missing is short.
            # Anything else not fully in is still on order (partly received).
            state = "short" if p.status == "closed" else "on_order"
            out.setdefault(item_id, []).append({
                "po_id": str(p.id), "po_number": p.number, "po_status": p.status,
                "supplier": sups.get(p.supplier_id), "eta": p.eta,
                "ordered": qty, "received": round(received, 4),
                "outstanding": outstanding, "state": state,
            })
    return out
