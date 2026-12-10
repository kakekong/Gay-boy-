"""File attachments for customer / quotation / project records."""

import re
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.deps import get_current_user
from app.core.permissions import Role
from app.models.attachment import Attachment
from app.models.user import User
from app.services import storage

router = APIRouter()


ALLOWED_OWNERS = {
    "customer", "quotation", "project", "approval_request",
    "supplier_po", "customer_po", "invoice", "delivery_order",
    "customer_contact", "employee", "price_request", "daily_log",
    "supplier", "supplier_contact", "supplier_price_request",
    "customer_part_type",
}
MAX_FILE_SIZE_MB = 20


def _attachment_visible_to(owner_type: str, role: Role) -> bool:
    """Who may list/open files of a given owner type, inside the internal app.

    - External portal users (customer/supplier) keep access to their own
      scoped files — their drawing/upload links resolve through here.
    - Supplier-side files (supplier_po) stay limited to director + purchasing.
    - Approval attachments stay viewable by the approval reviewers (manager +
      director) so they can see what they're signing off.
    - Customer / quotation / customer-PO files are visible to the sales side
      that files them, scoped per-rep by `_sales_owns_attachment`.
    - Anything not named here is director-only.
    """
    if role in (Role.CUSTOMER, Role.SUPPLIER):
        # Externals may only ever touch the owner types their portal shows.
        # Which specific ROW is theirs is enforced by _external_owns_attachment
        # below — this blanket used to `return True` for every owner type, which
        # let a portal login read employee HR docs, supplier POs and other
        # customers' files if it knew an id.
        return owner_type in ("project", "quotation", "invoice",
                              "delivery_order", "supplier_po", "customer")
    if owner_type == "supplier_po":
        return role in (Role.DIRECTOR, Role.PURCHASING)
    if owner_type == "supplier_price_request":
        # The vendor's own quotation sheet, their price list, the WhatsApp
        # screenshot the number came off. Same audience as the request.
        return role in (Role.PURCHASING, Role.DIRECTOR, Role.MANAGER, Role.ADMIN)
    if owner_type in ("supplier", "supplier_contact"):
        # The vendor's own paperwork — company deed, NPWP, bank details, an
        # ID card for the person who signs collections. Narrower than the
        # supplier row itself (which sales may read for names and ratings)
        # and wider than supplier_po, because the people who maintain the
        # directory are the ones who file these.
        return role in (Role.DIRECTOR, Role.PURCHASING, Role.MANAGER, Role.ADMIN)
    if owner_type == "approval_request":
        return role in (Role.MANAGER, Role.DIRECTOR)
    if owner_type == "project":
        # Project drawings are uploaded/reviewed by internal staff, so the same
        # internal set that can see the Drawings card may open the files.
        return role in (
            Role.DIRECTOR, Role.MANAGER, Role.ADMIN, Role.PURCHASING, Role.SALES,
        )
    if owner_type == "price_request":
        # Spec sheets / customer RFQ files ride on the PR. Same audience as
        # the PR page itself: sales files them, purchasing needs them to
        # cost the items, management oversees. (The file CONTENT may reveal
        # the customer — that's inherent to costing from a customer spec.)
        return role in (
            Role.SALES, Role.PURCHASING, Role.MANAGER, Role.DIRECTOR,
            Role.ADMIN, Role.FINANCE,
        )
    if owner_type in ("invoice", "delivery_order"):
        # Invoice + DO + faktur pajak files: admin issues, finance approves;
        # management can see. Sales of the customer's deal can see too.
        return role in (
            Role.ADMIN, Role.FINANCE, Role.MANAGER, Role.DIRECTOR, Role.SALES,
        )
    if owner_type == "customer_contact":
        # KTP / ID card files per PIC. Same audience as the customer record
        # itself — sales works with these people daily.
        return role in (
            Role.SALES, Role.ADMIN, Role.MANAGER, Role.DIRECTOR, Role.FINANCE,
        )
    if owner_type == "customer_part_type":
        # Drawings, spec sheets and links for a part fitted at the customer's
        # plant (Installed parts card). The customer's audience, plus
        # purchasing, who source the replacement from them.
        return role in (
            Role.SALES, Role.ADMIN, Role.MANAGER, Role.DIRECTOR, Role.FINANCE,
            Role.PURCHASING,
        )
    if owner_type == "employee":
        # Personnel docs — KTP, employment contract, NPWP (tax id), BPJS
        # (social-security id). HR files them; management/finance may view.
        return role in (
            Role.HR, Role.MANAGER, Role.DIRECTOR, Role.FINANCE,
        )
    if owner_type == "daily_log":
        # Work-journal attachments. The whole point of a daily log is
        # transparency of work, so any internal staffer may open them;
        # external portal users never touch them.
        return role not in (Role.CUSTOMER, Role.SUPPLIER)
    if owner_type in ("customer", "quotation", "customer_po"):
        # The sales rep is the one who FILES these — the customer's documents,
        # the quotation they wrote, the signed PO scan. They used to fall
        # through to director-only, so a rep could upload a file and then not
        # see it, which reads as "the upload failed". Which rep sees which row
        # is scoped by `_sales_owns_attachment` below: their own customers
        # only, the same boundary the rest of the app draws.
        return role in (
            Role.SALES, Role.ADMIN, Role.FINANCE, Role.MANAGER, Role.DIRECTOR,
        )
    return role == Role.DIRECTOR


