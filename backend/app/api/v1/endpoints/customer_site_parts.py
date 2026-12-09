"""The parts fitted at a customer's plant, station by station.

    Station  │ Parts │ Description          │ QTY │ Life time │ Last change │ Note
    Feeder   │ Chain │ ▸ Type 1 (collapses) │  2  │ 12 months │ 2026-03-01  │ …
             │ Pin   │ ▸ Type 1  ▸ Type 2   │     │           │             │

A station holds many parts; a part comes in one or more types; a type lists
the things it's made of, one per line, and carries files and links — ordinary
attachments with owner type `customer_part_type`, so they upload, open and
delete through /attachments like every other file.

The whole table is saved in one go (PUT), from step 3 of the customer's Edit
form. Rows and types keep the id the form gave them — a new one gets a uuid
made in the browser — so a file can be attached to a type the moment it has
been saved, without the form having to swap ids around.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record as audit_record
from app.core.db import get_db
from app.core.deps import get_current_user
from app.core.permissions import Role
from app.models.attachment import Attachment
from app.models.crm import Customer, CustomerSitePart, CustomerSitePartType
from app.models.user import User
from app.services import storage

router = APIRouter()

OWNER_TYPE = "customer_part_type"


class TypeIn(BaseModel):
    id: UUID | None = None
    name: str = ""
    items: list[str] = []


class PartIn(BaseModel):
    id: UUID | None = None
    station: str = ""
    part: str = ""
    qty: str | float | None = None
    unit: str | None = None
    life_time: str | None = None
    last_change: date | None = None
    note: str | None = None
    types: list[TypeIn] = []


class SitePartsIn(BaseModel):
    parts: list[PartIn] = []


async def _customer_for(db: AsyncSession, user: User, customer_id: UUID) -> Customer:
    c = await db.get(Customer, customer_id)
    if not c or c.is_deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
    role = Role(user.role)
    if role in (Role.CUSTOMER, Role.SUPPLIER):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    if role == Role.SALES and c.sales_pic_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your customer")
    return c


def _qty(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        q = Decimal(str(value).replace(",", "."))
    except InvalidOperation:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"QTY '{value}' isn't a number.")
    if q < 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "QTY can't be below zero.")
    return q


def _txt(value, limit: int) -> str | None:
    v = (value or "").strip()
    return v[:limit] or None


async def site_parts_out(db: AsyncSession, customer_id: UUID) -> dict:
    parts = (await db.scalars(
        select(CustomerSitePart).where(CustomerSitePart.customer_id == customer_id)
        .order_by(CustomerSitePart.sort_order, CustomerSitePart.created_at))).all()
    pids = [p.id for p in parts]
    types = (await db.scalars(
        select(CustomerSitePartType).where(CustomerSitePartType.part_id.in_(pids))
        .order_by(CustomerSitePartType.sort_order, CustomerSitePartType.created_at))).all() if pids else []
    tids = [t.id for t in types]
    atts = (await db.scalars(
        select(Attachment).where(Attachment.owner_type == OWNER_TYPE, Attachment.owner_id.in_(tids))
        .order_by(Attachment.created_at))).all() if tids else []
    names = {}
    who = {a.uploaded_by for a in atts if a.uploaded_by} | {p.updated_by for p in parts if p.updated_by}
    if who:
        names = {u.id: u.full_name for u in (await db.scalars(select(User).where(User.id.in_(who)))).all()}

    att_by_type: dict = {}
    for a in atts:
        att_by_type.setdefault(a.owner_id, []).append({
            "id": str(a.id), "filename": a.filename, "content_type": a.content_type,
            "size": a.size, "is_link": bool(a.external_url), "external_url": a.external_url,
            "uploaded_by": str(a.uploaded_by) if a.uploaded_by else None,
            "uploaded_by_name": names.get(a.uploaded_by),
        })
    types_by_part: dict = {}
    for t in types:
        types_by_part.setdefault(t.part_id, []).append({
            "id": str(t.id), "name": t.name, "items": list(t.items or []),
            "attachments": att_by_type.get(t.id, []),
        })

    stations: list[dict] = []
    index: dict[str, dict] = {}
    for p in parts:
        key = p.station.strip().lower()
        if key not in index:
            index[key] = {"station": p.station, "parts": []}
            stations.append(index[key])
        index[key]["parts"].append({
            "id": str(p.id), "station": p.station, "part": p.part,
            "qty": float(p.qty) if p.qty is not None else None, "unit": p.unit,
            "life_time": p.life_time,
            "last_change": p.last_change.isoformat() if p.last_change else None,
            "note": p.note, "types": types_by_part.get(p.id, []),
        })
    last = max(parts, key=lambda p: p.updated_at, default=None)
    return {
        "stations": stations,
        "part_count": len(parts),
        "updated_at": last.updated_at if last else None,
        "updated_by_name": names.get(last.updated_by) if last else None,
    }


@router.get("/{customer_id}/site-parts")
async def get_site_parts(customer_id: UUID, db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_user)):
    await _customer_for(db, user, customer_id)
    return await site_parts_out(db, customer_id)


@router.put("/{customer_id}/site-parts")
async def save_site_parts(customer_id: UUID, payload: SitePartsIn,
                          db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)):
    """Replace the whole table. Rows and types missing from the payload are
    removed, with their files."""
    c = await _customer_for(db, user, customer_id)

    existing_parts = {p.id: p for p in (await db.scalars(
        select(CustomerSitePart).where(CustomerSitePart.customer_id == customer_id))).all()}
    existing_types = {t.id: t for t in (await db.scalars(
        select(CustomerSitePartType).where(
            CustomerSitePartType.part_id.in_(list(existing_parts) or [uuid4()])))).all()}

    # An id the form sends must be new, or already this customer's.
    sent_part_ids = [p.id for p in payload.parts if p.id]
    sent_type_ids = [t.id for p in payload.parts for t in p.types if t.id]
    if len(set(sent_part_ids)) != len(sent_part_ids) or len(set(sent_type_ids)) != len(sent_type_ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The same row was sent twice.")
    foreign_parts = [i for i in sent_part_ids if i not in existing_parts]
    foreign_types = [i for i in sent_type_ids if i not in existing_types]
    if foreign_parts and (await db.scalars(
            select(CustomerSitePart.id).where(CustomerSitePart.id.in_(foreign_parts)))).first():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That row belongs to another customer.")
    if foreign_types and (await db.scalars(
            select(CustomerSitePartType.id).where(CustomerSitePartType.id.in_(foreign_types)))).first():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That type belongs to another customer.")

    keep_parts, keep_types = set(), set()
    for order, row in enumerate(payload.parts):
        station, part = _txt(row.station, 120), _txt(row.part, 200)
        if not station or not part:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Row {order + 1}: every part needs a station and a part name.")
        values = dict(
            station=station, part=part, qty=_qty(row.qty), unit=_txt(row.unit, 20),
            life_time=_txt(row.life_time, 120), last_change=row.last_change,
            note=_txt(row.note, 4000), sort_order=order, updated_by=user.id,
        )
        p = existing_parts.get(row.id) if row.id else None
        if p is None:
            p = CustomerSitePart(id=row.id or uuid4(), customer_id=customer_id, **values)
            db.add(p)
        else:
            for k, v in values.items():
                setattr(p, k, v)
        keep_parts.add(p.id)
        await db.flush()
        for t_order, trow in enumerate(row.types):
            name = _txt(trow.name, 200) or f"Type {t_order + 1}"
            items = [s.strip()[:500] for s in trow.items if s and s.strip()]
            t = existing_types.get(trow.id) if trow.id else None
            if t is None:
                t = CustomerSitePartType(id=trow.id or uuid4(), part_id=p.id, name=name,
                                         items=items, sort_order=t_order)
                db.add(t)
            else:
                t.part_id, t.name, t.items, t.sort_order = p.id, name, items, t_order
            keep_types.add(t.id)

    gone_types = [i for i in existing_types if i not in keep_types]
    gone_parts = [i for i in existing_parts if i not in keep_parts]
    if gone_types:
        for a in (await db.scalars(select(Attachment).where(
                Attachment.owner_type == OWNER_TYPE, Attachment.owner_id.in_(gone_types)))).all():
            await storage.delete(a.storage_path)
            await db.delete(a)
        await db.execute(delete(CustomerSitePartType).where(CustomerSitePartType.id.in_(gone_types)))
    if gone_parts:
        await db.execute(delete(CustomerSitePart).where(CustomerSitePart.id.in_(gone_parts)))
    await db.flush()

    await audit_record(db, actor=user, action="update", entity="customer_site_parts",
                       entity_id=c.id,
                       before={"parts": len(existing_parts), "types": len(existing_types)},
                       after={"parts": len(keep_parts), "types": len(keep_types),
                              "removed_parts": len(gone_parts), "removed_types": len(gone_types)})
    return await site_parts_out(db, customer_id)