async def _sales_owns_attachment(db: AsyncSession, me: User,
                                 owner_type: str, owner_id) -> bool:
    """Row-level scope for sales, mirroring `_sales_owns` in comments.py.

    A rep sees files on their own customers' documents and nobody else's —
    the boundary every other sales-facing endpoint already draws. Other
    internal roles are unscoped here; their role gate above is the whole rule.
    """
    if Role(me.role) is not Role.SALES:
        return True
    from app.models.crm import Customer
    if owner_type == "customer":
        cust = await db.get(Customer, owner_id)
        return bool(cust and cust.sales_pic_id == me.id)
    if owner_type == "quotation":
        from app.models.quotation import Quotation
        q = await db.get(Quotation, owner_id)
        if not q:
            return False
        # Named on it, or the customer is theirs — the same two ways the
        # quotation itself is reachable.
        if q.sales_pic_id == me.id:
            return True
        cust = await db.get(Customer, q.customer_id) if q.customer_id else None
        return bool(cust and cust.sales_pic_id == me.id)
    if owner_type == "customer_po":
        from app.models.customer_po import CustomerPO
        po = await db.get(CustomerPO, owner_id)
        if not po:
            return False
        cust = await db.get(Customer, po.customer_id) if po.customer_id else None
        return bool(cust and cust.sales_pic_id == me.id)
    if owner_type == "customer_part_type":
        from app.models.crm import CustomerSitePart, CustomerSitePartType
        t = await db.get(CustomerSitePartType, owner_id)
        part = await db.get(CustomerSitePart, t.part_id) if t else None
        cust = await db.get(Customer, part.customer_id) if part else None
        return bool(cust and cust.sales_pic_id == me.id)
    return True


async def _external_owns_attachment(db: AsyncSession, me: User,
                                    owner_type: str, owner_id) -> bool:
    """Row-level scope for customer/supplier portal accounts.

    A portal login may only open files that belong to ITS OWN customer (or, for
    suppliers, its own supplier POs). Without this, knowing a UUID was enough to
    read another company's documents.
    """
    role = Role(me.role)
    if role not in (Role.CUSTOMER, Role.SUPPLIER):
        return True
    from app.models.finance import Invoice
    from app.models.operation import DeliveryOrder, Project
    from app.models.purchasing import SupplierPO
    from app.models.quotation import Quotation

    if role == Role.SUPPLIER:
        if owner_type != "supplier_po" or not me.linked_supplier_id:
            return False
        po = await db.get(SupplierPO, owner_id)
        return bool(po and po.supplier_id == me.linked_supplier_id)

    cid = me.linked_customer_id
    if not cid:
        return False
    if owner_type == "customer":
        return owner_id == cid
    if owner_type == "project":
        p = await db.get(Project, owner_id)
        return bool(p and p.customer_id == cid)
    if owner_type == "quotation":
        q = await db.get(Quotation, owner_id)
        return bool(q and q.customer_id == cid)
    if owner_type == "invoice":
        inv = await db.get(Invoice, owner_id)
        return bool(inv and inv.customer_id == cid)
    if owner_type == "delivery_order":
        do = await db.get(DeliveryOrder, owner_id)
        if not do:
            return False
        p = await db.get(Project, do.project_id) if do.project_id else None
        return bool(p and p.customer_id == cid)
    return False


_DRAWING_ATT_ID = re.compile(r"/attachments/([0-9a-fA-F-]{36})/download")


async def _drawing_kind_of(db: AsyncSession, project_id, attachments: list) -> dict:
    """Which of a project's files are drawings, and whose.

    A drawing's PDF is stored as an ordinary project attachment, so the
    Drawings card can hide a row and leave the file sitting in the Attachments
    list for anyone to open — which is not hiding it. This works out, for each
    file, whether it belongs to a customer drawing, a supplier drawing, or
    neither, so the same wall applies to both surfaces.

    Three signals, in order of how much they can be trusted:

    1. The description stamped at upload (`[drawing:supplier]`) — exact, and
       survives the drawing being revised or deleted.
    2. The `file_url` of a live drawing row — covers files uploaded before
       that stamp existed, but not ones a revision has since superseded.
    3. The uploader's role. A project drawing filed by purchasing is the
       vendor's; this is the same rule the column migration used to classify
       existing rows, applied to the files those rows left behind.
    """
    from app.models.operation import Drawing

    out: dict = {}
    live: dict = {}
    rows = (await db.scalars(
        select(Drawing).where(Drawing.project_id == project_id))).all()
    for drw in rows:
        m = _DRAWING_ATT_ID.search(drw.file_url or "")
        if m:
            try:
                live[UUID(m.group(1))] = drw.kind or "customer"
            except ValueError:
                pass

    uploader_roles: dict = {}
    ids = {a.uploaded_by for a in attachments if a.uploaded_by}
    if ids:
        for u in (await db.scalars(select(User).where(User.id.in_(ids)))).all():
            uploader_roles[u.id] = u.role

    for a in attachments:
        desc = a.description or ""
        if not desc.startswith("[drawing"):
            continue
        if desc.startswith("[drawing:supplier]"):
            out[a.id] = "supplier"
        elif desc.startswith("[drawing:customer]"):
            out[a.id] = "customer"
        elif a.id in live:
            out[a.id] = live[a.id]
        else:
            out[a.id] = ("supplier"
                         if uploader_roles.get(a.uploaded_by) == "purchasing"
                         else "customer")
    return out


async def _daily_log_read_ok(db: AsyncSession, me: User, owner_id) -> bool:
    """Daily-log files: readable by the log's owner or an overseer only.

    The generic role rule (any internal staffer) is a coarse gate; this
    row-level check matches the /team endpoint that actually surfaces log
    ids, so a leaked/guessed id can't expose a peer's journal files.
    """
    from app.models.daily_log import DailyLog
    log = await db.get(DailyLog, owner_id)
    if log is None:
        return True  # nothing to protect; list simply returns empty
    if log.user_id == me.id:
        return True
    return Role(me.role) in (Role.HR, Role.MANAGER, Role.DIRECTOR)


async def _part_type_exists(db: AsyncSession, owner_type: str, owner_id) -> None:
    """A file for an installed-part type needs the type saved first — the
    Edit form saves the table before it uploads — or it would hang on
    nothing and never show."""
    if owner_type != "customer_part_type":
        return
    from app.models.crm import CustomerSitePartType
    if not await db.get(CustomerSitePartType, owner_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "Save the parts table first, then attach.")


def _safe_filename(name: str) -> str:
    name = name.strip().replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", name)[:200]
    return name or "file"


def _resolve_uploader(db: AsyncSession, uploader_id):
    return uploader_id


async def _to_out(db: AsyncSession, a: Attachment) -> dict:
    uploader = await db.get(User, a.uploaded_by) if a.uploaded_by else None
    is_link = bool(a.external_url)
    return {
        "id": str(a.id),
        "owner_type": a.owner_type,
        "owner_id": str(a.owner_id),
        "filename": a.filename,
        "content_type": a.content_type,
        "size": a.size,
        "description": a.description,
        "uploaded_by": str(a.uploaded_by) if a.uploaded_by else None,
        "uploaded_by_name": uploader.full_name if uploader else None,
        "uploaded_at": a.created_at,
        "is_link": is_link,
        "external_url": a.external_url,
        # Links open directly; files stream through the download route.
        "download_url": a.external_url if is_link
        else f"/api/v1/attachments/{a.id}/download",
    }


def _project_shelf_barred(role: Role) -> bool:
    """Whether this role may browse or add to a project's general file shelf.

    A project's shelf is a free-for-all: anyone who can open the job drops
    anything on it, and in practice that is where purchasing puts the packing
    list and the freight invoice — the customs pack admin was taken off. So
    browsing it walks straight around the walls the project page's own cards
    draw. Admin gets the customer PO's documents instead, which is the
    paperwork they actually invoice and ship against.

    Sales is barred for the same reason and more so: the project page shows
    them the customer-facing shell only — no work orders, no drawings, no
    deliveries, no invoices, no supplier POs — and a shelf carrying exactly
    those documents hands all of it back through one card. Their own
    customer's PO document sits on the customer PO, where they filed it.

    Reading and writing are the same question, so this gates both. What it
    does NOT gate is downloading by id: that is how the customer drawing
    these roles *are* entitled to gets fetched, and `download_attachment`
    applies the drawing-kind wall on its own.
    """
    return role in (Role.ADMIN, Role.SALES)


@router.get("")
async def list_attachments(
    owner_type: str = Query(...),
    owner_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
    me: User = Depends(get_current_user),
):
    if owner_type not in ALLOWED_OWNERS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid owner_type")
    if not _attachment_visible_to(owner_type, Role(me.role)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed to view these files")
    if owner_type == "project" and _project_shelf_barred(Role(me.role)):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "The project's file shelf isn't yours to browse — the customer "
            "PO's documents are on the project page instead.",
        )
    if owner_type == "daily_log" and not await _daily_log_read_ok(db, me, owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your daily log")
    if not await _external_owns_attachment(db, me, owner_type, owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed to view these files")
    if not await _sales_owns_attachment(db, me, owner_type, owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your customer's files")
    rows = (await db.scalars(
        select(Attachment)
        .where(Attachment.owner_type == owner_type, Attachment.owner_id == owner_id)
        .order_by(Attachment.created_at.desc())
    )).all()
    if owner_type == "project":
        # Drawing files follow the drawing's own audience, not the project's.
        from app.api.v1.endpoints.operation import _may_see_drawing
        kinds = await _drawing_kind_of(db, owner_id, rows)
        rows = [a for a in rows
                if a.id not in kinds
                or _may_see_drawing(Role(me.role), kinds[a.id])]
    return [await _to_out(db, a) for a in rows]


@router.get("/all")
async def list_all_attachments(
    db: AsyncSession = Depends(get_db),
    me: User = Depends(get_current_user),
    owner_type: str | None = Query(None),
    q: str | None = Query(None),
    limit: int = Query(200, ge=1, le=10000),
):
    """Director-only: every attachment in the system. Useful for auditing
    drawings/invoices/proofs uploaded by sales, suppliers, customers."""
    from app.core.permissions import Role
    if Role(me.role) != Role.DIRECTOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Director only")
    stmt = select(Attachment).order_by(Attachment.created_at.desc()).limit(limit)
    if owner_type:
        stmt = stmt.where(Attachment.owner_type == owner_type)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            (Attachment.filename.ilike(like)) | (Attachment.description.ilike(like))
        )
    rows = (await db.scalars(stmt)).all()
    return [await _to_out(db, a) for a in rows]


@router.post("", status_code=201)
async def upload_attachment(
    owner_type: str = Form(...),
    owner_id: UUID = Form(...),
    description: str | None = Form(None),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    me: User = Depends(get_current_user),
):
    if owner_type not in ALLOWED_OWNERS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid owner_type")
    # Uploading is the same question as reading: if you may not see the files
    # on a record, you may not put one there either.
    #
    # This used to gate external portal accounts only, leaving internal staff
    # able to attach to anything. That produced both halves of one bug. The
    # visible half: upload a customer file, get 403 listing it, conclude the
    # upload failed. The quiet half: sales, purchasing and admin could write
    # into an EMPLOYEE record — KTP, employment contract, NPWP, BPJS — which
    # only HR, finance and management may read. Asking the read rule first
    # makes the two symmetric by construction.
    if not _attachment_visible_to(owner_type, Role(me.role)):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Not allowed to attach files here")
    if owner_type == "project" and _project_shelf_barred(Role(me.role)):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "The project's file shelf isn't yours to add to")
    if not await _external_owns_attachment(db, me, owner_type, owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Not allowed to attach files here")
    if not await _sales_owns_attachment(db, me, owner_type, owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Not your customer's record")
    await _part_type_exists(db, owner_type, owner_id)
    if owner_type == "daily_log":
        # Only the log's owner may attach to it (overseers can read, not add).
        from app.models.daily_log import DailyLog
        log = await db.get(DailyLog, owner_id)
        if log is None or log.user_id != me.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "You can only attach files to your own daily log")
    # Read into memory to check size (small projects ok)
    data = await file.read()
    size = len(data)
    if size == 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty file")
    if size > MAX_FILE_SIZE_MB * 1024 * 1024:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"File too large (max {MAX_FILE_SIZE_MB} MB)",
        )

    safe_name = _safe_filename(file.filename or "file")
    storage_path = await storage.save(data, filename=safe_name,
                                      owner_type=owner_type, owner_id=owner_id,
                                      db=db)

    a = Attachment(
        owner_type=owner_type,
        owner_id=owner_id,
        filename=safe_name,
        content_type=file.content_type,
        size=size,
        storage_path=storage_path,
        description=description,
        uploaded_by=me.id,
    )
    db.add(a)
    await db.flush()
    return await _to_out(db, a)


class LinkIn(BaseModel):
    owner_type: str
    owner_id: UUID
    url: str
    label: str | None = None


@router.post("/link", status_code=201)
async def add_link(
    payload: LinkIn,
    db: AsyncSession = Depends(get_db),
    me: User = Depends(get_current_user),
):
    """Attach an external LINK (Google Drive, Dropbox, …) instead of a file.

    Same owner types and permissions as file upload — the difference is the
    'attachment' is a URL, so it survives Space rebuilds that wipe uploaded
    files.

    "Same permissions" was a claim this route did not keep: it checked the
    owner type was legal and, for a daily log, that the log was yours, and
    nothing else. Every wall the upload route draws — who may file against
    this owner type at all, the project shelf, a rep's own customers, an
    external portal's own rows — could be walked around by pasting a link
    instead of choosing a file. They are applied here now, in the same order.
    """
    if payload.owner_type not in ALLOWED_OWNERS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid owner_type")
    if not _attachment_visible_to(payload.owner_type, Role(me.role)):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Not allowed to attach files here")
    if payload.owner_type == "project" and _project_shelf_barred(Role(me.role)):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "The project's file shelf isn't yours to add to")
    if not await _external_owns_attachment(db, me, payload.owner_type,
                                           payload.owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Not allowed to attach files here")
    if not await _sales_owns_attachment(db, me, payload.owner_type,
                                        payload.owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Not your customer's record")
    await _part_type_exists(db, payload.owner_type, payload.owner_id)
    if payload.owner_type == "daily_log":
        from app.models.daily_log import DailyLog
        log = await db.get(DailyLog, payload.owner_id)
        if log is None or log.user_id != me.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "You can only attach to your own daily log")
    url = (payload.url or "").strip()
    if not url:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Link URL cannot be empty")
    if not (url.startswith("http://") or url.startswith("https://")):
        url = "https://" + url
    url = url[:1000]
    label = (payload.label or "").strip() or url
    a = Attachment(
        owner_type=payload.owner_type,
        owner_id=payload.owner_id,
        filename=label[:255],
        content_type="link",
        size=0,
        storage_path="",        # no file on disk for a link
        external_url=url,
        uploaded_by=me.id,
    )
    db.add(a)
    await db.flush()
    return await _to_out(db, a)


# Who opens a project's import documents (Others included): the roles the
# Logistics card shows to — purchasing files them, the director signs them,
# finance books against them. Nobody else, even with the file's id.
_IMPORT_DOC_ROLES = {Role.PURCHASING, Role.DIRECTOR, Role.FINANCE}


async def _is_import_doc(db: AsyncSession, a: Attachment) -> bool:
    """Is this file one of its project's import documents?"""
    if a.owner_type != "project":
        return False
    from app.models.operation import Project
    p = await db.get(Project, a.owner_id)
    for e in ((p.import_docs or {}) if p else {}).values():
        if str((e or {}).get("attachment_id") or "") == str(a.id):
            return True
        if any(str(f.get("attachment_id")) == str(a.id) for f in (e or {}).get("files") or []):
            return True             # one of "Others"
    return False


@router.get("/{attachment_id}/download")
async def download_attachment(
    attachment_id: UUID,
    inline: bool = Query(False, description="Render in browser instead of forcing a download"),
    db: AsyncSession = Depends(get_db),
    me: User = Depends(get_current_user),
):
    a = await db.get(Attachment, attachment_id)
    if not a:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if (not _attachment_visible_to(a.owner_type, Role(me.role))
            and not (Role(me.role) == Role.FINANCE and await _is_import_doc(db, a))):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed to view this file")
    if Role(me.role) not in _IMPORT_DOC_ROLES and await _is_import_doc(db, a):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Import documents are purchasing's, finance's and the director's")
    if a.owner_type == "daily_log" and not await _daily_log_read_ok(db, me, a.owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your daily log")
    if not await _external_owns_attachment(db, me, a.owner_type, a.owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed to view this file")
    if not await _sales_owns_attachment(db, me, a.owner_type, a.owner_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your customer's files")
    if a.owner_type == "project":
        # A file hidden from the list but downloadable by id is not hidden.
        from app.api.v1.endpoints.operation import _may_see_drawing
        kind = (await _drawing_kind_of(db, a.owner_id, [a])).get(a.id)
        if kind and not _may_see_drawing(Role(me.role), kind):
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                f"A {kind} drawing isn't yours to open")
    # Link attachments have no file on disk — send the caller to the URL.
    if a.external_url:
        return RedirectResponse(a.external_url)
    data = await storage.load(a.storage_path)
    if data is None:
        raise HTTPException(status.HTTP_410_GONE, "File missing from storage")
    media_type = a.content_type or "application/octet-stream"
    # inline=1 lets the browser render PDFs/images directly in a new tab
    # instead of always triggering a save dialog.
    disposition = "inline" if inline else "attachment"
    # The uploader chose this content type. A file a browser would run as a
    # page — HTML, XHTML, XML, script — goes out as plain text and as a
    # download, so it can only ever be read, never executed (see
    # FilePreviewModal for the same wall on the app side).
    if _runs_as_page(media_type, a.filename):
        media_type = "text/plain; charset=utf-8"
        disposition = "attachment"
    # Served through the API rather than as a presigned bucket URL, so the
    # role checks above stay the only way to reach a file. A presigned link
    # would work without a token for as long as it lived.
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition":
                f'{disposition}; filename="{a.filename}"',
            # Never guess a type from the bytes, and if the response is ever
            # opened as a document anyway, give it no scripts, no origin and
            # nothing to load.
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'",
        },
    )


_PAGE_TYPES = ("text/html", "application/xhtml", "text/xml", "application/xml",
               "javascript", "ecmascript", "text/xsl", "multipart/related", "message/rfc822")
_PAGE_EXTS = (".html", ".htm", ".xhtml", ".xht", ".xml", ".xsl", ".xslt", ".js", ".mjs",
              ".mht", ".mhtml", ".shtml")


def _runs_as_page(content_type: str | None, filename: str | None) -> bool:
    """Would a browser treat this file as a page that can run scripts?

    SVG is left as an image — the app only ever shows it in an <img>, where
    scripts don't run, and the sandbox header covers it if it's opened
    directly."""
    ct = (content_type or "").split(";")[0].strip().lower()
    if any(t in ct for t in _PAGE_TYPES) or (ct.endswith("+xml") and ct != "image/svg+xml"):
        return True
    return (filename or "").lower().endswith(_PAGE_EXTS)


@router.delete("/{attachment_id}", status_code=204)
async def delete_attachment(
    attachment_id: UUID,
    db: AsyncSession = Depends(get_db),
    me: User = Depends(get_current_user),
):
    a = await db.get(Attachment, attachment_id)
    if not a:
        raise HTTPException(status.HTTP_404_NOT_FOUND)

    # The director may remove anything. Everyone else — admin included — may
    # remove only what they attached themselves.
    #
    # Admin used to sit with the director here, which made the desk that files
    # most of the paperwork also the desk that could quietly unfile anybody
    # else's. "I uploaded it" is a claim only one person can make about a given
    # file, so it is the cleanest boundary available, and it leaves exactly one
    # account able to override it.
    if Role(me.role) != Role.DIRECTOR and a.uploaded_by != me.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "This file was attached by somebody else — only they or the "
            "director can remove it.")

    # And past a certain point a file stops being your working copy and starts
    # being evidence for a decision somebody made on it.
    if Role(me.role) != Role.DIRECTOR:
        locked = await _attachment_locked(db, a)
        if locked:
            raise HTTPException(status.HTTP_409_CONFLICT, locked)

    await storage.delete(a.storage_path)  # best-effort; never blocks the row delete
    await db.delete(a)
    return None


async def _attachment_locked(db: AsyncSession, a: Attachment) -> str | None:
    """Has the document this file hangs on been settled? Returns why, or None.

    A file attached to a live quotation is a working document — the wrong
    revision, a duplicate, a scan that came out blank — and removing it is
    tidying. The moment the deal is Won, the price request approved or the
    customer's order signed off, the same file is part of what those decisions
    were made on, and removing it edits the record behind a decision rather
    than tidying a shelf.

    The director is not asked this question: somebody has to be able to remove
    a file that should never have been there, and that is the account whose
    signature the lock exists to protect.

    Anything not named here is unlocked. This is a rule about the handful of
    documents that carry a sign-off, not a blanket freeze on the filing
    cabinet — a customer's own record, a supplier's paperwork and a daily log
    have no such moment and should not pretend to.
    """
    owner, oid = a.owner_type, a.owner_id

    if owner == "quotation":
        from app.models.quotation import Quotation
        q = await db.get(Quotation, oid)
        if q and q.status in ("won", "partially_won"):
            return (f"Quotation {q.number} is marked Won — its files are part "
                    "of the record now. Ask the director to remove one.")
        return None

    if owner == "price_request":
        from app.models.price_request import PriceRequest
        pr = await db.get(PriceRequest, oid)
        if pr and pr.status == "approved":
            return (f"Price request {pr.number} is approved — its files are "
                    "part of the record now. Ask the director to remove one.")
        return None

    if owner == "customer_po":
        from app.models.customer_po import CustomerPO
        po = await db.get(CustomerPO, oid)
        if po and po.status not in ("pending_approval", "pending_finance",
                                    "rejected", "draft"):
            return (f"Customer PO {po.number} is approved — its files are part "
                    "of the record now. Ask the director to remove one.")
        return None

    if owner == "project":
        # Import documents live on the project as ordinary attachments, keyed
        # from `Project.import_docs`. An approved one is what the director
        # signed to let the delivery be confirmed, so it is exactly the kind of
        # file this rule is about. Project files that are NOT import documents
        # — drawings' backing files, a photo somebody added to the shelf — are
        # not, and stay removable by whoever put them there.
        from app.models.operation import Project
        p = await db.get(Project, oid)
        for key, entry in ((p.import_docs or {}) if p else {}).items():
            if str((entry or {}).get("attachment_id") or "") != str(a.id):
                continue
            if (entry or {}).get("status") == "approved":
                from app.api.v1.endpoints.operation import DOC_LABELS
                base = key.split("@", 1)[0]   # "<doc>@<supplier>" per vendor
                label = DOC_LABELS.get(base, base)
                return (f"The {label} on this project is approved — the "
                        "delivery was confirmed against it. Ask the director "
                        "to remove it.")
            return None
        return None

    return None
