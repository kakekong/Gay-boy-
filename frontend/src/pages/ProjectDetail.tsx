import { Fragment, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft, Briefcase, Building2, FileText, Calendar, Truck, Receipt,
  ShoppingCart, Wrench, Plus, CheckCircle, XCircle, ShieldCheck,
  Loader2, Hammer, User as UserIcon, Trash2, Tag, HelpCircle, ArrowRight, Link2,
  Pencil, Save, FileDown, Stamp, PackageCheck,
  Check, AlertCircle, RefreshCw, Boxes,
} from "lucide-react";
import clsx from "clsx";
import { api } from "@/api/client";
import { DealCheck } from "@/components/DealCheck";
import { downloadFile } from "@/lib/download";
import { useAuthStore } from "@/store/auth";
import { useT, t as tt, T, locale } from "@/store/lang";
import { UserLink } from "@/components/UserLink";
import { AttachmentsSection } from "@/components/AttachmentsSection";
import { CommentThread } from "@/components/CommentThread";
import { ShippingTimeline } from "@/components/ShippingTimeline";
import { ShippingTimelineEditor } from "@/components/ShippingTimelineEditor";
import { FilePreviewModal } from "@/components/FilePreviewModal";
import { NewDeliveryOrderModal } from "@/components/NewDeliveryOrderModal";
import { InvoiceLinesEditor } from "@/components/InvoiceLines";
import { QuotedMoney } from "@/components/QuotedMoney";
import { OrderLines } from "@/components/OrderLines";

const STATUS_CHIP: Record<string, string> = {
  new:              "bg-ink-100 text-ink-700",
  drawing:          "bg-cyan-50 text-cyan-700",
  drawing_approved: "bg-cyan-100 text-cyan-800",
  purchasing:       "bg-teal-50 text-teal-700",
  production:       "bg-violet-50 text-violet-700",
  qc:               "bg-amber-50 text-amber-700",
  packaging:        "bg-yellow-50 text-yellow-700",
  delivered:        "bg-lime-50 text-lime-700",
  invoiced:         "bg-orange-50 text-orange-700",
  paid:             "bg-emerald-50 text-emerald-700",
  closed:           "bg-emerald-100 text-emerald-800",
};

// Mirrors backend PROJECT_STATUS_ORDER: purchasing files a supplier PO
// first, then supplier posts a drawing → director approves → ops runs
// production/QC/packaging → finance/admin close out → payment.
const PIPELINE_STAGES = [
  "new", "purchasing", "drawing", "drawing_approved",
  "production", "qc", "packaging", "delivered", "invoiced", "paid", "closed",
];

// What actually moves a project out of each stage. Every line mirrors the
// real trigger in the backend — the event that calls advance_project_status —
// not the idealised workflow, so nobody waits on a step the code never checks.
// `needs` is a hard gate the API enforces; `note` is context, not a blocker.
type StageGuide = {
  who: [string, string];
  action: [string, string];
  where: [string, string];
  needs?: [string, string];
  note?: [string, string];
};

const STAGE_GUIDE: Record<string, StageGuide> = {
  new: {
    who: ["Purchasing files it, the director approves",
          "Pembelian yang membuat, direktur menyetujui"],
    action: ["Raise the supplier PO for this project and get it approved.",
             "Buat PO supplier untuk proyek ini lalu mintakan persetujuan."],
    where: ["Purchasing → Purchase orders (the director decides in /approvals)",
            "Pembelian → Purchase order (direktur memutuskan di /approvals)"],
  },
  purchasing: {
    who: ["Supplier, purchasing, admin or the director",
          "Supplier, pembelian, admin atau direktur"],
    action: ["Upload the technical drawing. Any submitted drawing moves the project here.",
             "Unggah gambar teknis. Gambar apa pun yang diajukan memindahkan proyek ke tahap ini."],
    where: ["The Drawings card below — or the supplier uploads it from their portal",
            "Kartu Gambar di bawah — atau supplier mengunggah dari portalnya"],
  },
  drawing: {
    who: ["The director — or the customer on their portal",
          "Direktur — atau pelanggan lewat portalnya"],
    action: ["Approve the submitted drawing. A rejection sends it back for revision instead.",
             "Setujui gambar yang diajukan. Penolakan mengembalikannya untuk revisi."],
    where: ["The Drawings card below (Approve / Request revision)",
            "Kartu Gambar di bawah (Setujui / Minta revisi)"],
    needs: ["A drawing must be uploaded and awaiting a decision.",
            "Harus ada gambar yang sudah diunggah dan menunggu keputusan."],
  },
  drawing_approved: {
    who: ["Purchasing, a manager or the director",
          "Pembelian, manajer atau direktur"],
    action: ["Confirm the goods have shipped — that is what opens the ops board.",
             "Konfirmasi barang sudah dikirim — itulah yang membuka papan operasi."],
    where: ["The Logistics card below → Confirm delivery",
            "Kartu Logistik di bawah → Konfirmasi pengiriman"],
    needs: ["Every required import document must be director-approved first.",
            "Semua dokumen impor yang diwajibkan harus disetujui direktur lebih dulu."],
  },
  production: {
    who: ["Purchasing, admin or the director",
          "Pembelian, admin atau direktur"],
    action: ["Record the QC result as a pass, or file a QC work order on the ops board.",
             "Catat hasil QC sebagai lulus, atau buat work order QC di papan operasi."],
    where: ["The QC card below, or Work orders → new QC work order",
            "Kartu QC di bawah, atau Work order → work order QC baru"],
    note: ["A QC fail keeps the project here — and blocks the final invoice.",
           "QC gagal menahan proyek di sini — dan memblokir faktur final."],
  },
  qc: {
    who: ["Purchasing, admin or the director",
          "Pembelian, admin atau direktur"],
    action: ["File the packaging work order once the goods are ready to pack.",
             "Buat work order pengemasan begitu barang siap dikemas."],
    where: ["Work orders → new work order, stage 'packaging'",
            "Work order → work order baru, tahap 'pengemasan'"],
  },
  packaging: {
    who: ["Admin", "Admin"],
    action: ["Confirm the customer received the goods. This also closes any open delivery orders.",
             "Konfirmasi pelanggan sudah menerima barang. Ini juga menutup semua surat jalan terbuka."],
    where: ["The Delivery card below → Customer received",
            "Kartu Pengiriman di bawah → Pelanggan menerima"],
    note: ["Upload the delivery proof and let finance verify it before confirming.",
           "Unggah bukti pengiriman dan minta keuangan memverifikasinya sebelum konfirmasi."],
  },
  delivered: {
    who: ["Finance", "Keuangan"],
    action: ["Approve the invoice with its faktur pajak number — approval is the trigger, not issuing.",
             "Setujui faktur dengan nomor faktur pajaknya — persetujuan itu pemicunya, bukan penerbitan."],
    where: ["Finance → Pending invoices",
            "Keuangan → Faktur menunggu"],
    needs: ["The final invoice has to be issued first, and issuing it needs QC recorded as a pass.",
            "Faktur final harus diterbitkan dulu, dan penerbitannya butuh QC tercatat lulus."],
  },
  invoiced: {
    who: ["Finance", "Keuangan"],
    action: ["Record the payment once you can see it in the bank. Paying in full closes the project outright.",
             "Catat pembayaran begitu terlihat di rekening. Pelunasan penuh langsung menutup proyek."],
    where: ["Finance → Payment verification, or the invoice card → Enter payment manually",
            "Keuangan → Verifikasi pembayaran, atau kartu faktur → Catat pembayaran manual"],
    note: ["A part payment leaves the invoice 'partial' and the project here until the rest lands.",
           "Pembayaran sebagian membuat faktur 'sebagian' dan proyek tetap di sini sampai sisanya masuk."],
  },
  paid: {
    who: ["Nobody — it is automatic", "Tidak ada — otomatis"],
    action: ["The payment that settles the invoice closes the project in the same step.",
             "Pembayaran yang melunasi faktur menutup proyek pada langkah yang sama."],
    where: ["No action needed", "Tidak perlu tindakan"],
  },
};

// A job wholly from our stock: nothing to buy, ship in or receive. Only the
// stages that read differently are here; the rest are STAGE_GUIDE's.
const STOCK_STAGE_GUIDE: Record<string, StageGuide> = {
  new: {
    who: ["Sales or admin files the customer drawing; the director approves or skips it",
          "Sales atau admin mengunggah gambar pelanggan; direktur menyetujui atau melewatinya"],
    action: ["Nothing to buy — everything is held on our shelf. Clear the customer drawing: approved, or skipped by the director for a catalogue part.",
             "Tidak ada yang dibeli — semua barang ditahan di gudang. Selesaikan gambar pelanggan: disetujui, atau dilewati direktur untuk barang katalog."],
    where: ["The Customer drawings card below",
            "Kartu Gambar pelanggan di bawah"],
  },
  drawing_approved: {
    who: ["Purchasing or the director", "Pembelian atau direktur"],
    action: ["Set the date to deliver and press \"Pick from stock\" — that opens the pick list.",
             "Isi tanggal kirim lalu tekan \"Ambil dari stok\" — itu membuka daftar ambil."],
    where: ["The Ready from stock card below", "Kartu Siap dari stok di bawah"],
  },
  production: {
    who: ["The warehouse, then operations", "Gudang, lalu operasi"],
    action: ["Pick the held goods off the shelf, then record the QC result.",
             "Ambil barang yang ditahan dari rak, lalu catat hasil QC."],
    where: ["Work orders → Pick list, then the QC card",
            "Work order → Daftar ambil, lalu kartu QC"],
  },
};
// The stage bar on a job from stock: there is no supplier PO and nothing to
// produce — the goods come off our shelf.
const STOCK_STAGE_LABEL: Record<string, [string, string]> = {
  purchasing: ["From stock", "Dari stok"],
  production: ["Picking", "Pengambilan"],
};

const WO_STAGES = ["receiving", "warehousing", "qc", "packaging", "delivery"];

// Mirror of the backend's _WO_STAGE_MIN_PROJECT_STATUS. The WO board can't
// get ahead of the project: a 'packaging' WO can only be filed once the
// project itself has reached qc, etc. Keep this in lockstep with the
// server-side check in operation.py so the UI never offers a stage the
// backend will reject.
const WO_STAGE_MIN_PROJECT_STATUS: Record<string, string> = {
  receiving:   "production",
  warehousing: "production",
  qc:          "production",   // creating a QC WO bumps project 'production' → 'qc'
  packaging:   "qc",           // creating a packaging WO bumps 'qc' → 'packaging'
  delivery:    "packaging",    // delivery WO ships out after packaging
};
// Short suffixes used to auto-generate the WO code per stage, e.g.
// WO-PRJ-2026-0006-PKG for a packaging work order.
const WO_STAGE_SUFFIX: Record<string, string> = {
  receiving: "RCV", warehousing: "WRS", qc: "QC",
  packaging: "PKG", delivery: "DLY",
};

// Indonesian display labels for backend status/stage keys. Display only —
// the keys themselves are still what the code compares and sends.
const STATUS_LABEL_ID: Record<string, string> = {
  new: "baru", purchasing: "pembelian", drawing: "gambar",
  drawing_approved: "gambar disetujui", production: "produksi", qc: "QC",
  packaging: "pengemasan", invoiced: "difakturkan", delivered: "terkirim",
  paid: "lunas", closed: "tutup",
};
// "qc" humanises to "Qc" under the CSS capitalize the stage chips use, which
// reads wrong for an initialism. Only the English side needs the override.
const STATUS_LABEL_EN: Record<string, string> = { qc: "QC" };
const WO_STAGE_LABEL_ID: Record<string, string> = {
  receiving: "penerimaan", warehousing: "pergudangan", qc: "QC",
  packaging: "pengemasan", delivery: "pengiriman",
};
const DRAWING_STATUS_LABEL_ID: Record<string, string> = {
  approved: "disetujui", submitted: "diajukan",
  revision_requested: "revisi diminta", rejected: "ditolak",
};
const DOC_STATUS_LABEL_ID: Record<string, string> = {
  approved: "disetujui", rejected: "ditolak", pending: "menunggu",
};
const INVOICE_STATUS_LABEL_ID: Record<string, string> = {
  approved: "disetujui", pending_finance: "menunggu keuangan",
  rejected: "ditolak", issued: "terbit", partial: "sebagian",
  overdue: "jatuh tempo", paid: "lunas",
};
const CLAIM_STATUS_LABEL_ID: Record<string, string> = {
  verified: "terverifikasi", rejected: "ditolak", pending: "menunggu",
};
const SUPPLIER_PO_STATUS_LABEL_ID: Record<string, string> = {
  open: "terbuka", received: "diterima",
  pending_approval: "menunggu persetujuan", cancelled: "dibatalkan",
};
const DELIVERY_MODE_LABEL_ID: Record<string, string> = {
  local: "lokal", direct_import: "impor langsung", agent: "lewat agen",
};

const idr = (n: number) => "Rp " + new Intl.NumberFormat("id-ID").format(Math.round(n || 0));
const pct = (n: number) => `${(n * 100).toFixed(1)}%`;

export default function ProjectDetailPage() {
  const { id } = useParams<{ id: string }>();
  const nav = useNavigate();
  const qc = useQueryClient();
  const t = useT();
  // Display label for a backend status key: humanised English key, or the
  // Indonesian label from the given map when the app is in Indonesian.
  const sl = (key: string, map: Record<string, string>) => {
    const en = (key ?? "").replace(/_/g, " ");
    return t(en, map[key] ?? en);
  };
  // Project stage label — same as sl() but honours the English overrides.
  const stageLabel = (key: string) =>
    t(STATUS_LABEL_EN[key] ?? (key ?? "").replace(/_/g, " "), STATUS_LABEL_ID[key] ?? key);
  // Purchasing sees the project's procurement detail (items, work orders,
  // drawings, deliveries) but not its deal economics — PO value, margins,
  // or invoice amounts. The backend nulls these for purchasing too.
  const showMoney = useAuthStore((s) => s.user?.role) !== "purchasing";
  // Drawing files are viewable by the director only (internal app).
  const role = useAuthStore((s) => s.user?.role) ?? "";
  const userId = useAuthStore((s) => s.user?.id) ?? "";
  // Import paperwork is procurement's file — purchasing collects it, the
  // director signs it off. Finance gets the card read-only (and may open the
  // documents); the backend sends `logistics: null` to everyone else, admin
  // included, so the card drops out for them.
  const canLogistics = ["purchasing", "director"].includes(role);
  // "Others" takes finance's files too — the freight invoice, the duty slip.
  const canOthers = canLogistics || role === "finance";
  const isOps = ["manager", "director", "admin"].includes(role);
  const isAdmin = ["admin", "director"].includes(role);
  // Admin specifically — `isAdmin` above also admits the director, who has
  // no walls to walk around.
  const isAdminDesk = role === "admin";
  // "Money viewer" — who may see amounts/totals. NOT who may act on finance forms.
  const isFinance = ["finance", "admin", "manager", "director"].includes(role);
  // Strict finance approval role — finance alone gets the "Approve invoice +
  // enter faktur pajak" form on the project page. Not the director: a backstop
  // that is never the right person to ask is a second answer to whose job it
  // is. They can still clear a queued request from the approvals inbox.
  const canFinanceApprove = role === "finance";
  // The customer-facing close-out: issue the invoice + delivery order, then
  // put the faktur pajak number on it. Admin shares this with finance — it is
  // the paperwork end of their own job. What stays finance-only is the money
  // that follows: recording payments, and deleting an invoice outright.
  const canInvoiceDesk = canFinanceApprove || role === "admin";
  // The desk that issues delivery orders, and so the desk that fixes a
  // wrong one or withdraws a duplicate — while nobody has signed off on it.
  const canEditDelivery = ["admin", "director", "manager"].includes(role);
  // Releasing the document itself is finance's signature on company
  // paperwork; the manager stands in.
  // Matches _DO_APPROVERS on the server: the delivery order is finance's,
  // and finance's alone.
  const canApproveDelivery = role === "finance";
  // Who the server lets browse the project's file shelf — mirrors
  // `_attachment_visible_to("project")` minus the roles barred from it.
  const canSeeProjectShelf = ["director", "manager", "purchasing"].includes(role);
  // Internal staff upload the drawing (on behalf of the supplier); the director
  // signs it off. The drawing file is viewable by either of those.
  const canApproveDrawing = ["director", "manager", "admin"].includes(role);
  // Only purchasing / admin / director may file or move work orders — the
  // backend enforces the same set. Sales/finance/hr never touch WOs.
  const canManageWO = ["purchasing", "admin", "director"].includes(role);
  // Sales sees only the customer-facing shell of a project (header,
  // pipeline, sales rep, shipping timeline view). Every internal card —
  // work orders, drawings, deliveries, invoices, supplier POs, logistics,
  // QC, margins — stays hidden so the sales role never leaks internal
  // ops or money detail. The customer's project timeline lives on the
  // portal; this is the internal page.
  const isSales = role === "sales";
  const canSeeOpsDetails = !isSales;
  // Purchasing buys; they do not bill and they do not ship to the customer.
  // The customer's own PO, the invoice raised against it, the delivery order
  // and the faktur pajak number are the customer side of the job — and a PO
  // number or a tax-invoice number names the customer in all but words,
  // which is the one thing this role is deliberately kept away from. The
  // sourcing half stays: price request, supplier orders and their shipments,
  // drawings, work orders, dates. The server sends none of it either, so
  // these cards would otherwise render empty or 403.
  const canSeeCustomerDocs = canSeeOpsDetails && role !== "purchasing";

  const data = useQuery({
    queryKey: ["project-full", id],
    queryFn: () => api.get(`/operation/projects/${id}/full`).then((r) => r.data),
    enabled: !!id,
  });

  const refresh = () => qc.invalidateQueries({ queryKey: ["project-full", id] });

  const [newWoCode, setNewWoCode] = useState("");
  const [newWoStage, setNewWoStage] = useState("receiving");
  const [flashErr, setFlashErr] = useState<string | null>(null);
  // Which stage's "how do I move on" guide is open. Null = follow the project's
  // own stage, so the card is always answering the question you actually have;
  // clicking another chip lets you read ahead without changing anything.
  const [guideStage, setGuideStage] = useState<string | null>(null);

  // Auto-fill the WO code field as WO-{project}-{stage-suffix} so ops doesn't
  // have to type it. Re-syncs whenever stage changes or the project data
  // arrives; user can still type over it for a custom code.
  const projectCode: string | undefined = data.data?.project?.code;
  const defaultWoCode = projectCode
    ? `WO-${projectCode}-${WO_STAGE_SUFFIX[newWoStage] ?? newWoStage.toUpperCase()}`
    : "";
  useEffect(() => {
    if (defaultWoCode) setNewWoCode(defaultWoCode);
  }, [defaultWoCode]);
  const [drawingFile, setDrawingFile] = useState<File | null>(null);
  // The invoice just issued, whose lines are being written in the pop-up.
  const [linesFor, setLinesFor] = useState<string | null>(null);
  // Bumped after an upload so the file picker forgets the name it was showing.
  const [drawingPick, setDrawingPick] = useState(0);
  // Link mode is its own flag rather than "is the URL box non-empty", so the
  // form doesn't snap back to the file picker the moment the box is cleared.
  const [drawingLinkMode, setDrawingLinkMode] = useState(false);
  const [drawingLink, setDrawingLink] = useState("");
  const [drawingNotes, setDrawingNotes] = useState("");
  const [revFiles, setRevFiles] = useState<Record<string, File | null>>({});
  // Per-DO proof upload form (file + optional courier/tracking).
  const [doProof, setDoProof] = useState<Record<string, {
    file?: File | null; courier?: string; tracking?: string;
  }>>({});
  // The delivery order / invoice currently being corrected, if any. One row
  // at a time on each table — an edit is a small, deliberate act.
  const [doEdit, setDoEdit] = useState<Record<string, {
    number: string; split_index: string; courier: string; tracking_no: string;
  }>>({});
  // The faktur pajak number for the director's one-press sign-off.
  const [bothFp, setBothFp] = useState("");
  // The delivery order is filled in, not generated — same as a quotation or
  // a PO, and for the same reason: what goes on the truck today is a
  // decision, not a copy of the order.
  const [newDoOpen, setNewDoOpen] = useState(false);
  const [invEdit, setInvEdit] = useState<Record<string, {
    number: string; due_date: string; amount: string; tax_amount: string;
  }>>({});

  const onErr = (e: any) => alert(
    e?.response?.data?.errors?.[0]?.message
      ?? e?.response?.data?.detail
      ?? e?.message
      ?? tt("Operation failed", "Operasi gagal")
  );

  // Skipping the drawing has two outcomes that look identical on screen —
  // done, and sent to the director — so it is the one action here that has to
  // say which happened rather than just refreshing under the reader.
  const [skipNote, setSkipNote] = useState<string | null>(null);
  // Which receiving work order has its counting panel open, if any.
  const [receivingWo, setReceivingWo] = useState<string | null>(null);

  // Project files live behind the authenticated API. A plain <a href> opens a
  // new tab with no auth token (and, in prod, hits the frontend origin instead
  // of the API), which bounces to login. We used to fetch the blob ourselves
  // and window.open() it — but that popup is opened from an async callback,
  // which Safari blocks outright and Chrome blocks too once the click's
  // transient activation has expired on a slow request, so "View" did nothing.
  // Render the file in-page instead, same as every other file list in the app.
  const [preview, setPreview] = useState<
    { id: string; filename: string; contentType: string | null } | null
  >(null);
  const openPreview = (
    ref: string | null | undefined,
    filename?: string | null,
    contentType?: string | null,
  ) => {
    // Accepts either a bare attachment id or a /attachments/{id}/download URL.
    const raw = ref || "";
    const id = raw.match(/attachments\/([0-9a-fA-F-]{36})\/download/)?.[1] ?? raw;
    if (!id) {
      alert(tt("This file is missing its attachment.", "Berkas ini tidak punya lampiran."));
      return;
    }
    setPreview({
      id,
      filename: filename || tt("file", "berkas"),
      contentType: contentType ?? null,
    });
  };
  const addWO = useMutation({
    mutationFn: (vars: { stage: string; code?: string }) =>
      api.post(`/operation/projects/${id}/work-orders`, {
        code: vars.code ?? newWoCode, stage: vars.stage,
      }),
    // Don't blank the code after submit — leave the auto-default visible
    // so the user can switch stage and submit again without re-typing.
    onSuccess: () => { refresh(); },
    onError: onErr,
  });
  const completeWO = useMutation({
    mutationFn: (woId: string) =>
      api.patch(`/operation/work-orders/${woId}`, null, { params: { completed: true } }),
    onSuccess: refresh,
    onError: onErr,
  });
  // A card filed by mistake — wrong stage, wrong project, added twice. Without
  // this the only way off the board is to tick it complete, which says work
  // was done that nobody did. Deleting is not undoing: the project's stage
  // stays where it got to and received goods stay received (the server's
  // docstring explains why), so the confirm text says so rather than letting
  // somebody expect a rollback.
  const deleteWO = useMutation({
    mutationFn: (woId: string) => api.delete(`/operation/work-orders/${woId}`),
    onSuccess: refresh,
    onError: onErr,
  });
  const uploadDeliveryProof = useMutation({
    mutationFn: (body: { doId: string; file: File; courier?: string; tracking?: string }) => {
      const fd = new FormData();
      fd.append("file", body.file);
      if (body.courier != null) fd.append("courier", body.courier);
      if (body.tracking != null) fd.append("tracking_no", body.tracking);
      return api.post(`/operation/deliveries/${body.doId}/proof`, fd);
    },
    onSuccess: refresh, onError: onErr,
  });
  const verifyDelivery = useMutation({
    mutationFn: (doId: string) => api.post(`/operation/deliveries/${doId}/verify`),
    onSuccess: refresh, onError: onErr,
  });
  const markDelivered = useMutation({
    mutationFn: (doId: string) => api.patch(`/operation/deliveries/${doId}/delivered`),
    onSuccess: refresh,
    onError: onErr,
  });
  // Correcting or withdrawing a delivery order before anyone signs off on
  // it. Issuing an invoice raises a DO alongside it, so a double-press
  // leaves a duplicate shipment that would otherwise sit there forever
  // asking for proof.
  const editDelivery = useMutation({
    mutationFn: (body: { doId: string; patch: Record<string, any> }) =>
      api.patch(`/operation/deliveries/${body.doId}`, body.patch),
    onSuccess: () => { setDoEdit({}); refresh(); },
    onError: onErr,
  });
  const deleteDelivery = useMutation({
    mutationFn: (doId: string) => api.delete(`/operation/deliveries/${doId}`),
    onSuccess: refresh, onError: onErr,
  });
  // Finance releasing the sheet for issue — after which the system
  // generates it and the row is frozen to match the paper.
  const approveDelivery = useMutation({
    mutationFn: (doId: string) => api.post(`/operation/deliveries/${doId}/approve`),
    onSuccess: refresh, onError: onErr,
  });
  const unapproveDelivery = useMutation({
    mutationFn: (doId: string) => api.post(`/operation/deliveries/${doId}/unapprove`),
    onSuccess: refresh, onError: onErr,
  });

  // Drawings: internal upload + director sign-off.
  const uploadDrawing = useMutation({
    mutationFn: (body: {
      file?: File; linkUrl?: string; notes: string;
      kind: "customer" | "supplier"; sourceId?: string;
    }) => {
      const fd = new FormData();
      if (body.file) fd.append("file", body.file);
      if (body.linkUrl) fd.append("link_url", body.linkUrl);
      if (body.notes) fd.append("notes", body.notes);
      fd.append("kind", body.kind);
      if (body.sourceId) fd.append("source_drawing_id", body.sourceId);
      return api.post(`/operation/projects/${id}/drawings`, fd);
    },
    onSuccess: refresh, onError: onErr,
  });
  const decideDrawing = useMutation({
    mutationFn: (body: { drawingId: string; decision: string; notes?: string }) =>
      api.post(`/operation/drawings/${body.drawingId}/decide`, {
        decision: body.decision, notes: body.notes,
      }),
    onSuccess: refresh, onError: onErr,
  });
  const reuploadDrawing = useMutation({
    mutationFn: (body: { drawingId: string; file: File }) => {
      const fd = new FormData();
      fd.append("file", body.file);
      return api.post(`/operation/drawings/${body.drawingId}/reupload`, fd);
    },
    onSuccess: refresh, onError: onErr,
  });
  const deleteDrawing = useMutation({
    mutationFn: (drawingId: string) => api.delete(`/operation/drawings/${drawingId}`),
    onSuccess: refresh, onError: onErr,
  });

  // Some jobs have no drawing. A catalogue part bought off the shelf has
  // nothing to draw and nothing for the customer to approve, and the drawing
  // gate held those anyway — so people uploaded a placeholder and approved it,
  // which puts an approved drawing on the record for a job that never had one.
  // The director declares it instead; everyone else asks and it goes to the
  // approvals queue (202).
  const skipDrawing = useMutation({
    mutationFn: (reason: string) =>
      api.post(`/operation/projects/${id}/skip-drawing`, { reason })
        .then((r) => r.data),
    onSuccess: (res: any) => {
      refresh();
      setSkipNote(res?.status === "pending_approval"
        ? tt("Sent to the director to approve skipping the drawing.",
             "Dikirim ke direktur untuk menyetujui melewati gambar.")
        : tt("Drawing skipped — logistics can start.",
             "Gambar dilewati — logistik bisa dimulai."));
    },
    onError: onErr,
  });
  // The director answering a skip request from the drawings card — the same
  // decision as in the Approvals inbox, so the person who asked hears back.
  const decideSkip = useMutation({
    mutationFn: (b: { reqId: string; approve: boolean; notes?: string }) =>
      api.post(`/approvals/${b.reqId}/${b.approve ? "approve" : "reject"}`, null,
               { params: b.notes ? { notes: b.notes } : {} }),
    onSuccess: (_r, b) => {
      refresh();
      setSkipNote(b.approve
        ? tt("Approved — the drawing stage is skipped and logistics can start.",
             "Disetujui — tahap gambar dilewati dan logistik bisa dimulai.")
        : tt("Declined — the drawing stage stays.", "Ditolak — tahap gambar tetap."));
    },
    onError: onErr,
  });
  const unskipDrawing = useMutation({
    mutationFn: () => api.post(`/operation/projects/${id}/unskip-drawing`),
    onSuccess: () => {
      refresh();
      setSkipNote(tt("The drawing stage is back on this job.",
                     "Tahap gambar dikembalikan pada proyek ini."));
    },
    onError: onErr,
  });

  // The supplier's own drawing, skipped on its own — the director's call.
  const skipSupplierDrawing = useMutation({
    mutationFn: (b: { skip: boolean; reason?: string }) =>
      api.post(`/operation/projects/${id}/${b.skip ? "skip" : "unskip"}-supplier-drawing`,
               b.skip ? { reason: b.reason } : undefined),
    onSuccess: refresh, onError: onErr,
  });

  // Post-drawing logistics (purchasing)
  const setLogistics = useMutation({
    mutationFn: (body: Record<string, any>) =>
      api.patch(`/operation/projects/${id}/logistics`, body),
    onSuccess: refresh, onError: onErr,
  });
  const uploadDoc = useMutation({
    mutationFn: (body: { key: string; file?: File; linkUrl?: string; supplierId?: string | null }) => {
      const fd = new FormData();
      if (body.file) fd.append("file", body.file);
      if (body.linkUrl) fd.append("link_url", body.linkUrl);
      // Whose shipment the document belongs to — each supplier files its own.
      if (body.supplierId) fd.append("supplier_id", body.supplierId);
      return api.post(`/operation/projects/${id}/import-docs/${body.key}/upload`, fd);
    },
    onSuccess: refresh, onError: onErr,
  });
  // A file under "Others" filed by mistake comes off again.
  const removeOther = useMutation({
    mutationFn: (body: { attachmentId: string; supplierId?: string | null }) =>
      api.delete(`/operation/projects/${id}/import-docs/other/${body.attachmentId}`, {
        params: body.supplierId ? { supplier_id: body.supplierId } : {},
      }),
    onSuccess: refresh, onError: onErr,
  });
  const decideDoc = useMutation({
    mutationFn: (body: { key: string; decision: string; note?: string; supplierId?: string | null }) =>
      api.post(`/operation/projects/${id}/import-docs/${body.key}/decide`, {
        decision: body.decision, note: body.note,
        supplier_id: body.supplierId || undefined,
      }),
    onSuccess: refresh, onError: onErr,
  });
  const confirmDelivery = useMutation({
    mutationFn: () => api.post(`/operation/projects/${id}/confirm-delivery`),
    onSuccess: refresh, onError: onErr,
  });

  // Operations QC + admin/finance close-out
  const recordQC = useMutation({
    mutationFn: (body: { decision: string; findings?: string }) =>
      api.post(`/operation/projects/${id}/qc`, body),
    onSuccess: refresh, onError: onErr,
  });
  const issueInvoice = useMutation({
    mutationFn: (body: {
      amount?: number; invoiceFile?: File | null; doFile?: File | null;
      invoiceType?: "dp" | "final" | "single";
      /** Raise the delivery order in the same press when none exists yet.
       *  False means "bill against the DO already on the project", which is
       *  the two-step path and what the server insists on otherwise. */
      createDeliveryOrder?: boolean;
    }) => {
      const fd = new FormData();
      if (body.amount != null) fd.append("amount", String(body.amount));
      if (body.invoiceFile) fd.append("invoice_file", body.invoiceFile);
      if (body.doFile) fd.append("delivery_order_file", body.doFile);
      fd.append("invoice_type", body.invoiceType ?? "final");
      // A DP invoice is billed BEFORE delivery, so it never carries a DO.
      const withDo = (body.invoiceType ?? "final") !== "dp"
        && body.createDeliveryOrder === true;
      fd.append("create_delivery_order", withDo ? "true" : "false");
      return api.post(`/operation/projects/${id}/issue-invoice`, fd);
    },
    // Straight on to its lines: the names the customer reads are written by
    // hand, and the moment it is issued is when the person knows them.
    onSuccess: (r: any) => {
      refresh();
      const newId = r?.data?.invoice?.id ?? r?.data?.data?.invoice?.id;
      if (newId) setLinesFor(newId);
    },
    // A project is billed once — a second invoice is refused, and the
    // message names the one already there. No "raise another anyway".
    onError: onErr,
  });
  // The delivery order on its own — the first of the two documents.
  const issueDeliveryOrder = useMutation({
    mutationFn: (courier?: string) => {
      const fd = new FormData();
      // A field, even an empty one: the endpoint takes a multipart body, and
      // an empty FormData is a multipart body with no parts, which the
      // server rejects as malformed rather than as "nothing to read".
      fd.append("courier", courier ?? "");
      return api.post(`/operation/projects/${id}/delivery-order`, fd);
    },
    onSuccess: refresh, onError: onErr,
  });
  // The director signing both at once, for a small order where waiting for
  // two people is the only thing left to do.
  const approveBoth = useMutation({
    mutationFn: (fpNo: string) => {
      const fd = new FormData();
      fd.append("faktur_pajak_no", fpNo);
      return api.post(`/operation/projects/${id}/approve-documents`, fd);
    },
    onSuccess: refresh, onError: onErr,
  });
  const approveInvoice = useMutation({
    mutationFn: (body: { invoiceId: string; fpNo: string; fpFile?: File | null }) => {
      const fd = new FormData();
      fd.append("faktur_pajak_no", body.fpNo);
      if (body.fpFile) fd.append("faktur_pajak_file", body.fpFile);
      return api.post(`/finance/invoices/${body.invoiceId}/approve`, fd);
    },
    onSuccess: refresh, onError: onErr,
  });
  // Finance putting the faktur pajak number on afterwards — the tax record
  // arrives from e-Faktur on its own schedule, not at sign-off.
  const setFakturPajak = useMutation({
    mutationFn: (body: { invoiceId: string; fpNo: string }) =>
      api.post(`/finance/invoices/${body.invoiceId}/faktur-pajak`,
               { faktur_pajak_no: body.fpNo || null }),
    onSuccess: refresh, onError: onErr,
  });
  const deleteInvoice = useMutation({
    // For duplicates and re-tests. The backend refuses if the invoice has
    // any verified payments (would orphan a ledger entry), and admin may
    // only withdraw one finance has not approved yet. Pending claims + file
    // rows are cleaned up alongside the invoice.
    mutationFn: (invoiceId: string) =>
      api.delete(`/finance/invoices/${invoiceId}`),
    onSuccess: refresh, onError: onErr,
  });
  // Fixing what an invoice asks for, before finance signs it off.
  const editInvoice = useMutation({
    mutationFn: (body: { invoiceId: string; patch: Record<string, any> }) =>
      api.patch(`/finance/invoices/${body.invoiceId}`, body.patch),
    onSuccess: () => { setInvEdit({}); refresh(); },
    onError: onErr,
  });
  const customerReceived = useMutation({
    mutationFn: () => api.post(`/operation/projects/${id}/customer-received`),
    onSuccess: refresh, onError: onErr,
  });
  // Director-only escape hatch for stale/test projects. Soft-deletes on
  // the backend so the audit/history chain isn't orphaned. Navigates back
  // to the Projects list on success so the deleted row disappears from
  // view immediately.
  const deleteProject = useMutation({
    mutationFn: () => api.delete(`/operation/projects/${id}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["projects"] });
      nav("/projects");
    },
    onError: onErr,
  });
  // The same endpoint the Payment-verification page uses: recorded and
  // verified in one stroke, because finance reading the bank statement is
  // the verification. There is no other way in — customers do not submit.
  // Fully paying the invoice auto-advances the project to paid → closed.
  const recordManualPayment = useMutation({
    mutationFn: async (body: {
      invoiceId: string; amount: number; paidAt?: string;
      method?: string; reference?: string; notes?: string; file?: File | null;
    }) => {
      let attachmentId: string | null = null;
      if (body.file) {
        const fd = new FormData();
        fd.append("owner_type", "invoice");
        fd.append("owner_id", body.invoiceId);
        fd.append("description", "payment_proof");
        fd.append("file", body.file);
        const up = await api.post("/attachments", fd, {
          headers: { "Content-Type": "multipart/form-data" },
        });
        attachmentId = up.data?.id ?? null;
      }
      return api.post("/payments/manual", {
        invoice_id: body.invoiceId,
        amount: body.amount,
        paid_at: body.paidAt || null,
        method: body.method || null,
        reference: body.reference || null,
        notes: body.notes || null,
        attachment_id: attachmentId,
      });
    },
    onSuccess: () => {
      refresh();
      qc.invalidateQueries({ queryKey: ["claims"] });
      qc.invalidateQueries({ queryKey: ["open-invoices"] });
      qc.invalidateQueries({ queryKey: ["ar-aging"] });
    },
    onError: onErr,
  });
  // Per-invoice manual-payment form state.
  const [payForm, setPayForm] = useState<Record<string, {
    amount?: string; paidAt?: string; method?: string; reference?: string;
    notes?: string; file?: File | null;
  }>>({});
  const [qcFindings, setQcFindings] = useState("");
  const [invAmount, setInvAmount] = useState("");
  const [invType, setInvType] = useState<"dp" | "final">("final");
  // Per-invoice finance-approval form state (FP number + FP file).
  const [fpForm, setFpForm] = useState<Record<string, { no: string; file?: File | null }>>({});
  // The number typed in after approval, per invoice.
  const [fpLate, setFpLate] = useState<Record<string, string>>({});

  // Inline edit for target / actual delivery dates.
  const patchProject = useMutation({
    mutationFn: (body: Record<string, string | null>) =>
      api.patch(`/operation/projects/${id}`, body).then((r) => r.data),
    onSuccess: (data: any) => {
      refresh();
      if (data?.pending_approval) {
        alert(tt(
          "Shipping/delivery date change submitted to the director for approval.",
          "Perubahan tanggal kirim/pengiriman dikirim ke direktur untuk persetujuan.",
        ));
      }
    },
    onError: onErr,
  });

  if (data.isLoading) return <div className="muted text-sm">{t("Loading…", "Memuat…")}</div>;
  if (data.isError) {
    const e: any = data.error;
    const httpStatus = e?.response?.status;
    const msg = e?.response?.data?.errors?.[0]?.message ?? e?.message
      ?? t("Failed to load project", "Gagal memuat proyek");
    return (
      <div className="space-y-4">
        <div className="card p-6 text-sm">
          <div className="font-semibold text-red-700">{t("Could not load project", "Gagal memuat proyek")}</div>
          <div className="muted mt-1">{msg}</div>
          {httpStatus && (
            <div className="text-xs muted mt-2">{T("HTTP")}{" "}{httpStatus} {T("· GET /operation/projects/")}{id}{T("/full")}</div>
          )}
          <div className="text-xs muted mt-3">
            {t(
              "If you just upgraded, the api container may still be running the old code. Try a hard refresh, or restart the api container.",
              "Jika baru saja meng-upgrade, kontainer api mungkin masih menjalankan kode lama. Coba hard refresh, atau restart kontainer api.",
            )}
          </div>
        </div>
      </div>
    );
  }
  if (!data.data)     return <div className="muted text-sm">{t("Project not found.", "Proyek tidak ditemukan.")}</div>;

  const p   = data.data.project;
  const cu  = data.data.customer;
  const qt  = data.data.quotation;
  const cpo = data.data.customer_po;
  const salesPicId   = data.data.sales_pic_id;
  const salesPicName = data.data.sales_pic_name;
  const wos = data.data.work_orders ?? [];
  // Already filtered server-side by what this role may open, so an empty list
  // here is indistinguishable from "not yours" on purpose.
  const customerDrawings = data.data.drawings ?? [];
  const supplierDrawings = data.data.supplier_drawings ?? [];
  // Who may file which kind is the server's answer, echoed back on the project
  // payload — a second copy of the matrix in the client is how the two drift
  // apart. Sales file the customer drawing on their own jobs; never the supplier's.
  const mayUpload: Record<string, boolean> = data.data.may_upload_drawing ?? {};
  // Who may ASK to skip the drawing, which is wider than who may decide it.
  // The server holds the real rule both ways; this only decides whether the
  // row is worth rendering.
  const isDirector = role === "director";
  // Sales included: the rep is often first to know the customer is buying a
  // standard part with nothing to draw. The server limits them to their own
  // customers' jobs, as it does everything else on a project.
  const canAskSkipDrawing = ["purchasing", "director", "manager", "admin", "sales"].includes(role);
  // Same set the server allows to receive goods (_RECEIVING_ROLES).
  const canReceive = ["purchasing", "admin", "manager", "director"].includes(role);
  // Same set the server lets file and remove a work order (_WO_MUTATOR_ROLES).
  const canEditWo = ["purchasing", "admin", "director"].includes(role);
  // A drawing this role was served is a drawing it may open; the filtering
  // already happened upstream.
  const canViewDrawing = true;
  const dos = data.data.deliveries ?? [];
  const inv = data.data.invoices ?? [];
  // One invoice per project (plus one down payment) — see issue-invoice.
  const alreadyBilled = inv.some((iv: any) => iv.status !== "rejected"
    && (invType === "dp" ? iv.type === "dp" : ["final", "single"].includes(iv.type)));
  const prs = data.data.purchase_requests ?? [];
  const supplierPOs: any[] = data.data.supplier_pos ?? [];
  const priceReq = data.data.price_request ?? null;
  const logistics = data.data.logistics ?? null;

  const marginDelta = (p.margin_actual || 0) - (p.margin_estimate || 0);
  const stageIdx = PIPELINE_STAGES.indexOf(p.status);
  const shownStage = guideStage ?? p.status;
  // Where the goods come from — "stock", "mixed" or none. Not sent to sales.
  const stockSource: "stock" | "mixed" | null = p.stock_source ?? null;
  const fromStock = stockSource === "stock";
  const guide = (fromStock && STOCK_STAGE_GUIDE[shownStage]) || STAGE_GUIDE[shownStage];
  const jobStage = (s: string) => fromStock && STOCK_STAGE_LABEL[s]
    ? t(STOCK_STAGE_LABEL[s][0], STOCK_STAGE_LABEL[s][1]) : stageLabel(s);
  const nextStage = PIPELINE_STAGES[PIPELINE_STAGES.indexOf(shownStage) + 1] ?? null;

  // One card, rendered once per kind. The two lists are different documents
  // with different authors and readers (see the backend's _DRAWING_VIEW_ROLES);
  // what they share is the revision and sign-off machinery, which is why this
  // is a parameter rather than a second copy.
  const drawingsCard = (kind: "customer" | "supplier", rows: any[]) => (
        <div className="card overflow-hidden">
          <div className="px-5 py-3 border-b border-ink-100">
            <div className="font-semibold flex items-center gap-2">
              <Hammer size={15} className="text-brand-600" />
              {kind === "supplier"
                ? t("Supplier drawings", "Gambar supplier")
                : t("Customer drawings", "Gambar pelanggan")}
            </div>
            <div className="text-xs muted">{rows.length} {t("revision(s)", "revisi")}</div>
            <div className="text-[11px] text-ink-500 mt-1 max-w-2xl leading-relaxed">
              {kind === "supplier"
                ? t(
                  "What the vendor sent us to make the part from. Purchasing files it; the director signs it off. It is not shown to the customer — the customer's drawing is drawn up from this one.",
                  "Gambar yang dikirim vendor sebagai acuan pembuatan. Pembelian yang mengunggah; direktur menyetujui. Tidak ditunjukkan ke pelanggan — gambar pelanggan dibuat dari gambar ini.",
                )
                : t(
                  "What the customer approves. Sales or admin files it, the director signs it off, and that approval moves the project to \"drawing approved\" so logistics can begin.",
                  "Gambar yang disetujui pelanggan. Sales atau admin yang mengunggah, direktur menyetujui, dan persetujuan itu memindahkan proyek ke \"gambar disetujui\" sehingga logistik bisa dimulai.",
                )}
            </div>
          </div>

          {/* Not every job has a drawing. The customer card skips the whole
              drawing stage (both drawings); the supplier card can skip just
              the vendor's sheet, which nothing waits on. */}
          {kind === "customer" && <SkipDrawingRow
            project={p}
            canAsk={canAskSkipDrawing}
            isDirector={isDirector}
            hasApproved={customerDrawings.some((x: any) => x.status === "approved")}
            note={skipNote}
            dismissNote={() => setSkipNote(null)}
            onSkip={(reason) => skipDrawing.mutate(reason)}
            onUnskip={() => unskipDrawing.mutate()}
            onDecide={(reqId, approve, notes) => decideSkip.mutate({ reqId, approve, notes })}
            busy={skipDrawing.isPending || unskipDrawing.isPending || decideSkip.isPending}
          />}
          {kind === "supplier" && <SkipSupplierDrawingRow
            project={p}
            isDirector={isDirector}
            hasApproved={supplierDrawings.some((x: any) => x.status === "approved")}
            onSkip={(reason) => skipSupplierDrawing.mutate({ skip: true, reason })}
            onUnskip={() => skipSupplierDrawing.mutate({ skip: false })}
            busy={skipSupplierDrawing.isPending}
          />}

          {mayUpload[kind] && (
            <div className="px-5 py-3 border-b border-ink-100 bg-ink-50/40 flex flex-wrap items-end gap-3">
              <div className="flex-1 min-w-[180px]">
                <label className="block text-[11px] uppercase muted mb-1">
                  {drawingLinkMode
                    ? t("Link instead of a file", "Tautan sebagai ganti file")
                    : t("Drawing file", "File gambar")}
                </label>
                {drawingLinkMode ? (
                  // A vendor's sheet usually already lives in a Drive folder,
                  // and a link survives a rebuild where an upload does not.
                  <input className="input" value={drawingLink} autoFocus
                    onChange={(e) => setDrawingLink(e.target.value)}
                    placeholder="https://drive.google.com/…" />
                ) : (
                  <input type="file" key={drawingPick}
                    className="block w-full text-sm file:mr-3 file:rounded-lg file:border-0 file:bg-brand-600 file:px-3 file:py-1.5 file:text-white file:text-xs hover:file:bg-brand-700"
                    onChange={(e) => setDrawingFile(e.target.files?.[0] ?? null)} />
                )}
                <button type="button"
                  className="mt-1 text-[11px] text-brand-700 hover:underline inline-flex items-center gap-1"
                  onClick={() => {
                    setDrawingLinkMode((on) => !on);
                    setDrawingFile(null);
                    setDrawingLink("");
                  }}>
                  <Link2 size={11} />
                  {drawingLinkMode
                    ? t("Attach a file instead", "Unggah file saja")
                    : t("Paste a link instead", "Tempel tautan saja")}
                </button>
              </div>
              <div className="flex-1 min-w-[180px]">
                <label className="block text-[11px] uppercase muted mb-1">{t("Notes (optional)", "Catatan (opsional)")}</label>
                <input className="input" value={drawingNotes}
                  onChange={(e) => setDrawingNotes(e.target.value)} placeholder={kind === "supplier"
                    ? t("e.g. rev 2 from the vendor", "cth. revisi 2 dari vendor")
                    : t("e.g. redrawn from supplier rev 2", "cth. digambar ulang dari revisi 2 supplier")} />
              </div>
              <button className="btn-primary"
                disabled={(drawingLinkMode ? !drawingLink.trim() : !drawingFile)
                          || uploadDrawing.isPending}
                onClick={() => uploadDrawing.mutate(
                  {
                    file: drawingLinkMode ? undefined : (drawingFile ?? undefined),
                    linkUrl: drawingLinkMode ? drawingLink.trim() : undefined,
                    notes: drawingNotes, kind,
                  },
                  { onSuccess: () => {
                    setDrawingFile(null); setDrawingLink(""); setDrawingNotes("");
                    setDrawingPick((n) => n + 1);
                  } },
                )}>
                {uploadDrawing.isPending ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}
                {drawingLinkMode
                  ? t("Save link", "Simpan tautan")
                  : t("Upload drawing", "Unggah gambar")}
              </button>
            </div>
          )}

          {rows.length === 0 ? (
            <div className="p-8 text-center muted text-sm">
              {kind === "supplier"
                ? t("No supplier drawing yet.", "Belum ada gambar supplier.")
                : t("No customer drawing yet.", "Belum ada gambar pelanggan.")}
            </div>
          ) : (
            <table className="w-full text-sm">
              <thead className="bg-ink-50/60">
                <tr>
                  <th className="th">{t("Rev", "Rev")}</th>
                  <th className="th">{T("Status")}</th>
                  <th className="th">{t("Decision", "Keputusan")}</th>
                  <th className="th">{T("File")}</th>
                  <th className="th">{t("Notes", "Catatan")}</th>
                  {canApproveDrawing && <th className="th text-right">{t("Sign-off", "Persetujuan")}</th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((d: any) => (
                  <tr key={d.id} className="border-t border-ink-100">
                    <td className="td font-mono">v{d.revision}</td>
                    <td className="td">
                      <span className={clsx("chip capitalize",
                        d.status === "approved" ? "bg-emerald-50 text-emerald-700"
                        : d.status === "submitted" ? "bg-amber-50 text-amber-700"
                        : d.status === "revision_requested" ? "bg-red-50 text-red-700"
                        : "bg-ink-100 text-ink-700"
                      )}>
                        {sl(d.status, DRAWING_STATUS_LABEL_ID)}
                      </span>
                      {/* After a revision is requested, only the account that
                          uploaded the drawing can post a corrected file. */}
                      {d.status === "revision_requested"
                        && d.uploaded_by != null && d.uploaded_by === userId && (
                        <div className="mt-1.5 flex items-center gap-1.5">
                          <input type="file"
                            className="block text-[11px] file:mr-1.5 file:rounded file:border-0 file:bg-ink-100 file:px-1.5 file:py-0.5 file:text-[11px]"
                            onChange={(e) => setRevFiles((f) => ({ ...f, [d.id]: e.target.files?.[0] ?? null }))} />
                          <button className="btn-primary py-0.5 px-2 text-[11px] whitespace-nowrap"
                            disabled={!revFiles[d.id] || reuploadDrawing.isPending}
                            onClick={() => {
                              const f = revFiles[d.id];
                              if (f) reuploadDrawing.mutate(
                                { drawingId: d.id, file: f },
                                { onSuccess: () => setRevFiles((m) => ({ ...m, [d.id]: null })) },
                              );
                            }}>
                            {t("Re-upload", "Unggah ulang")}
                          </button>
                        </div>
                      )}
                    </td>
                    <td className="td muted">
                      {(d.decided_at || d.customer_decision_at) ? (
                        <span>
                          {new Date(d.decided_at ?? d.customer_decision_at).toLocaleDateString(locale())}
                          {d.decided_by_name && <span className="block text-[11px]">{t("by", "oleh")} {d.decided_by_name}</span>}
                        </span>
                      ) : "—"}
                    </td>
                    <td className="td">
                      {!d.file_url ? "—"
                        : !canViewDrawing ? (
                          <span className="muted text-xs">{t("internal only", "hanya internal")}</span>
                        ) : d.external_url ? (
                          // Filed as a link — there is nothing of ours to
                          // preview, so send them where the drawing lives.
                          <a href={d.external_url} target="_blank" rel="noreferrer"
                            className="text-brand-700 hover:underline inline-flex items-center gap-1">
                            <Link2 size={12} /> {t("Open link", "Buka tautan")}
                          </a>
                        ) : (
                          <button type="button"
                             onClick={() => openPreview(
                               d.attachment_id ?? d.file_url,
                               d.file_name ?? `${t("drawing", "gambar")} v${d.revision}`,
                               d.file_content_type,
                             )}
                             className="text-brand-700 hover:underline">{t("View", "Lihat")}</button>
                        )}
                    </td>
                    <td className="td muted">
                      <div className="flex items-center justify-between gap-2">
                        <span>{d.notes ?? "—"}</span>
                        {((d.uploaded_by != null && d.uploaded_by === userId) || canApproveDrawing) && (
                          <button className="btn-ghost p-1 text-red-600 shrink-0"
                            title={t("Delete this revision", "Hapus revisi ini")}
                            disabled={deleteDrawing.isPending}
                            onClick={() => {
                              if (window.confirm(tt(
                                `Delete revision v${d.revision}? This can't be undone.`,
                                `Hapus revisi v${d.revision}? Tindakan ini tidak bisa dibatalkan.`,
                              )))
                                deleteDrawing.mutate(d.id);
                            }}>
                            <Trash2 size={13} />
                          </button>
                        )}
                      </div>
                    </td>
                    {canApproveDrawing && (
                      <td className="td text-right">
                        {d.status === "approved" ? (
                          <span className="text-emerald-700 text-xs inline-flex items-center gap-1">
                            <CheckCircle size={13} /> {t("Approved", "Disetujui")}
                          </span>
                        ) : (
                          <div className="inline-flex gap-1.5">
                            <button className="btn-primary py-1 px-2 text-xs"
                              disabled={decideDrawing.isPending}
                              onClick={() => decideDrawing.mutate({ drawingId: d.id, decision: "approve" })}>
                              <CheckCircle size={13} /> {t("Approve", "Setujui")}
                            </button>
                            <button className="btn-ghost py-1 px-2 text-xs text-red-600"
                              disabled={decideDrawing.isPending}
                              onClick={() => {
                                const notes = window.prompt(tt("What needs revising? (optional)", "Apa yang perlu direvisi? (opsional)")) ?? undefined;
                                decideDrawing.mutate({ drawingId: d.id, decision: "request_revision", notes });
                              }}>
                              <XCircle size={13} /> {t("Revise", "Revisi")}
                            </button>
                          </div>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
  );

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="card p-5 lg:p-6">
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <div className="flex items-start gap-4">
            <div className="h-12 w-12 rounded-xl bg-gradient-to-br from-brand-500 to-brand-700 text-white grid place-items-center">
              <Briefcase size={20} />
            </div>
            <div>
              <div className="flex items-center gap-2 flex-wrap">
                <h1 className="text-2xl font-semibold tracking-tight font-mono">{p.code}</h1>
                <span className={clsx("chip capitalize",
                  STATUS_CHIP[p.status] ?? "bg-ink-100 text-ink-700")}>
                  {jobStage(p.status)}
                </span>
                {stockSource && (
                  <span className="chip bg-teal-100 text-teal-800 inline-flex items-center gap-1"
                    title={fromStock
                      ? t("Every line is held on our shelf — nothing to buy, ship in or receive.",
                          "Semua baris ditahan di gudang — tidak ada yang dibeli, dikirim masuk, atau diterima.")
                      : t("Some lines are held on our shelf, the rest is bought.",
                          "Sebagian baris ditahan di gudang, sisanya dibeli.")}>
                    <Boxes size={11} />
                    {fromStock ? t("From stock", "Dari stok") : t("Mixed", "Campuran")}
                  </span>
                )}
                {role === "director" && (
                  <button
                    type="button"
                    className="btn-ghost text-red-600 text-xs px-2 py-0.5"
                    title={t(
                      "Delete this project (director only). Soft-delete so history isn't orphaned; the linked customer PO gets unlinked.",
                      "Hapus proyek ini (hanya direktur). Soft-delete agar riwayat tidak yatim; PO pelanggan yang tertaut dilepas.",
                    )}
                    disabled={deleteProject.isPending}
                    onClick={() => {
                      if (window.confirm(tt(
                        `Delete ${p.code}? The project is soft-deleted and disappears from the Projects list. The linked customer PO is unlinked so it can be re-approved later. Purchase orders, drawings and invoices remain in the DB.`,
                        `Hapus ${p.code}? Proyek di-soft-delete dan hilang dari daftar Proyek. PO pelanggan yang tertaut dilepas agar bisa disetujui ulang nanti. Purchase order, gambar, dan faktur tetap ada di DB.`,
                      ))) {
                        deleteProject.mutate();
                      }
                    }}
                  >
                    <Trash2 size={12} /> {t("Delete project", "Hapus proyek")}
                  </button>
                )}
              </div>
              <div className="mt-1 flex items-center gap-3 text-sm flex-wrap">
                {cu && (
                  <Link to={`/customers/${cu.id}`}
                    className="inline-flex items-center gap-1.5 text-ink-600 hover:text-brand-700">
                    <Building2 size={13} /> {cu.company_name}
                  </Link>
                )}
                {qt && (
                  <Link to={`/quotations/${qt.id}`}
                    className="inline-flex items-center gap-1.5 text-ink-600 hover:text-brand-700">
                    <FileText size={13} /> {qt.number}
                  </Link>
                )}
                {cpo && (
                  <Link to={`/customer-pos/${cpo.id}`}
                    className="inline-flex items-center gap-1.5 text-ink-600 hover:text-brand-700"
                    title={t("Customer PO that spawned this project", "PO pelanggan asal proyek ini")}>
                    <FileText size={13} /> {T("PO")}{" "}{cpo.number}
                  </Link>
                )}
                {priceReq && (
                  ["sales", "purchasing", "manager", "director"].includes(role) ? (
                    <Link to={`/price-requests?open=${priceReq.id}`}
                      className="inline-flex items-center gap-1.5 text-ink-600 hover:text-brand-700"
                      title={t("The approved price request this project fulfils", "Permintaan harga yang dipenuhi proyek ini")}>
                      <Tag size={13} /> {T("PR")}{" "}{priceReq.number}
                    </Link>
                  ) : (
                    <span className="inline-flex items-center gap-1.5 text-ink-600">
                      <Tag size={13} /> {T("PR")}{" "}{priceReq.number}
                    </span>
                  )
                )}
                {/* The supplier POs serving the job, beside the customer's
                    documents — sent only to roles that may open them. */}
                {supplierPOs.filter((x: any) => !["cancelled", "rejected"].includes(x.status)).map((x: any) => (
                  <Link key={x.id} to={`/purchase-orders/${x.id}`}
                    className="inline-flex items-center gap-1.5 text-ink-600 hover:text-brand-700"
                    title={t("Supplier PO for this project", "PO supplier untuk proyek ini")}>
                    <Truck size={13} /> {t("Supplier PO", "PO supplier")}{" "}{x.number}
                  </Link>
                ))}
                {salesPicName && (
                  <span className="inline-flex items-center gap-1.5 text-ink-600">
                    <UserIcon size={13} /> <UserLink id={salesPicId} name={salesPicName} />
                  </span>
                )}
              </div>
            </div>
          </div>
        </div>

        {/* Stage pipeline — each chip opens that stage's "how to move on" guide */}
        <div className="mt-6 flex flex-wrap items-center gap-1.5">
          {PIPELINE_STAGES.map((s, i) => (
            <button key={s} type="button"
              onClick={() => setGuideStage(s === shownStage ? null : s)}
              title={t("What moves this stage forward?", "Apa yang memajukan tahap ini?")}
              className={clsx(
                "chip capitalize transition-shadow",
                i < stageIdx        ? "bg-emerald-100 text-emerald-700"
                : i === stageIdx    ? STATUS_CHIP[s] ?? "bg-ink-100 text-ink-700"
                                    : "bg-ink-100/60 text-ink-400",
                s === shownStage && "ring-2 ring-brand-300"
              )}
            >
              {i < stageIdx && <CheckCircle size={10} />}
              {jobStage(s)}
            </button>
          ))}
        </div>

        {/* How to move to the next stage */}
        {guide && (
          <div className="mt-3 card p-4 bg-brand-50/40 border-brand-200">
            <div className="flex items-start gap-2">
              <HelpCircle size={15} className="text-brand-700 mt-0.5 shrink-0" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5 text-sm font-semibold">
                  <span className="capitalize">{jobStage(shownStage)}</span>
                  <ArrowRight size={13} className="muted" />
                  <span className="capitalize">
                    {nextStage ? jobStage(nextStage) : t("done", "selesai")}
                  </span>
                  {shownStage !== p.status && (
                    <span className="chip bg-ink-100 text-ink-600">
                      {stageIdx > PIPELINE_STAGES.indexOf(shownStage)
                        ? t("already passed", "sudah dilewati")
                        : t("coming up", "berikutnya")}
                    </span>
                  )}
                </div>
                <p className="mt-1.5 text-sm">{t(guide.action[0], guide.action[1])}</p>
                <dl className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-2 text-xs">
                  <div className="flex gap-1.5">
                    <dt className="muted shrink-0">{t("Who", "Siapa")}:</dt>
                    <dd>{t(guide.who[0], guide.who[1])}</dd>
                  </div>
                  {/* "Where" points at a card on this page. The close-out
                      steps point at the Invoice and Delivery cards, which
                      purchasing no longer has — telling them to go to a card
                      that isn't there is worse than not telling them. The
                      step itself still reads, and "Who" already says whose
                      it is. */}
                  {(canSeeCustomerDocs
                    || !/deliver|invoice|faktur/i.test(guide.where[0])) && (
                    <div className="flex gap-1.5">
                      <dt className="muted shrink-0">{t("Where", "Di mana")}:</dt>
                      <dd>{t(guide.where[0], guide.where[1])}</dd>
                    </div>
                  )}
                </dl>
                {guide.needs && (
                  <p className="mt-2 text-xs text-amber-700 flex gap-1.5">
                    <ShieldCheck size={13} className="mt-px shrink-0" />
                    <span>
                      <b>{t("Required first", "Wajib lebih dulu")}:</b>{" "}
                      {t(guide.needs[0], guide.needs[1])}
                    </span>
                  </p>
                )}
                {guide.note && (
                  <p className="mt-1 text-xs muted">{t(guide.note[0], guide.note[1])}</p>
                )}
              </div>
              {shownStage !== p.status && (
                <button type="button" className="btn-ghost text-xs shrink-0"
                  onClick={() => setGuideStage(null)}>
                  {t("Current stage", "Tahap saat ini")}
                </button>
              )}
            </div>
          </div>
        )}

        <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mt-6 text-sm">
          <EditableTextField
            label={t("PO Number", "Nomor PO")}
            icon={<FileText size={13} />}
            value={p.po_number ?? ""}
            disabled={patchProject.isPending}
            placeholder="—"
            onCommit={(v) => {
              const next = v.trim();
              if (next !== (p.po_number ?? "")) {
                patchProject.mutate({ po_number: next || null });
              }
            }}
          />
          <EditableDateField
            label={t("PO Date", "Tanggal PO")}
            icon={<Calendar size={13} />}
            value={p.po_date ?? ""}
            disabled={patchProject.isPending}
            onChange={(v) => patchProject.mutate({ po_date: v || null })}
          />
          {/* Delivery dates are read-only for sales. They are promises about
              physical goods somebody else is moving — purchasing books the
              origin leg, admin the arrival legs, the director owns what the
              customer is told. A rep who could type here was really filing an
              approval request against a shipment they cannot see. */}
          <EditableDateField
            label={t("Target delivery", "Target pengiriman")}
            icon={<Truck size={13} />}
            value={p.target_delivery ?? ""}
            disabled={patchProject.isPending}
            readOnly={isSales}
            readOnlyHint={t("Set by the director", "Ditetapkan oleh direktur")}
            onChange={(v) => patchProject.mutate({ target_delivery: v || null })}
          />
          <EditableDateField
            label={t("Actual delivery", "Pengiriman aktual")}
            icon={<Truck size={13} />}
            value={p.actual_delivery ?? ""}
            disabled={patchProject.isPending}
            readOnly={isSales}
            readOnlyHint={t("Set when delivery is confirmed", "Diisi saat pengiriman dikonfirmasi")}
            onChange={(v) => patchProject.mutate({ actual_delivery: v || null })}
          />
        </div>

        {/* Delivery-date guide: what each date means and when to set it.
            Hidden from sales — it is a set of instructions for a field they
            do not fill in, and telling somebody to "click the date field
            above" when the field is read-only for them is just confusing. */}
        {isSales ? (
          <div className="mt-4 rounded-xl border border-ink-100 bg-ink-50/60 p-3 text-xs muted flex gap-2">
            <Truck size={13} className="mt-px shrink-0" />
            <span>
              {t("Delivery dates are set by the people moving the goods — purchasing for the origin leg, admin on arrival, the director for what the customer is promised. Ask them if a date needs to change.",
                 "Tanggal pengiriman diisi oleh pihak yang menangani barang — pembelian untuk tahap asal, admin saat kedatangan, direktur untuk yang dijanjikan ke pelanggan. Hubungi mereka jika tanggal perlu diubah.")}
            </span>
          </div>
        ) : (
        <div className="mt-4 rounded-xl border border-brand-100 bg-brand-50/40 p-4 text-sm">
          <div className="font-semibold text-ink-800 flex items-center gap-2">
            <Truck size={14} className="text-brand-600" /> {t("How to set the delivery dates", "Cara mengisi tanggal pengiriman")}
          </div>
          <div className="mt-2 grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-3 text-ink-700">
            <div>
              <div className="font-medium">{t("Target delivery", "Target pengiriman")}</div>
              <p className="text-xs text-ink-600 leading-relaxed mt-0.5">
                {t("The date you ", "Tanggal yang ")}
                <span className="font-medium">{t("promised the customer", "Anda janjikan ke pelanggan")}</span>
                {t(
                  ". Set it as soon as the PO is signed. Click the date field above and pick a date. Once set, leave it alone — change it only after a written customer reschedule.",
                  ". Isi segera setelah PO ditandatangani. Klik kolom tanggal di atas lalu pilih tanggal. Setelah diisi, biarkan — ubah hanya jika ada penjadwalan ulang tertulis dari pelanggan.",
                )}
              </p>
            </div>
            <div>
              <div className="font-medium">{t("Actual delivery", "Pengiriman aktual")}</div>
              <p className="text-xs text-ink-600 leading-relaxed mt-0.5">
                {t("The date the goods ", "Tanggal barang ")}
                <span className="font-medium">{t("actually arrived at the customer", "benar-benar tiba di pelanggan")}</span>
                {t(
                  ". Set it the day delivery is confirmed (proof of delivery, courier sign-off, or customer acknowledgement). The system uses the gap between Target and Actual to track on-time performance.",
                  ". Isi pada hari pengiriman dikonfirmasi (bukti pengiriman, tanda terima kurir, atau konfirmasi pelanggan). Sistem memakai selisih antara Target dan Aktual untuk memantau ketepatan waktu.",
                )}
              </p>
            </div>
          </div>
          <p className="text-[11px] text-ink-500 mt-3">
            {t(
              "For multi-leg shipments (origin → warehouse → customer), use the Shipping timeline editor below for each leg's ETA, and keep this Actual delivery as the final arrival at the customer.",
              "Untuk pengiriman multi-tahap (asal → gudang → pelanggan), gunakan editor linimasa pengiriman di bawah untuk ETA tiap tahap, dan isi Pengiriman aktual ini sebagai kedatangan akhir di pelanggan.",
            )}
          </p>
        </div>
        )}
      </div>

      {/* Profit / Margin — hidden from purchasing and sales */}
      {showMoney && canSeeOpsDetails && (
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <Stat label={t("PO value", "Nilai PO")}      value={idr(p.po_value)}              tone="brand"   />
          <Stat label={t("Margin (est)", "Margin (estimasi)")}  value={pct(p.margin_estimate)}       tone="amber"   />
          <Stat
            label={t("Margin (actual)", "Margin (aktual)")}
            value={pct(p.margin_actual)}
            tone={marginDelta < -0.05 ? "red"
                  : marginDelta < 0    ? "amber" : "emerald"}
          />
          <Stat
            label={t("Delta vs estimate", "Selisih vs estimasi")}
            value={`${marginDelta >= 0 ? "+" : ""}${(marginDelta * 100).toFixed(1)} pp`}
            tone={marginDelta < -0.05 ? "red" : marginDelta < 0 ? "amber" : "emerald"}
          />
        </div>
      )}

      {/* Shipping timeline — sales gets the read-only viewer so they can
          answer 'when's it arriving?' from the customer, but not the
          editor (dates flow from purchasing/ops). */}
      {/* Nothing ships in on a job from stock: no origin, no arrival at our
          warehouse. The target and actual delivery above stay. */}
      {!fromStock && <ShippingTimeline projectId={p.id} />}
      {canSeeOpsDetails && !fromStock && <ShippingTimelineEditor projectId={p.id} />}

      {/* One row per supplier order feeding this job — the answer to "when is
          it here" when three vendors are bringing three parts of it. */}
      {canSeeOpsDetails && <SupplierShipments projectId={p.id} />}

      {/* Price request (the approved order behind this project). The sales
          rep sees it too — they arrange the order with the director. */}
      {priceReq && (
        <div className="card overflow-hidden">
          <div className="px-5 py-3 border-b border-ink-100">
            <div className="font-semibold flex items-center gap-2">
              <FileText size={15} className="text-brand-600" /> {t("Order", "Pesanan")} — {priceReq.number}
            </div>
            <div className="text-xs muted">{t("The approved price request this project fulfils.", "Permintaan harga yang disetujui dan dipenuhi proyek ini.")}</div>
          </div>
          {/* The whole deal, not only request ↔ quotation: the customer's PO
              and the supplier side too, each with its fix. */}
          {canSeeOpsDetails && <div className="px-5 pt-3"><DealCheck where={{ project_id: p.id }} /></div>}
          <OrderLines projectId={p.id} items={priceReq.items ?? []} />
        </div>
      )}

      {/* Work orders — ops-internal, hidden from sales */}
      {canSeeOpsDetails && (
      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100 flex items-start justify-between gap-3 flex-wrap">
          <div className="min-w-0 flex-1">
            <div className="font-semibold flex items-center gap-2">
              <Wrench size={15} className="text-brand-600" /> {t("Work orders", "Work order")}
            </div>
            <div className="text-xs muted mt-0.5 max-w-xl leading-relaxed">
              {t(
                "A work order is a single internal step on this project — receiving, warehousing, QC, packaging, or delivery. Each one is a checkable card the shop floor ticks off. Add one per stage you need to track, then mark it complete as the work happens.",
                "Work order adalah satu langkah internal pada proyek ini — penerimaan, pergudangan, QC, pengemasan, atau pengiriman. Masing-masing berupa kartu yang dicentang tim lapangan. Tambahkan satu per tahap yang perlu dilacak, lalu tandai selesai saat pekerjaannya berjalan.",
              )}
            </div>
          </div>
          <div className="text-[10px] uppercase tracking-wider muted shrink-0">
            {wos.length} {t(wos.length === 1 ? "step" : "steps", "langkah")}
          </div>
        </div>
        {(() => {
          // Only stages the project has legitimately reached can be filed.
          // Mirrors the backend guard exactly so the UI never offers a stage
          // the server will 409 on.
          const curIdx = PIPELINE_STAGES.indexOf(p.status);
          // The delivery WO also waits for a delivery order that finance has
          // released — the server refuses it otherwise.
          const hasReleasedDo = dos.some((d: any) => !!d.approved_at);
          const stageReached = (s: string) =>
            curIdx >= PIPELINE_STAGES.indexOf(WO_STAGE_MIN_PROJECT_STATUS[s]);
          // One work order per stage — a stage already on the board is not
          // offered again (the server refuses it too).
          const takenStages = new Set(wos.map((w: any) => (w.stage || "").toLowerCase()));
          // Nothing is received on a job wholly from stock.
          const allowedStages = WO_STAGES.filter((s) =>
            stageReached(s) && !takenStages.has(s)
            && (s !== "delivery" || hasReleasedDo)
            && !(fromStock && s === "receiving"));
          const deliveryWaitsOnDo = stageReached("delivery") && !hasReleasedDo
            && !takenStages.has("delivery");
          const canFileAny = canManageWO && allowedStages.length > 0;
          // If the currently-selected stage isn't allowed anymore, snap
          // back to the first allowed one so the button submits a valid
          // value rather than a stale one.
          const effectiveStage = allowedStages.includes(newWoStage)
            ? newWoStage
            : (allowedStages[0] ?? newWoStage);
          // The auto-filled code follows the stage actually offered, not a
          // stage that has snapped away (receiving taken, or a job from stock).
          const shownWoCode = newWoCode === defaultWoCode && effectiveStage !== newWoStage && projectCode
            ? `WO-${projectCode}-${WO_STAGE_SUFFIX[effectiveStage] ?? effectiveStage.toUpperCase()}`
            : newWoCode;
          const blockedReason = !canManageWO
            ? t(
                "Only purchasing, admin or director can file work orders.",
                "Hanya pembelian, admin, atau direktur yang dapat membuat work order.",
              )
            : allowedStages.length === 0 && stageReached("receiving")
              ? (deliveryWaitsOnDo ? null : t(
                  "Every stage this project has reached already has its work order — each stage has one.",
                  "Setiap tahap yang sudah dicapai proyek ini sudah punya work order — satu work order per tahap.",
                ))
            : allowedStages.length === 0
              ? t(
                  `The project is still at '${p.status.replace(/_/g, " ")}'. Work orders will unlock once it reaches production — advance the earlier stages (purchasing → drawing → drawing_approved → production) first.`,
                  `Proyek masih di tahap '${STATUS_LABEL_ID[p.status] ?? p.status.replace(/_/g, " ")}'. Work order terbuka setelah proyek mencapai produksi — selesaikan dulu tahap sebelumnya (pembelian → gambar → gambar disetujui → produksi).`,
                )
              : null;
          return (
            <div className="p-3 space-y-2 border-b border-ink-100 bg-ink-50/40">
              {blockedReason && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                  {blockedReason}
                </div>
              )}
              {canManageWO && deliveryWaitsOnDo && (
                <div className="rounded-lg border border-ink-200 bg-white px-3 py-2 text-xs text-ink-700">
                  {dos.length
                    ? t("The delivery work order unlocks once finance releases the delivery order.",
                        "Work order pengiriman terbuka setelah keuangan menyetujui surat jalan.")
                    : t("The delivery work order comes after the delivery order — raise one on this project, and it unlocks once finance releases it.",
                        "Work order pengiriman dibuat setelah surat jalan — buat surat jalan pada proyek ini, lalu terbuka setelah keuangan menyetujuinya.")}
                </div>
              )}
              <div className={clsx(
                "flex flex-wrap items-end gap-2",
                !canFileAny && "opacity-60 pointer-events-none",
              )}>
                <div className="flex-1 min-w-[180px]">
                  <span className="block text-[10px] uppercase text-ink-500 mb-0.5">{t("Code *", "Kode *")}</span>
                  <input className="input" value={shownWoCode}
                    disabled={!canFileAny}
                    onChange={(e) => setNewWoCode(e.target.value)}
                    placeholder={t("e.g. WO-PRJ-2026-0042-02", "cth. WO-PRJ-2026-0042-02")} />
                </div>
                <div>
                  <span className="block text-[10px] uppercase text-ink-500 mb-0.5">{t("Stage", "Tahap")}</span>
                  <select
                    className="input"
                    value={effectiveStage}
                    disabled={!canFileAny}
                    onChange={(e) => setNewWoStage(e.target.value)}
                  >
                    {allowedStages.length === 0
                      ? <option value="">{t("— locked —", "— terkunci —")}</option>
                      : allowedStages.map((s) => <option key={s} value={s}>{t(s, WO_STAGE_LABEL_ID[s] ?? s)}</option>)}
                  </select>
                </div>
                <button className="btn-primary"
                  disabled={addWO.isPending || !canFileAny}
                  onClick={() => {
                    if (!shownWoCode.trim()) {
                      setFlashErr(tt(
                        "Work-order code is required (the default is auto-generated from project + stage).",
                        "Kode work order wajib diisi (default dibuat otomatis dari proyek + tahap).",
                      ));
                      return;
                    }
                    setFlashErr(null);
                    if (newWoStage !== effectiveStage) setNewWoStage(effectiveStage);
                    addWO.mutate({ stage: effectiveStage, code: shownWoCode });
                  }}>
                  {addWO.isPending ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}
                  {t("Add work order", "Tambah work order")}
                </button>
              </div>
            </div>
          );
        })()}
        {flashErr && (
          <div className="mx-3 mb-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            {flashErr}
          </div>
        )}
        {wos.length === 0 ? (
          <div className="p-8 text-center muted text-sm">{t("No work orders yet.", "Belum ada work order.")}</div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-ink-50/60">
              <tr>
                <th className="th">{t("Code", "Kode")}</th>
                <th className="th">{t("Stage", "Tahap")}</th>
                <th className="th">{t("Started", "Mulai")}</th>
                <th className="th">{t("Completed", "Selesai")}</th>
                <th className="th text-right">{t("Actions", "Aksi")}</th>
              </tr>
            </thead>
            <tbody>
              {wos.map((w: any) => (
                <Fragment key={w.id}>
                <tr className="border-t border-ink-100">
                  <td className="td font-mono text-xs">{w.code}</td>
                  <td className="td">
                    <span className="chip bg-ink-100 text-ink-700 capitalize">{t(w.stage, WO_STAGE_LABEL_ID[w.stage] ?? w.stage)}</span>
                  </td>
                  <td className="td muted">{w.started_at ? new Date(w.started_at).toLocaleDateString(locale()) : "—"}</td>
                  <td className="td muted">
                    {w.completed_at
                      ? <span className="text-emerald-700">{new Date(w.completed_at).toLocaleDateString(locale())}</span>
                      : "—"}
                  </td>
                  <td className="td text-right whitespace-nowrap">
                    {/* The receiving work order is where somebody stands with
                        the delivery note in hand, so it is where the counting
                        belongs — and the stock correction with it. */}
                    {w.stage === "warehousing" && canReceive && w.code?.endsWith("-PICK") && (
                      <button className="btn-ghost"
                        onClick={() => setReceivingWo(receivingWo === w.id ? null : w.id)}>
                        <Boxes size={13} />{" "}
                        {receivingWo === w.id
                          ? t("Hide pick list", "Sembunyikan daftar ambil")
                          : t("Pick list", "Daftar ambil")}
                      </button>
                    )}
                    {w.stage === "receiving" && canReceive && (
                      <button className="btn-ghost"
                        onClick={() => setReceivingWo(receivingWo === w.id ? null : w.id)}>
                        <PackageCheck size={13} />{" "}
                        {receivingWo === w.id
                          ? t("Hide goods received", "Sembunyikan barang diterima")
                          : t("Goods received", "Barang diterima")}
                      </button>
                    )}
                    {!w.completed_at && (
                      isAdmin ? (
                        <button className="btn-ghost text-emerald-700"
                          onClick={() => completeWO.mutate(w.id)}>
                          <CheckCircle size={13} /> {t("Complete", "Selesaikan")}
                        </button>
                      ) : (
                        <span className="muted text-xs" title={t("Only admin or director can confirm a work order", "Hanya admin atau direktur yang dapat mengonfirmasi work order")}>
                          {t("admin/director only", "hanya admin/direktur")}
                        </span>
                      )
                    )}
                    {canEditWo && (!w.completed_at || role === "director") && (
                      <button
                        className="btn-ghost text-red-700"
                        title={t("Remove a work order added by mistake",
                                 "Hapus work order yang salah dibuat")}
                        onClick={() => {
                          if (!confirm(tt(
                            `Remove ${w.code}? The project stays at its current stage and any goods already received stay received — this only takes the card off the board.`,
                            `Hapus ${w.code}? Tahap proyek tidak berubah dan barang yang sudah diterima tetap tercatat — ini hanya menghapus kartunya dari papan.`,
                          ))) return;
                          deleteWO.mutate(w.id);
                        }}
                      >
                        <Trash2 size={13} /> {t("Remove", "Hapus")}
                      </button>
                    )}
                  </td>
                </tr>
                {w.stage === "receiving" && canReceive && receivingWo === w.id && (
                  <tr className="border-t border-ink-100">
                    <td className="td bg-ink-50/40 p-0" colSpan={5}>
                      <ReceivingPanel projectId={id!} onDone={refresh} />
                    </td>
                  </tr>
                )}
                {w.stage === "warehousing" && canReceive && receivingWo === w.id && (
                  <tr className="border-t border-ink-100">
                    <td className="td bg-ink-50/40 p-0" colSpan={5}>
                      <PickPanel projectId={id!} onDone={refresh} />
                    </td>
                  </tr>
                )}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
      </div>
      )}

      {/* Drawings — visible to sales too: they're often the ones holding the
          customer's drawing and need to file it. Sales gets upload + the
          revision list of the customer drawing only; approve/reject stays
          with director/manager/admin (canApproveDrawing). All other ops cards
          remain hidden from sales via canSeeOpsDetails. */}
      {/* Two piles, not one. Each renders only if this role may see that
          kind — the server already filtered the lists, so an empty array here
          means either "none yet" or "not yours", and the card only shows when
          the role has a reason to look. */}
      {(customerDrawings.length > 0 || mayUpload.customer)
        && drawingsCard("customer", customerDrawings)}
      {(supplierDrawings.length > 0 || (mayUpload.supplier && !fromStock))
        && drawingsCard("supplier", supplierDrawings)}

      {/* Logistics & import documents — only meaningful once the drawing
          has been approved. Hidden before that so the project page stays
          focused on what's actually happening at the current stage.
          Also hidden from sales — this is purchasing's card, which
          finance reads. */}
      {/* A job wholly from stock: no supplier documents — a date and
          "Pick from stock", which opens the pick list. */}
      {canSeeOpsDetails && logistics?.from_stock
        && PIPELINE_STAGES.indexOf(p.status) >= PIPELINE_STAGES.indexOf("drawing_approved") && (
        <ReadyFromStock projectId={p.id} logistics={logistics} canAct={canLogistics}
          onSetDate={(d) => setLogistics.mutate({ est_delivery_date: d })}
          onPick={() => confirmDelivery.mutate()} busy={confirmDelivery.isPending} />
      )}
      {/* A mixed job: the stock part can be picked, checked and sent ahead
          of the goods still coming from a supplier. */}
      {canSeeOpsDetails && stockSource === "mixed" && !p.qc_passed_at
        && PIPELINE_STAGES.indexOf(p.status) >= PIPELINE_STAGES.indexOf("drawing_approved") && (
        <StockPartCard project={p} hasPickList={wos.some((w: any) => w.stage === "warehousing")}
          canPick={canLogistics} canQc={isOps} onDone={refresh} onErr={onErr} />
      )}
      {canSeeOpsDetails && logistics && !logistics.from_stock && PIPELINE_STAGES.indexOf(p.status) >= PIPELINE_STAGES.indexOf("drawing_approved") && (
        <div className="card overflow-hidden">
          <div className="px-5 py-3 border-b border-ink-100 flex items-center justify-between gap-3 flex-wrap">
            <div>
              <div className="font-semibold flex items-center gap-2">
                <Truck size={15} className="text-brand-600" /> {t("Logistics & import documents", "Logistik & dokumen impor")}
              </div>
              <div className="text-xs muted">
                {t(
                  "Set after the drawing is approved. Documents are due two weeks before delivery.",
                  "Diisi setelah gambar disetujui. Dokumen jatuh tempo dua minggu sebelum pengiriman.",
                )}
              </div>
            </div>
            {logistics.docs_due && (
              <span className="chip bg-red-50 text-red-700">{t("Documents due", "Dokumen jatuh tempo")}</span>
            )}
          </div>
          <div className="p-5 space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <div className="text-[11px] uppercase tracking-wider muted mb-1">{t("Delivery mode", "Mode pengiriman")}</div>
                {logistics.per_supplier ? (
                  <div className="text-sm">
                    {t("Set per supplier, below", "Diatur per supplier, di bawah")}
                  </div>
                ) : canLogistics ? (
                  <select className="input" value={logistics.delivery_mode}
                    onChange={(e) => setLogistics.mutate({ delivery_mode: e.target.value })}>
                    <option value="local">{t("Local", "Lokal")}</option>
                    <option value="direct_import">{t("Direct import", "Impor langsung")}</option>
                    <option value="agent">{t("Via agent", "Lewat agen")}</option>
                  </select>
                ) : <div className="capitalize">{sl(logistics.delivery_mode, DELIVERY_MODE_LABEL_ID)}</div>}
              </div>
              <div>
                <div className="text-[11px] uppercase tracking-wider muted mb-1">{t("Estimated delivery", "Estimasi pengiriman")}</div>
                {canLogistics ? (
                  <input type="date" className="input"
                    defaultValue={logistics.est_delivery_date ?? ""}
                    onChange={(e) => e.target.value && setLogistics.mutate({ est_delivery_date: e.target.value })} />
                ) : <div>{logistics.est_delivery_date ?? "—"}</div>}
                {logistics.days_to_delivery != null && (
                  <div className="text-[11px] muted mt-0.5">{logistics.days_to_delivery} {t("day(s) to go", "hari lagi")}</div>
                )}
              </div>
              <div>
                <div className="text-[11px] uppercase tracking-wider muted mb-1">{t("Delivery date", "Tanggal pengiriman")}</div>
                {logistics.delivery_confirmed_at ? (
                  <div className="text-emerald-700 text-sm">
                    {t("Confirmed", "Dikonfirmasi")} {new Date(logistics.delivery_confirmed_at).toLocaleDateString(locale())}
                  </div>
                ) : canLogistics ? (
                  <>
                    <button className="btn-primary"
                      disabled={!logistics.est_delivery_date || !logistics.docs_approved || confirmDelivery.isPending}
                      onClick={() => confirmDelivery.mutate()}>
                      <CheckCircle size={14} /> {t("Confirm → receiving WO", "Konfirmasi → WO penerimaan")}
                    </button>
                    {!logistics.docs_approved && (
                      <div className="text-[11px] text-amber-700 mt-1">
                        {t("All documents must be director-approved first.", "Semua dokumen harus disetujui direktur dahulu.")}
                      </div>
                    )}
                  </>
                ) : <div className="muted">{t("Not confirmed", "Belum dikonfirmasi")}</div>}
              </div>
            </div>

            {/* One document set per supplier: each vendor sends its own
                invoice and packing list, and an imported shipment its own
                customs papers. A single-vendor job shows one set, as before. */}
            {((logistics.suppliers?.length ? logistics.suppliers : [{
              supplier_id: null, supplier_name: null, po_numbers: [],
              delivery_mode: logistics.delivery_mode,
              required_docs: logistics.required_docs ?? [],
              docs_approved: logistics.docs_approved,
            }]) as any[]).map((g: any) => (
            <div key={g.supplier_id ?? "project"}
              className={clsx(logistics.per_supplier && "rounded-lg border border-ink-100 p-3")}>
              <div className="flex items-center gap-2 flex-wrap mb-2">
                <div className="text-[11px] uppercase tracking-wider muted">
                  {t("Required documents", "Dokumen wajib")} ({sl(g.delivery_mode, DELIVERY_MODE_LABEL_ID)})
                </div>
                {g.supplier_name && (
                  <div className="text-sm font-medium">
                    {logistics.per_supplier ? "" : t("from ", "dari ")}{g.supplier_name}
                    {g.po_numbers?.length > 0 && (
                      <span className="ml-1.5 font-mono text-[11px] muted">{g.po_numbers.join(", ")}</span>
                    )}
                  </div>
                )}
                {logistics.per_supplier && (
                  <span className={clsx("chip text-[11px]", g.docs_approved
                    ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700")}>
                    {g.docs_approved
                      ? t("all approved", "semua disetujui")
                      : `${g.required_docs.filter((d: any) => d.status !== "approved").length} ${t("open", "belum")}`}
                  </span>
                )}
                {logistics.per_supplier && (canLogistics ? (
                  <select className="input py-1 text-xs w-auto ml-auto"
                    aria-label={tt("Delivery mode for this supplier", "Mode pengiriman supplier ini")}
                    value={g.delivery_mode}
                    onChange={(e) => setLogistics.mutate({
                      delivery_mode: e.target.value, supplier_id: g.supplier_id })}>
                    <option value="local">{t("Local", "Lokal")}</option>
                    <option value="direct_import">{t("Direct import", "Impor langsung")}</option>
                    <option value="agent">{t("Via agent", "Lewat agen")}</option>
                  </select>
                ) : null)}
              </div>
              <div className="space-y-2">
                {(g.required_docs ?? []).map((d: any) => (
                  <div key={d.key} className="flex items-center gap-3 flex-wrap text-sm border-b border-ink-50 pb-2">
                    <span className="w-32 shrink-0 font-medium">{T(d.label)}</span>

                    {/* Status chip */}
                    <span className={clsx("chip text-xs",
                      d.status === "approved" ? "bg-emerald-50 text-emerald-700"
                      : d.status === "rejected" ? "bg-red-50 text-red-700"
                      : d.status === "pending" ? "bg-amber-50 text-amber-700"
                      : "bg-ink-100 text-ink-500")}>
                      {d.status ? sl(d.status, DOC_STATUS_LABEL_ID) : t("missing", "belum ada")}
                    </span>

                    {/* The document itself. A linked one opens where it
                        lives; an uploaded one previews in the page. */}
                    {d.attachment_id && (d.external_url ? (
                      <a href={d.external_url} target="_blank" rel="noreferrer"
                        className="text-brand-700 hover:underline text-xs inline-flex items-center gap-1">
                        <Link2 size={11} /> {d.filename || t("Open link", "Buka tautan")}
                      </a>
                    ) : (
                      <button type="button"
                        className="text-brand-700 hover:underline text-xs"
                        onClick={() => openPreview(d.attachment_id, d.filename)}>
                        {d.filename ? `${t("View", "Lihat")} (${d.filename})` : t("View", "Lihat")}
                      </button>
                    ))}

                    {/* File it, or point at where it already lives — the
                        freight agent normally mails a Drive folder. */}
                    {canLogistics && (
                      <>
                        <label className="text-xs text-brand-700 hover:underline cursor-pointer">
                          {d.attachment_id ? t("Replace file", "Ganti file") : t("Upload file", "Unggah file")}
                          <input type="file" className="hidden"
                            onChange={(e) => {
                              const f = e.target.files?.[0];
                              if (f) uploadDoc.mutate({ key: d.key, file: f, supplierId: g.supplier_id });
                              e.target.value = "";
                            }} />
                        </label>
                        <button type="button"
                          className="text-xs text-brand-700 hover:underline inline-flex items-center gap-1"
                          disabled={uploadDoc.isPending}
                          onClick={() => {
                            const whose = g.supplier_name ? ` (${g.supplier_name})` : "";
                            const u = window.prompt(tt(
                              `Paste the link for ${d.label}${whose}`,
                              `Tempel tautan untuk ${d.label}${whose}`,
                            ));
                            if (u && u.trim()) uploadDoc.mutate({
                              key: d.key, linkUrl: u.trim(), supplierId: g.supplier_id });
                          }}>
                          <Link2 size={11} /> {t("Use a link", "Pakai tautan")}
                        </button>
                      </>
                    )}

                    {/* Director approve / reject — the director's alone;
                        finance reads this card but signs nothing on it. */}
                    {role === "director" && d.status === "pending" && (
                      <span className="inline-flex gap-1.5 ml-auto">
                        <button className="btn-primary py-0.5 px-2 text-xs"
                          disabled={decideDoc.isPending}
                          onClick={() => decideDoc.mutate({
                            key: d.key, decision: "approve", supplierId: g.supplier_id })}>
                          <CheckCircle size={12} /> {t("Approve", "Setujui")}
                        </button>
                        <button className="btn-ghost py-0.5 px-2 text-xs text-red-600"
                          disabled={decideDoc.isPending}
                          onClick={() => decideDoc.mutate({
                            key: d.key, decision: "reject", supplierId: g.supplier_id })}>
                          <XCircle size={12} /> {t("Reject", "Tolak")}
                        </button>
                      </span>
                    )}
                  </div>
                ))}

                {/* Others — anything else that came with the shipment, in
                    every delivery mode. As many files as needed, no sign-off,
                    and never what holds a delivery up. */}
                <div className="flex items-start gap-3 flex-wrap text-sm pb-2">
                  <span className="w-32 shrink-0 font-medium">
                    {t("Others", "Lainnya")}
                    <span className="block text-[10px] font-normal muted">{t("optional", "opsional")}</span>
                  </span>
                  <div className="flex-1 min-w-0 flex flex-col gap-1">
                    {(g.other_docs ?? []).length === 0 && (
                      <span className="text-xs muted">{t("Nothing else filed.", "Belum ada file lain.")}</span>
                    )}
                    {(g.other_docs ?? []).map((f: any) => (
                      <span key={f.attachment_id} className="inline-flex items-center gap-2 text-xs">
                        {f.external_url ? (
                          <a href={f.external_url} target="_blank" rel="noreferrer"
                            className="text-brand-700 hover:underline inline-flex items-center gap-1">
                            <Link2 size={11} /> {f.filename || t("Open link", "Buka tautan")}
                          </a>
                        ) : (
                          <button type="button" className="text-brand-700 hover:underline"
                            onClick={() => openPreview(f.attachment_id, f.filename)}>
                            {f.filename || t("View", "Lihat")}
                          </button>
                        )}
                        {canOthers && (
                          <button type="button" className="text-red-600 hover:underline"
                            disabled={removeOther.isPending}
                            title={t("Remove this file", "Hapus file ini")}
                            onClick={() => {
                              if (window.confirm(tt(`Remove ${f.filename || "this file"} from Others?`,
                                                    `Hapus ${f.filename || "file ini"} dari Lainnya?`)))
                                removeOther.mutate({ attachmentId: f.attachment_id, supplierId: g.supplier_id });
                            }}>
                            <XCircle size={12} />
                          </button>
                        )}
                      </span>
                    ))}
                  </div>
                  {canOthers && (
                    <span className="inline-flex items-center gap-3">
                      <label className="text-xs text-brand-700 hover:underline cursor-pointer">
                        {t("Add file", "Tambah file")}
                        <input type="file" className="hidden"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            if (f) uploadDoc.mutate({ key: "other", file: f, supplierId: g.supplier_id });
                            e.target.value = "";
                          }} />
                      </label>
                      <button type="button"
                        className="text-xs text-brand-700 hover:underline inline-flex items-center gap-1"
                        disabled={uploadDoc.isPending}
                        onClick={() => {
                          const u = window.prompt(tt("Paste the link", "Tempel tautannya"));
                          if (u && u.trim()) uploadDoc.mutate({
                            key: "other", linkUrl: u.trim(), supplierId: g.supplier_id });
                        }}>
                        <Link2 size={11} /> {t("Use a link", "Pakai tautan")}
                      </button>
                    </span>
                  )}
                </div>
              </div>
            </div>
            ))}
            {!logistics.docs_approved && (
              <div className="text-[11px] text-amber-700">
                {logistics.required_docs.filter((d: any) => d.status !== "approved").length} {t("document(s) not yet approved.", "dokumen belum disetujui.")}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Operations QC — only shown once the project has reached the QC
          stage (i.e. production is done and it's time to inspect). Kept
          visible afterwards so historical qc_decision/qc_passed_at stays
          on the page. Also hidden from sales (internal ops signal). */}
      {canSeeOpsDetails && (PIPELINE_STAGES.indexOf(p.status) >= PIPELINE_STAGES.indexOf("qc") || p.qc_decision || p.qc_passed_at) && (
      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100 flex items-center justify-between gap-3 flex-wrap">
          <div className="font-semibold flex items-center gap-2">
            <ShieldCheck size={15} className="text-brand-600" /> {t("Quality control", "Kontrol kualitas")}
          </div>
          {p.qc_decision && (
            <span className={clsx("chip", p.qc_decision === "pass"
              ? "bg-emerald-50 text-emerald-700" : "bg-red-50 text-red-700")}>
              {p.qc_decision === "pass" ? t("QC passed", "QC lulus") : t("QC failed", "QC gagal")}
            </span>
          )}
        </div>
        <div className="p-5 space-y-3">
          {p.qc_passed_at ? (
            <div className="text-sm text-emerald-700">
              {t("Passed", "Lulus")} {new Date(p.qc_passed_at).toLocaleString(locale())}{t(
                " — finance can now issue the final invoice + delivery order.",
                " — keuangan kini dapat menerbitkan faktur final + surat jalan.",
              )}
            </div>
          ) : (
            <div className="text-sm muted">
              {t(
                "Operations checks the goods. Passing QC unlocks the final invoice + delivery order (issued by finance).",
                "Operasional memeriksa barang. Lulus QC membuka faktur final + surat jalan (diterbitkan keuangan).",
              )}
            </div>
          )}
          {p.qc_findings && (
            <div className="text-xs text-amber-700">{t("Findings:", "Temuan:")} {p.qc_findings}</div>
          )}
          {isOps && !p.qc_passed_at && (
            <div className="space-y-2">
              <textarea className="input" rows={2} placeholder={t("Findings (optional)", "Temuan (opsional)")}
                value={qcFindings} onChange={(e) => setQcFindings(e.target.value)} />
              <div className="flex gap-2">
                <button className="btn-primary" disabled={recordQC.isPending}
                  onClick={() => recordQC.mutate({ decision: "pass", findings: qcFindings || undefined })}>
                  <CheckCircle size={14} /> {t("Pass QC", "Luluskan QC")}
                </button>
                <button className="btn-ghost text-red-600" disabled={recordQC.isPending}
                  onClick={() => recordQC.mutate({ decision: "fail", findings: qcFindings || undefined })}>
                  <XCircle size={14} /> {t("Fail", "Gagalkan")}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
      )}

      {/* Finance close-out: invoice + faktur pajak. Sales doesn't see
          money detail so this whole card is hidden from them. */}
      {canSeeCustomerDocs && (
      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100 flex items-center justify-between gap-3 flex-wrap">
          <div className="font-semibold flex items-center gap-2">
            <Receipt size={15} className="text-brand-600" /> {t("Invoice & faktur pajak", "Faktur & faktur pajak")}
          </div>
          {p.customer_received_at && (
            <span className="chip bg-emerald-50 text-emerald-700">
              {t("Customer received", "Diterima pelanggan")} {new Date(p.customer_received_at).toLocaleDateString(locale())}
            </span>
          )}
        </div>
        <div className="p-5 space-y-4">
          {inv.length === 0 && <div className="text-sm muted">{t("No invoice issued yet.", "Belum ada faktur diterbitkan.")}</div>}
          {inv.map((iv: any) => {
            const fp = fpForm[iv.id] ?? { no: "", file: null };
            return (
              <div key={iv.id} className="border-b border-ink-50 pb-3 space-y-2">
                <div className="flex items-center justify-between gap-3 flex-wrap">
                  <div className="text-sm">
                    <span className="font-medium">{iv.number}</span>
                    {showMoney && iv.total != null && (
                      <span className="muted"> · {iv.total.toLocaleString(locale())}</span>
                    )}
                    <div className="text-[11px] muted">
                      {T("FP:")}{" "}{iv.faktur_pajak_no || "—"} ({iv.faktur_pajak_status})
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className={clsx("chip text-[11px]",
                      iv.status === "approved" ? "bg-emerald-50 text-emerald-700"
                      : iv.status === "pending_finance" ? "bg-amber-50 text-amber-700"
                      : iv.status === "rejected" ? "bg-red-50 text-red-700"
                      : "bg-ink-50 text-ink-600")}>{sl(iv.status, INVOICE_STATUS_LABEL_ID)}</span>
                  </div>
                </div>
                {iv.status === "rejected" && iv.notes && (
                  <div className="rounded-lg border border-red-200 bg-red-50/70 px-3 py-2 text-[11px] text-red-800 whitespace-pre-wrap">
                    {iv.notes}
                  </div>
                )}
                {(iv.files ?? []).length > 0 && (
                  <div className="flex flex-wrap gap-2 text-xs">
                    {iv.files.map((f: any) => (
                      <button key={f.id} type="button"
                        className="text-brand-700 hover:underline inline-flex items-center gap-1"
                        onClick={() => openPreview(f.download_url, f.filename, f.content_type)}>
                        <FileText size={11} />
                        {f.kind ? `${f.kind}: ` : ""}{f.filename}
                      </button>
                    ))}
                  </div>
                )}
                {canInvoiceDesk && iv.status === "pending_finance" && (
                  <div className="rounded-lg bg-ink-50/60 p-3 space-y-2">
                    <div className="text-[11px] uppercase tracking-wider muted">
                      {t("Sign off", "Sahkan")}
                    </div>
                    <p className="text-[11px] muted">
                      {t("The faktur pajak number is optional here — it comes out of e-Faktur on its own schedule. Approve now and finance types it in below when they have it.",
                         "Nomor faktur pajak opsional di sini — nomornya keluar dari e-Faktur sesuai jadwalnya sendiri. Sahkan sekarang, keuangan mengisinya di bawah setelah ada.")}
                    </p>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input className="input"
                        placeholder={t("Faktur pajak no. (optional)", "No. faktur pajak (opsional)")}
                        aria-label={t("Faktur pajak number", "Nomor faktur pajak")}
                        value={fp.no}
                        onChange={(e) => setFpForm((m) => ({
                          ...m, [iv.id]: { ...fp, no: e.target.value },
                        }))} />
                      <input type="file"
                        className="block w-full text-sm file:mr-3 file:rounded-lg file:border-0 file:bg-brand-600 file:px-3 file:py-1.5 file:text-white file:text-xs hover:file:bg-brand-700"
                        onChange={(e) => setFpForm((m) => ({
                          ...m, [iv.id]: { ...fp, file: e.target.files?.[0] ?? null },
                        }))} />
                    </div>
                    <button className="btn-primary"
                      disabled={approveInvoice.isPending}
                      onClick={() => approveInvoice.mutate({
                        invoiceId: iv.id, fpNo: fp.no.trim(), fpFile: fp.file,
                      })}>
                      <CheckCircle size={14} /> {t("Approve (finance)", "Setujui (keuangan)")}
                    </button>
                  </div>
                )}

                {/* The number afterwards. Finance's alone: admin issue the
                    invoice and may approve it, but the tax record is not
                    theirs to write. */}
                {canFinanceApprove && iv.status === "approved" && (
                  <div className="rounded-lg border border-ink-200 p-3 space-y-2">
                    <div className="text-[11px] uppercase tracking-wider muted">
                      {iv.faktur_pajak_no
                        ? t("Faktur pajak", "Faktur pajak")
                        : t("Faktur pajak — waiting for a number",
                            "Faktur pajak — menunggu nomor")}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <input className="input max-w-xs"
                        aria-label={`${t("Faktur pajak number for", "Nomor faktur pajak untuk")} ${iv.number}`}
                        placeholder={t("e.g. 010.000-26.00000123", "cth. 010.000-26.00000123")}
                        value={fpLate[iv.id] ?? iv.faktur_pajak_no ?? ""}
                        onChange={(e) => setFpLate((m) => ({ ...m, [iv.id]: e.target.value }))} />
                      <button className="btn-ghost"
                        disabled={setFakturPajak.isPending}
                        onClick={() => setFakturPajak.mutate({
                          invoiceId: iv.id,
                          fpNo: (fpLate[iv.id] ?? iv.faktur_pajak_no ?? "").trim(),
                        })}>
                        <Save size={14} /> {t("Save number", "Simpan nomor")}
                      </button>
                    </div>
                  </div>
                )}

                {/* Payments — record what the customer paid and see how much
                    is left. When cumulative verified ≥ invoice total, finance
                    verify auto-advances the project delivered → paid → closed.
                    Stays visible on 'partial'/'overdue' so finance can enter
                    the remaining tranches from this same card. */}
                {["approved", "issued", "partial", "overdue"].includes(iv.status) && canFinanceApprove && (
                  <div className="rounded-lg bg-ink-50/60 p-3 space-y-2">
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div className="text-[11px] uppercase tracking-wider muted">
                        {t("Payments", "Pembayaran")} · {iv.claims?.length ?? 0} {t("recorded", "tercatat")}
                      </div>
                      {showMoney && iv.total != null && (
                        <div className="text-[11px] muted tabular-nums">
                          {t("Paid", "Dibayar")} {T("Rp")}{" "}{new Intl.NumberFormat("id-ID").format(Math.round(iv.paid_amount ?? 0))}
                          {" / "}
                          <span className={clsx(
                            (iv.outstanding ?? 0) === 0 ? "text-emerald-700 font-medium" : ""
                          )}>
                            {(iv.outstanding ?? 0) === 0
                              ? t("fully paid", "lunas penuh")
                              : t(
                                  "Rp " + new Intl.NumberFormat("id-ID").format(Math.round(iv.outstanding ?? 0)) + " left",
                                  "sisa Rp " + new Intl.NumberFormat("id-ID").format(Math.round(iv.outstanding ?? 0)),
                                )}
                          </span>
                        </div>
                      )}
                    </div>
                    {(iv.claims ?? []).length > 0 && (
                      <ul className="text-[11px] space-y-1">
                        {iv.claims.map((c: any) => (
                          <li key={c.id} className="flex items-center gap-2 flex-wrap">
                            <span className={clsx("chip text-[10px]",
                              c.status === "verified" ? "bg-emerald-50 text-emerald-700"
                              : c.status === "rejected" ? "bg-red-50 text-red-700"
                              : "bg-amber-50 text-amber-700")}>{sl(c.status, CLAIM_STATUS_LABEL_ID)}</span>
                            <span className="tabular-nums font-medium">
                              {T("Rp")}{" "}{new Intl.NumberFormat("id-ID").format(Math.round(c.amount || 0))}
                            </span>
                            {c.method && <span className="muted">· {c.method}</span>}
                            {c.reference && <span className="muted">{T("· ref")}{" "}{c.reference}</span>}
                            {c.paid_at && <span className="muted">· {new Date(c.paid_at).toLocaleDateString(locale())}</span>}
                          </li>
                        ))}
                      </ul>
                    )}
                    {/* Manual entry — finance types in what landed on the bank
                        statement (for customers who pay outside the portal)
                        and it's recorded + verified in one stroke. Full
                        payment auto-advances the project to paid → closed. */}
                    {(iv.outstanding ?? 0) > 0 && (
                      <details>
                        <summary className="cursor-pointer text-brand-700 hover:underline text-[11px]">
                          {t("Enter payment manually (record & verify)", "Masukkan pembayaran manual (catat & verifikasi)")}
                        </summary>
                        {(() => {
                          const pf = payForm[iv.id] ?? {};
                          const today = new Date().toISOString().slice(0, 10);
                          return (
                            <div className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-2">
                              <input className="input" type="number"
                                placeholder={t(
                                  `Amount (outstanding: Rp ${new Intl.NumberFormat("id-ID").format(Math.round(iv.outstanding ?? 0))})`,
                                  `Jumlah (sisa: Rp ${new Intl.NumberFormat("id-ID").format(Math.round(iv.outstanding ?? 0))})`,
                                )}
                                value={pf.amount ?? ""}
                                onChange={(e) => setPayForm((m) => ({ ...m, [iv.id]: { ...pf, amount: e.target.value } }))} />
                              <input className="input" type="date"
                                value={pf.paidAt ?? today}
                                onChange={(e) => setPayForm((m) => ({ ...m, [iv.id]: { ...pf, paidAt: e.target.value } }))} />
                              <select className="input" value={pf.method ?? "bank_transfer"}
                                onChange={(e) => setPayForm((m) => ({ ...m, [iv.id]: { ...pf, method: e.target.value } }))}>
                                <option value="bank_transfer">{t("Bank transfer", "Transfer bank")}</option>
                                <option value="cash">{t("Cash", "Tunai")}</option>
                                <option value="cheque">{t("Cheque", "Cek")}</option>
                                <option value="other">{t("Other", "Lainnya")}</option>
                              </select>
                              <input className="input"
                                placeholder={t("Reference (transfer no., cheque no., etc.)", "Referensi (no. transfer, no. cek, dll.)")}
                                value={pf.reference ?? ""}
                                onChange={(e) => setPayForm((m) => ({ ...m, [iv.id]: { ...pf, reference: e.target.value } }))} />
                              <input className="input sm:col-span-2"
                                placeholder={t("Notes (optional)", "Catatan (opsional)")}
                                value={pf.notes ?? ""}
                                onChange={(e) => setPayForm((m) => ({ ...m, [iv.id]: { ...pf, notes: e.target.value } }))} />
                              <label className="sm:col-span-2 text-[11px] text-ink-600 flex items-center gap-2">
                                {t("Proof of payment (optional):", "Bukti pembayaran (opsional):")}
                                <input type="file"
                                  onChange={(e) => setPayForm((m) => ({ ...m, [iv.id]: { ...pf, file: e.target.files?.[0] ?? null } }))} />
                              </label>
                              <button className="btn-primary sm:col-span-2"
                                disabled={!pf.amount || Number(pf.amount) <= 0 || recordManualPayment.isPending}
                                onClick={() => recordManualPayment.mutate(
                                  {
                                    invoiceId: iv.id,
                                    amount: Number(pf.amount),
                                    paidAt: pf.paidAt || today,
                                    method: pf.method || "bank_transfer",
                                    reference: pf.reference,
                                    notes: pf.notes,
                                    file: pf.file,
                                  },
                                  { onSuccess: () => setPayForm((m) => ({ ...m, [iv.id]: {} })) },
                                )}>
                                {t("Record & verify payment", "Catat & verifikasi pembayaran")}
                              </button>
                              {Number(pf.amount) > 0 && Number(pf.amount) < (iv.outstanding ?? 0) && (
                                <div className="sm:col-span-2 text-[11px] text-amber-700">
                                  {t(
                                    "Partial payment — the invoice stays open with Rp ",
                                    "Pembayaran sebagian — faktur tetap terbuka dengan sisa Rp ",
                                  )}
                                  {new Intl.NumberFormat("id-ID").format(Math.round((iv.outstanding ?? 0) - Number(pf.amount)))}{t(" remaining.", ".")}
                                </div>
                              )}
                            </div>
                          );
                        })()}
                      </details>
                    )}
                  </div>
                )}

                {/* Per-invoice discussion. Finance queries usually concern one
                    invoice, not the whole project, and @mention can pull in
                    whoever raised it. */}
                <details className="mt-2">
                  <summary className="cursor-pointer text-xs text-brand-700 select-none">
                    {t("Discussion", "Diskusi")}
                  </summary>
                  <div className="mt-2">
                    <CommentThread
                      ownerType="invoice"
                      ownerId={iv.id}
                      title={`${t("Invoice", "Faktur")} ${iv.number ?? ""}`.trim()}
                    />
                  </div>
                </details>
              </div>
            );
          })}

          {/* Both signatures are finance's — the goods and the bill leave
              together, and the desk reconciling one against the other signs
              both. Doing them in one press is that desk doing its own job
              twice, so finance sees this as well as the director. Only shown
              when something is actually waiting. */}
          {role === "finance"
            && (inv.some((iv: any) => iv.status === "pending_finance")
                || dos.some((x: any) => !x.approved_at && x.status !== "delivered")) && (
            <div className="rounded-lg border border-brand-200 bg-brand-50/50 p-3 space-y-2">
              <div className="text-[11px] uppercase tracking-wider text-brand-800">
                {t("Sign both at once", "Sahkan keduanya sekaligus")}
              </div>
              <p className="text-[11px] muted">
                {t("Approves every delivery order waiting for release and signs every invoice waiting for finance, with this faktur pajak number. Each can still be signed on its own below.",
                   "Menyetujui semua surat jalan yang menunggu rilis dan mengesahkan semua faktur yang menunggu keuangan, dengan nomor faktur pajak ini. Keduanya tetap bisa disahkan sendiri-sendiri di bawah.")}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <input className="input max-w-xs"
                  placeholder={t("Faktur pajak no. *", "No. faktur pajak *")}
                  aria-label={t("Faktur pajak number for both", "Nomor faktur pajak untuk keduanya")}
                  value={bothFp} onChange={(e) => setBothFp(e.target.value)} />
                <button className="btn-primary"
                  disabled={!bothFp.trim() || approveBoth.isPending}
                  onClick={() => approveBoth.mutate(bothFp.trim(), {
                    onSuccess: () => setBothFp(""),
                  })}>
                  <Stamp size={14} />
                  {t("Approve DO + invoice", "Setujui SJ + faktur")}
                </button>
              </div>
            </div>
          )}

          {canInvoiceDesk && (
            <div className="rounded-lg bg-ink-50/60 p-3 space-y-2">
              <div className="text-[11px] uppercase tracking-wider muted">
                {t("Issue documents", "Terbitkan dokumen")}
              </div>
              <div className="inline-flex rounded-lg border border-ink-200 bg-white p-0.5">
                {([
                  ["dp", t("Down payment (before delivery)", "Down payment (sebelum pengiriman)")],
                  ["final", t("Final invoice (after delivery)", "Faktur final (setelah pengiriman)")],
                ] as ["dp" | "final", string][]).map(([k, label]) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setInvType(k)}
                    className={clsx(
                      "px-3 py-1 rounded-md text-xs font-medium",
                      invType === k ? "bg-brand-50 text-brand-700" : "text-ink-600 hover:bg-ink-50",
                    )}
                  >
                    {T(label)}
                  </button>
                ))}
              </div>
              {invType === "final" && !p.qc_passed_at && (
                <div className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded px-2 py-1">
                  {t(
                    "Final invoice can only be issued after QC has passed. Use \"Down payment\" to bill before delivery, or wait for QC.",
                    "Faktur final hanya bisa diterbitkan setelah QC lulus. Gunakan \"Down payment\" untuk menagih sebelum pengiriman, atau tunggu QC.",
                  )}
                </div>
              )}
              {/* A project is billed once: one invoice, plus at most one down
                  payment beside it. The server refuses a second either way. */}
              {(() => {
                const billed = inv.find((iv: any) => iv.status !== "rejected"
                  && (invType === "dp" ? iv.type === "dp"
                                       : ["final", "single"].includes(iv.type)));
                return billed ? (
                  <div className="text-xs text-ink-700 bg-ink-50 border border-ink-200 rounded px-2 py-1">
                    {invType === "dp"
                      ? t(`This project already has its down-payment invoice — ${billed.number}. Only one is allowed.`,
                          `Proyek ini sudah punya faktur DP — ${billed.number}. Hanya boleh satu.`)
                      : t(`This project already has its invoice — ${billed.number}. A project is billed once; delete that one first if it is wrong.`,
                          `Proyek ini sudah punya faktur — ${billed.number}. Satu proyek ditagih sekali; hapus faktur itu dulu bila salah.`)}
                  </div>
                ) : null;
              })()}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <input className="input" placeholder={t("Amount before PPN (blank = what the customer PO ordered)", "Jumlah sebelum PPN (kosong = nilai PO pelanggan)")}
                  value={invAmount} onChange={(e) => setInvAmount(e.target.value)} />
              </div>
              {/* No file to upload any more: both sheets are generated from
                  the record, the way the PO and the price request already
                  are. Each is produced once the document has been signed off
                  — the invoice when finance enters the faktur pajak number,
                  the delivery order when finance releases it. */}
              <p className="text-[11px] muted">
                {t(
                  "Admin or finance issues these. The system generates both sheets — the invoice once finance signs it off with the faktur pajak number, the delivery order once finance releases it. Nothing to upload.",
                  "Admin atau keuangan yang menerbitkan. Sistem membuat kedua lembarnya — faktur setelah keuangan mengesahkan dengan nomor faktur pajak, surat jalan setelah keuangan merilisnya. Tidak perlu mengunggah apa pun.",
                )}
              </p>
              {/* The delivery order goes first: the goods leave under it and
                  the invoice bills for what it says. Both can still be
                  raised in one press for a job small enough not to want two
                  steps — the DO is still created first either way. */}
              <div className="flex flex-wrap items-center gap-2">
                {invType === "final" && (
                  <button className="btn-ghost"
                    disabled={!p.qc_passed_at}
                    title={t("Fill in the delivery order — its number, and what is on the truck today. The invoice follows once it exists.",
                             "Isi surat jalannya — nomornya, dan apa yang dikirim hari ini. Faktur menyusul setelah surat jalan ada.")}
                    onClick={() => setNewDoOpen(true)}>
                    <Truck size={14} /> {t("1. New delivery order", "1. Surat jalan baru")}
                  </button>
                )}
                <button className={invType === "final" && dos.length === 0
                  ? "btn-ghost" : "btn-primary"}
                  disabled={
                    issueInvoice.isPending
                    || alreadyBilled
                    || (invType === "final" && !p.qc_passed_at)
                    || (invType === "final" && dos.length === 0)
                  }
                  title={invType === "final" && dos.length === 0
                    ? t("Issue the delivery order first — the invoice bills for what it says went out.",
                        "Terbitkan surat jalan dulu — faktur menagih barang yang tertulis di sana.")
                    : undefined}
                  onClick={() => issueInvoice.mutate(
                    {
                      amount: invAmount ? Number(invAmount) : undefined,
                      invoiceType: invType,
                      createDeliveryOrder: false,
                    },
                    { onSuccess: () => setInvAmount("") },
                  )}>
                  <FileText size={14} />
                  {invType === "dp"
                    ? t("Issue DP invoice", "Terbitkan faktur DP")
                    : t("2. Issue invoice", "2. Terbitkan faktur")}
                </button>
                {invType === "final" && dos.length === 0 && (
                  <button className="btn-primary"
                    disabled={issueInvoice.isPending || alreadyBilled || !p.qc_passed_at}
                    title={t("Raise both now — the delivery order is still filed first.",
                             "Terbitkan keduanya sekaligus — surat jalan tetap dibuat lebih dulu.")}
                    onClick={() => issueInvoice.mutate(
                      {
                        amount: invAmount ? Number(invAmount) : undefined,
                        invoiceType: invType,
                        createDeliveryOrder: true,
                      },
                      { onSuccess: () => setInvAmount("") },
                    )}>
                    <FileText size={14} /> {t("Issue both at once", "Terbitkan keduanya sekaligus")}
                  </button>
                )}
              </div>
            </div>
          )}

          {isAdmin && !p.customer_received_at && inv.some((iv: any) => iv.status === "approved") && (
            <button className="btn-ghost" disabled={customerReceived.isPending}
              onClick={() => customerReceived.mutate()}>
              <CheckCircle size={14} /> {t("Confirm customer received", "Konfirmasi pelanggan menerima")}
            </button>
          )}
        </div>
      </div>
      )}

      {/* Deliveries — the sheet the customer signs, so purchasing is out
          along with sales. */}
      {canSeeCustomerDocs && (
      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100">
          <div className="font-semibold flex items-center gap-2">
            <Truck size={15} className="text-brand-600" /> {t("Deliveries", "Pengiriman")}
          </div>
          <div className="flex items-end justify-between gap-3 flex-wrap">
            <div className="text-xs muted">{dos.length} {t("shipment(s)", "kiriman")}</div>
            {canInvoiceDesk && p.qc_passed_at && (
              <button className="btn-ghost py-0.5 px-2 text-[11px]"
                onClick={() => setNewDoOpen(true)}>
                <Plus size={12} /> {t("New delivery order", "Surat jalan baru")}
              </button>
            )}
            {canInvoiceDesk && !p.qc_passed_at && p.stock_qc_passed_at && (
              <button className="btn-ghost py-0.5 px-2 text-[11px] text-teal-800"
                title={t("The stock part has passed its QC — send it ahead of the rest.",
                         "Bagian dari stok sudah lulus QC — kirim lebih dulu.")}
                onClick={() => setNewDoOpen(true)}>
                <Boxes size={12} /> {t("Send the stock part", "Kirim bagian dari stok")}
              </button>
            )}
          </div>
        </div>
        {dos.length === 0 ? (
          <div className="p-8 text-center muted text-sm">{t("No deliveries yet.", "Belum ada pengiriman.")}</div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-ink-50/60">
              <tr>
                <th className="th">{T("DO")}</th>
                <th className="th">{t("Split", "Bagian")}</th>
                <th className="th">{t("Courier", "Kurir")}</th>
                <th className="th">{t("Tracking", "Resi")}</th>
                <th className="th">{T("Status")}</th>
                <th className="th text-right">{t("Actions", "Aksi")}</th>
              </tr>
            </thead>
            <tbody>
              {dos.map((d: any) => {
                const proof = doProof[d.id] ?? {};
                // Every sign-off on a delivery order is finance's: releasing
                // it, verifying the proof, and closing it out.
                const isFinance = role === "finance";
                const isVerified = !!d.verified_at;
                const isDelivered = d.status === "delivered";
                // Settled = finance verified the proof, or it has gone
                // out as delivered. Before that the document is still ours.
                const isApproved = !!d.approved_at;
                const settled = isVerified || isDelivered || isApproved;
                const ed = doEdit[d.id];
                const setEd = (patch: Partial<NonNullable<typeof ed>>) =>
                  setDoEdit((m) => ({ ...m, [d.id]: { ...m[d.id], ...patch } as any }));
                return (
                  <tr key={d.id} className="border-t border-ink-100 align-top">
                    <td className="td font-mono text-xs">
                      {ed ? (
                        <input className="input text-xs py-1 w-32"
                          aria-label={`DO number ${d.number}`}
                          value={ed.number}
                          onChange={(e) => setEd({ number: e.target.value })} />
                      ) : (
                        // The document has its own screen now — the lines it
                        // carries, the destination, the files and the sheet
                        // itself, none of which fit in five columns.
                        <Link to={`/deliveries/${d.id}`}
                          className="text-brand-700 hover:underline">
                          {d.number}
                        </Link>
                      )}
                    </td>
                    <td className="td muted">
                      {ed ? (
                        <input className="input text-xs py-1 w-14" type="number" min={1}
                          aria-label={`Split ${d.number}`}
                          value={ed.split_index}
                          onChange={(e) => setEd({ split_index: e.target.value })} />
                      ) : `#${d.split_index}`}
                    </td>
                    <td className="td">
                      {ed ? (
                        <input className="input text-xs py-1 w-28"
                          aria-label={`Courier ${d.number}`}
                          value={ed.courier}
                          onChange={(e) => setEd({ courier: e.target.value })} />
                      ) : (d.courier ?? "—")}
                    </td>
                    <td className="td font-mono text-xs">
                      {ed ? (
                        <input className="input text-xs py-1 w-28"
                          aria-label={`Tracking ${d.number}`}
                          value={ed.tracking_no}
                          onChange={(e) => setEd({ tracking_no: e.target.value })} />
                      ) : (d.tracking_no ?? "—")}
                    </td>
                    <td className="td space-y-1">
                      <span className={clsx("chip capitalize",
                        isDelivered ? "bg-emerald-50 text-emerald-700"
                        : isVerified ? "bg-cyan-50 text-cyan-700"
                        : (d.files ?? []).length > 0 ? "bg-amber-50 text-amber-700"
                        : isApproved ? "bg-blue-50 text-blue-700"
                        : d.approval?.status === "rejected" ? "bg-red-50 text-red-700"
                        // Unreleased is the state somebody has to act on, so it
                        // stops reading as grey furniture.
                        : "bg-amber-50 text-amber-700"
                      )}>
                        {isDelivered ? t("delivered", "terkirim")
                          : isVerified ? t("verified", "terverifikasi")
                          : (d.files ?? []).length > 0 ? t("awaiting verify", "menunggu verifikasi")
                          : isApproved ? t("approved — sheet issued", "disetujui — surat jalan terbit")
                          : d.approval?.status === "rejected"
                            ? t("sent back by finance", "dikembalikan keuangan")
                            : d.approval?.status === "pending"
                              ? t("with finance", "di meja keuangan")
                              : t("waiting for approval", "menunggu persetujuan")}
                      </span>
                      {/* Why it came back. Without it the desk sees a red chip
                          and has to go and ask. */}
                      {!isApproved && d.approval?.status === "rejected" && d.approval?.notes && (
                        <div className="text-[10px] text-red-700 whitespace-pre-wrap">
                          {d.approval.notes}
                        </div>
                      )}
                      {isApproved && (
                        <div className="text-[10px] muted">
                          {t("approved", "disetujui")}{" "}
                          {new Date(d.approved_at).toLocaleDateString(locale())}
                          {d.approved_by_name && <> {t("by", "oleh")} {d.approved_by_name}</>}
                        </div>
                      )}
                      {isVerified && (
                        <div className="text-[10px] muted">
                          {t("verified", "diverifikasi")} {new Date(d.verified_at).toLocaleDateString(locale())}
                          {d.verified_by_name && <> {t("by", "oleh")} {d.verified_by_name}</>}
                        </div>
                      )}
                      {(d.files ?? []).length > 0 && (
                        <div className="flex flex-wrap gap-1.5 text-[11px]">
                          {d.files.map((f: any) => (
                            <button key={f.id} type="button"
                              className="text-brand-700 hover:underline inline-flex items-center gap-0.5"
                              onClick={() => openPreview(f.download_url, f.filename, f.content_type)}>
                              <FileText size={10} /> {f.filename}
                            </button>
                          ))}
                        </div>
                      )}
                      {isAdmin && !isDelivered && (
                        <details className="text-[11px]">
                          <summary className="cursor-pointer text-brand-700 hover:underline">
                            {(d.files ?? []).length > 0 ? t("Replace proof", "Ganti bukti") : t("Upload proof", "Unggah bukti")}
                          </summary>
                          <div className="mt-1.5 space-y-1.5 bg-ink-50/60 p-2 rounded">
                            <input type="file"
                              className="block w-full text-[11px] file:mr-1.5 file:rounded file:border-0 file:bg-ink-100 file:px-1.5 file:py-0.5 file:text-[11px]"
                              onChange={(e) => setDoProof((m) => ({
                                ...m, [d.id]: { ...proof, file: e.target.files?.[0] ?? null },
                              }))} />
                            <input className="input text-[11px] py-1"
                              placeholder={t("Courier (optional)", "Kurir (opsional)")}
                              defaultValue={d.courier ?? ""}
                              onChange={(e) => setDoProof((m) => ({
                                ...m, [d.id]: { ...proof, courier: e.target.value },
                              }))} />
                            <input className="input text-[11px] py-1"
                              placeholder={t("Tracking no. (optional)", "No. resi (opsional)")}
                              defaultValue={d.tracking_no ?? ""}
                              onChange={(e) => setDoProof((m) => ({
                                ...m, [d.id]: { ...proof, tracking: e.target.value },
                              }))} />
                            <button className="btn-primary py-0.5 px-2 text-[11px]"
                              disabled={!proof.file || uploadDeliveryProof.isPending}
                              onClick={() => proof.file && uploadDeliveryProof.mutate(
                                { doId: d.id, file: proof.file,
                                  courier: proof.courier, tracking: proof.tracking },
                                { onSuccess: () => setDoProof((m) => ({ ...m, [d.id]: {} })) },
                              )}>
                              {t("Upload — finance will verify", "Unggah — keuangan akan verifikasi")}
                            </button>
                          </div>
                        </details>
                      )}
                    </td>
                    <td className="td text-right space-y-1">
                      {/* Correcting or withdrawing the document itself.
                          Only until somebody has signed off on it. */}
                      {/* Releasing the sheet, and printing what was released. */}
                      <div className="flex items-center justify-end gap-1.5">
                        {canApproveDelivery && !isApproved && !isDelivered && (
                          <button className="btn-primary py-0.5 px-2 text-[11px]"
                            disabled={approveDelivery.isPending}
                            title={t("Approve this delivery order — the system then generates the sheet to print.",
                                     "Setujui surat jalan ini — sistem lalu membuat lembarnya untuk dicetak.")}
                            onClick={() => approveDelivery.mutate(d.id)}>
                            <Stamp size={11} /> {t("Approve DO", "Setujui SJ")}
                          </button>
                        )}
                        {isApproved && (
                          <button className="btn-ghost py-0.5 px-2 text-[11px]"
                            onClick={() => downloadFile(
                              `/operation/deliveries/${d.id}/pdf`,
                              `SuratJalan-${d.number}.pdf`)}>
                            <FileDown size={11} /> {t("Delivery order", "Surat jalan")}
                          </button>
                        )}
                        {canApproveDelivery && isApproved && !isVerified && !isDelivered && (
                          <button className="btn-ghost py-0.5 px-2 text-[11px]"
                            disabled={unapproveDelivery.isPending}
                            title={t("Withdraw the approval so this can be corrected and reissued.",
                                     "Tarik persetujuan agar bisa diperbaiki dan diterbitkan ulang.")}
                            onClick={() => unapproveDelivery.mutate(d.id)}>
                            {t("Withdraw", "Tarik")}
                          </button>
                        )}
                      </div>
                      {canEditDelivery && !settled && (
                        <div className="flex items-center justify-end gap-1.5">
                          {ed ? (
                            <>
                              <button className="btn-primary py-0.5 px-2 text-[11px]"
                                disabled={editDelivery.isPending}
                                onClick={() => editDelivery.mutate({
                                  doId: d.id,
                                  patch: {
                                    number: ed.number,
                                    split_index: Number(ed.split_index) || 1,
                                    courier: ed.courier,
                                    tracking_no: ed.tracking_no,
                                  },
                                })}>
                                <Save size={11} /> {t("Save", "Simpan")}
                              </button>
                              <button className="btn-ghost py-0.5 px-2 text-[11px]"
                                onClick={() => setDoEdit((m) => {
                                  const n = { ...m }; delete n[d.id]; return n;
                                })}>
                                {t("Cancel", "Batal")}
                              </button>
                            </>
                          ) : (
                            <>
                              <button className="btn-ghost py-0.5 px-2 text-[11px]"
                                onClick={() => setDoEdit({
                                  [d.id]: {
                                    number: d.number ?? "",
                                    split_index: String(d.split_index ?? 1),
                                    courier: d.courier ?? "",
                                    tracking_no: d.tracking_no ?? "",
                                  },
                                })}>
                                <Pencil size={11} /> {t("Edit", "Ubah")}
                              </button>
                              <button className="btn-ghost text-red-600 py-0.5 px-2 text-[11px]"
                                disabled={deleteDelivery.isPending}
                                onClick={() => {
                                  if (window.confirm(tt(
                                    `Delete ${d.number}? Any proof filed against it goes too. This can't be undone.`,
                                    `Hapus ${d.number}? Bukti yang sudah diunggah untuknya ikut terhapus. Tindakan ini tidak bisa dibatalkan.`,
                                  ))) deleteDelivery.mutate(d.id);
                                }}>
                                <Trash2 size={11} /> {t("Delete", "Hapus")}
                              </button>
                            </>
                          )}
                        </div>
                      )}
                      {isDelivered ? null
                        : isFinance ? (
                          // Finance can both verify and mark delivered. Their
                          // single click does both when no verification exists yet.
                          <button className="btn-primary py-1 px-2 text-xs"
                            disabled={markDelivered.isPending || verifyDelivery.isPending}
                            onClick={() => markDelivered.mutate(d.id)}>
                            <CheckCircle size={13} />
                            {isVerified ? t("Mark delivered", "Tandai terkirim") : t("Verify & mark delivered", "Verifikasi & tandai terkirim")}
                          </button>
                        ) : isVerified ? (
                          <button className="btn-ghost text-emerald-700"
                            disabled={markDelivered.isPending}
                            onClick={() => markDelivered.mutate(d.id)}>
                            <CheckCircle size={13} /> {t("Mark delivered", "Tandai terkirim")}
                          </button>
                        ) : (d.files ?? []).length === 0 ? (
                          // No proof uploaded yet — admin's next step is upload.
                          <span className="muted text-xs">{t("Upload proof to proceed", "Unggah bukti untuk lanjut")}</span>
                        ) : (
                          // Proof is in; just waiting on finance to verify.
                          <span className="chip bg-amber-50 text-amber-700 text-[11px]">
                            {t("Awaiting finance verification", "Menunggu verifikasi keuangan")}
                          </span>
                        )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
      )}

      {/* Invoices list — same audience as the finance close-out card:
          hidden from sales, and from purchasing, who never bills. */}
      {canSeeCustomerDocs && (
      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100">
          <div className="font-semibold flex items-center gap-2">
            <Receipt size={15} className="text-brand-600" /> {t("Invoices", "Faktur")}
          </div>
          <div className="text-xs muted">{inv.length} {t("invoice(s)", "faktur")}</div>
        </div>
        {inv.length === 0 ? (
          <div className="p-8 text-center muted text-sm">{t("No invoices yet.", "Belum ada faktur.")}</div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-ink-50/60">
              <tr>
                <th className="th">{t("Number", "Nomor")}</th>
                <th className="th">{t("Type", "Tipe")}</th>
                <th className="th">{t("Due", "Jatuh tempo")}</th>
                <th className="th">{T("Status")}</th>
                {showMoney && <th className="th text-right">{T("Total")}</th>}
                {canInvoiceDesk && <th className="th text-right">{t("Actions", "Aksi")}</th>}
              </tr>
            </thead>
            <tbody>
              {inv.map((i: any) => {
                // Before finance signs it off, the invoice is still ours to
                // fix — and a duplicate is still ours to withdraw. After,
                // it carries a faktur pajak number and belongs to the tax
                // record; the server refuses either way.
                const unsigned = ["draft", "pending_finance", "rejected"].includes(i.status);
                const unpaid = (i.paid_amount ?? 0) === 0;
                const mayEdit = canInvoiceDesk && unsigned && unpaid;
                const mayDelete = unpaid && (canFinanceApprove || (role === "admin" && unsigned));
                const ie = invEdit[i.id];
                const setIe = (patch: Partial<NonNullable<typeof ie>>) =>
                  setInvEdit((m) => ({ ...m, [i.id]: { ...m[i.id], ...patch } as any }));
                return (
                <tr key={i.id} className="border-t border-ink-100 align-top">
                  <td className="td font-mono text-xs">
                    {ie ? (
                      <input className="input text-xs py-1 w-32"
                        aria-label={`Invoice number ${i.number}`}
                        value={ie.number}
                        onChange={(e) => setIe({ number: e.target.value })} />
                    ) : (
                      // The invoice has its own screen now — the money, what
                      // has been paid against it, the tax number, the files
                      // and the discussion, none of which fit in a row.
                      <Link to={`/invoices/${i.id}`}
                        className="text-brand-700 hover:underline">
                        {i.number}
                      </Link>
                    )}
                  </td>
                  <td className="td capitalize">{i.type}{i.termin_index ? ` #${i.termin_index}` : ""}</td>
                  <td className="td muted">
                    {ie ? (
                      <input className="input text-xs py-1 w-36" type="date"
                        aria-label={`Due date ${i.number}`}
                        value={ie.due_date}
                        onChange={(e) => setIe({ due_date: e.target.value })} />
                    ) : (i.due_date ?? "—")}
                  </td>
                  <td className="td"><span className="chip bg-ink-100 text-ink-700">{sl(i.status, INVOICE_STATUS_LABEL_ID)}</span></td>
                  {showMoney && (
                    <td className="td text-right font-medium tabular-nums">
                      {ie ? (
                        // The two halves of the money, because the e-Faktur
                        // export files them separately — a typed total that
                        // isn't their sum would file a return that doesn't
                        // add up. The total below follows from them.
                        <div className="space-y-1">
                          <label className="flex items-center justify-end gap-1 text-[10px] muted">
                            {t("DPP", "DPP")}
                            <input className="input text-xs py-1 w-28 text-right tabular-nums"
                              type="number" min={0} step="any"
                              aria-label={`Amount ${i.number}`}
                              value={ie.amount}
                              onChange={(e) => setIe({ amount: e.target.value })} />
                          </label>
                          <label className="flex items-center justify-end gap-1 text-[10px] muted">
                            {t("PPN", "PPN")}
                            <input className="input text-xs py-1 w-28 text-right tabular-nums"
                              type="number" min={0} step="any"
                              aria-label={`Tax ${i.number}`}
                              value={ie.tax_amount}
                              onChange={(e) => setIe({ tax_amount: e.target.value })} />
                          </label>
                          <div className="text-[11px]">
                            {idr((Number(ie.amount) || 0) + (Number(ie.tax_amount) || 0))}
                          </div>
                        </div>
                      ) : idr(i.total)}
                    </td>
                  )}
                  {canInvoiceDesk && (
                    <td className="td text-right">
                      <div className="flex items-center justify-end gap-1.5">
                        {ie ? (
                          <>
                            <button className="btn-primary py-0.5 px-2 text-[11px]"
                              disabled={editInvoice.isPending}
                              onClick={() => editInvoice.mutate({
                                invoiceId: i.id,
                                patch: {
                                  number: ie.number,
                                  due_date: ie.due_date || null,
                                  ...(showMoney ? {
                                    amount: Number(ie.amount) || 0,
                                    tax_amount: Number(ie.tax_amount) || 0,
                                  } : {}),
                                },
                              })}>
                              <Save size={11} /> {t("Save", "Simpan")}
                            </button>
                            <button className="btn-ghost py-0.5 px-2 text-[11px]"
                              onClick={() => setInvEdit((m) => {
                                const n = { ...m }; delete n[i.id]; return n;
                              })}>
                              {t("Cancel", "Batal")}
                            </button>
                          </>
                        ) : (
                          <>
                            {mayEdit && (
                              <button className="btn-ghost py-0.5 px-2 text-[11px]"
                                onClick={() => setInvEdit({
                                  [i.id]: {
                                    number: i.number ?? "",
                                    due_date: i.due_date ?? "",
                                    amount: String(i.amount ?? 0),
                                    tax_amount: String(i.tax_amount ?? 0),
                                  },
                                })}>
                                <Pencil size={11} /> {t("Edit", "Ubah")}
                              </button>
                            )}
                            {mayDelete && (
                              <button className="btn-ghost text-red-600 py-0.5 px-2 text-[11px]"
                                title={t(
                                  "Delete this invoice + its faktur pajak record. Blocked once a payment has been verified.",
                                  "Hapus faktur ini + catatan faktur pajaknya. Diblokir jika ada pembayaran yang sudah diverifikasi.",
                                )}
                                disabled={deleteInvoice.isPending}
                                onClick={() => {
                                  const label = i.faktur_pajak_no
                                    ? `${i.number} (FP ${i.faktur_pajak_no})`
                                    : i.number;
                                  if (window.confirm(tt(
                                    `Delete ${label}? This also drops any pending payment claims and file rows tied to it. Verified payments block deletion. This can't be undone.`,
                                    `Hapus ${label}? Ini juga menghapus klaim pembayaran yang menunggu dan baris file yang terkait. Pembayaran terverifikasi memblokir penghapusan. Tindakan ini tidak bisa dibatalkan.`,
                                  ))) deleteInvoice.mutate(i.id);
                                }}>
                                <Trash2 size={11} /> {t("Delete", "Hapus")}
                              </button>
                            )}
                            {i.status === "approved" && (
                              <button className="btn-ghost py-0.5 px-2 text-[11px]"
                                onClick={() => downloadFile(
                                  `/finance/invoices/${i.id}/pdf`,
                                  `Invoice-${i.number}.pdf`)}>
                                <FileDown size={11} /> {t("Invoice", "Faktur")}
                              </button>
                            )}
                            {!mayEdit && !mayDelete && i.status !== "approved" && (
                              <span className="muted text-[11px]">
                                {(i.paid_amount ?? 0) > 0
                                  ? t("paid", "sudah dibayar")
                                  : t("issued", "terbit")}
                              </span>
                            )}
                          </>
                        )}
                      </div>
                    </td>
                  )}
                </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
      )}

      {/* Supplier POs — the customer↔supplier mapping is kept from sales, and
          from admin, who are barred from the PO screens this card links into.
          The server sends them an empty list, so an empty list here means
          "not yours" and the card should not appear at all. */}
      {canSeeOpsDetails && supplierPOs.length > 0 && (
      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100 flex items-end justify-between gap-3 flex-wrap">
          <div>
            <div className="font-semibold flex items-center gap-2">
              <Truck size={15} className="text-brand-600" /> {t("Supplier purchase orders", "Purchase order ke supplier")}
            </div>
            <div className="text-xs muted">{supplierPOs.length} {t("PO(s) for this project", "PO untuk proyek ini")}</div>
          </div>
          <Link to="/purchase-orders" className="text-xs text-brand-700 hover:underline">
            {t("Open Purchasing PO →", "Buka PO Pembelian →")}
          </Link>
        </div>
        {supplierPOs.length === 0 ? (
          <div className="p-8 text-center muted text-sm">{t("No supplier POs yet for this project.", "Belum ada PO supplier untuk proyek ini.")}</div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-ink-50/60">
              <tr>
                <th className="th">{t("Number", "Nomor")}</th>
                <th className="th">{T("Supplier")}</th>
                <th className="th">{t("PO date", "Tanggal PO")}</th>
                <th className="th">{t("Lead", "Lead")}</th>
                <th className="th">{T("Status")}</th>
                {showMoney && <th className="th text-right">{T("Total")}</th>}
              </tr>
            </thead>
            <tbody>
              {supplierPOs.map((po: any) => (
                <tr key={po.id} className="border-t border-ink-100">
                  <td className="td font-mono text-xs">
                    <Link to={`/purchase-orders/${po.id}`} className="text-brand-700 hover:underline">
                      {po.number}
                    </Link>
                    {po.shared && (
                      <span className="chip bg-brand-50 text-brand-700 text-[10px] ml-1.5 font-sans"
                        title={t("One order covering several jobs — the total is for all of them",
                                 "Satu order untuk beberapa pekerjaan — totalnya untuk semuanya")}>
                        {t("shared", "bersama")}
                      </span>
                    )}
                  </td>
                  <td className="td">{po.supplier_name ?? "—"}</td>
                  <td className="td muted">{po.po_date ? new Date(po.po_date).toLocaleDateString(locale()) : "—"}</td>
                  <td className="td muted">{po.quoted_lead_days != null ? `${po.quoted_lead_days}d` : "—"}</td>
                  <td className="td">
                    <span className={clsx("chip capitalize",
                      po.status === "open" ? "bg-emerald-50 text-emerald-700"
                      : po.status === "received" ? "bg-cyan-50 text-cyan-700"
                      : po.status === "pending_approval" ? "bg-amber-50 text-amber-700"
                      : po.status === "cancelled" ? "bg-red-50 text-red-700"
                      : "bg-ink-100 text-ink-700")}>
                      {sl(po.status ?? "", SUPPLIER_PO_STATUS_LABEL_ID)}
                    </span>
                  </td>
                  {showMoney && (
                    <td className="td text-right">
                      <QuotedMoney amount={po.total} currency={po.currency} rate={po.fx_rate} />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      )}

      {/* Legacy purchase requests (only when present — inventory-side flow).
          Hidden from sales alongside the other purchasing internals. */}
      {canSeeOpsDetails && prs.length > 0 && (
        <div className="card overflow-hidden">
          <div className="px-5 py-3 border-b border-ink-100">
            <div className="font-semibold flex items-center gap-2">
              <ShoppingCart size={15} className="text-brand-600" /> {t("Purchase requests", "Permintaan pembelian")}
            </div>
            <div className="text-xs muted">{prs.length} {t("PR(s) (legacy / inventory-raised)", "PR (lama / dari inventori)")}</div>
          </div>
          <ul className="divide-y divide-ink-100">
            {prs.map((pr: any) => (
              <li key={pr.id} className="p-3 flex items-center gap-3">
                <span className="font-mono text-xs">{pr.number}</span>
                <span className="chip bg-ink-100 text-ink-700">{pr.status}</span>
                <span className="text-xs muted">{(pr.items ?? []).length} {t("item(s)", "item")}</span>
                <span className="ml-auto text-[11px] text-ink-400">
                  {new Date(pr.created_at).toLocaleDateString(locale())}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* The project's own attachment shelf is a free-for-all: anyone who can
          open the job drops anything on it — packing lists, vendor invoices,
          drawings — which walks straight around the walls the cards above
          draw. Admin is the role those walls are drawn around most tightly
          (no cost, no supplier PO, no supplier drawing, no customs pack), so
          the shelf is not theirs to browse. Sales for the same reason: every
          internal card on this page is already hidden from them, and a shelf
          holding the drawings and the freight paperwork would hand back what
          those cards withhold. The customer's own PO document, below, is
          theirs and stays.

          Named as who MAY browse rather than who may not, because the server
          answers the same question and the two lists have to agree: finance
          was never in its list either, so the card rendered for them and
          then 403'd on every load. */}
      {canSeeProjectShelf && (
        <AttachmentsSection ownerType="project" ownerId={p.id} />
      )}

      {/* What admin does need off this job is the customer's own PO document —
          the thing they invoice and ship against. It lives on the customer PO,
          so it comes here rather than through the shelf above. Sales too:
          the signed PO scan is theirs to file (the server already lets a rep
          upload and open files on their own customers' POs), and hiding it
          here made a PO visible on its own page look missing from the job. */}
      {(canSeeCustomerDocs || isSales) && data.data.customer_po?.id && (
        <AttachmentsSection
          ownerType="customer_po"
          ownerId={data.data.customer_po.id}
          title={t("Customer PO files", "Berkas PO pelanggan")}
        />
      )}

      {/* Discussion — @mention pulls in anyone, including staff who can't
          open this project. */}
      <CommentThread
        ownerType="project"
        ownerId={p.id}
        title={t("Discussion", "Diskusi")}
      />

      <InvoiceLinesEditor invoiceId={linesFor} open={!!linesFor} firstTime
        onClose={() => setLinesFor(null)} />

      <NewDeliveryOrderModal
        open={newDoOpen}
        projectId={p.id}
        onClose={() => setNewDoOpen(false)}
        onDone={refresh}
      />

      {preview && (
        <FilePreviewModal
          attachmentId={preview.id}
          filename={preview.filename}
          contentType={preview.contentType}
          onClose={() => setPreview(null)}
        />
      )}
    </div>
  );
}

function Field({ icon, label, children }: {
  icon?: React.ReactNode; label: string; children: React.ReactNode;
}) {
  return (
    <div>
      <div className="flex items-center gap-1 text-[11px] uppercase tracking-wider muted">
        {icon} {T(label)}
      </div>
      <div className="mt-1 text-ink-900">{children}</div>
    </div>
  );
}

function EditableTextField({
  label, icon, value, disabled, placeholder, onCommit,
}: {
  label: string;
  icon?: React.ReactNode;
  value: string;
  disabled?: boolean;
  placeholder?: string;
  onCommit: (v: string) => void;
}) {
  // Local draft so typing doesn't fire a PATCH per keystroke. Commits on
  // blur (the natural "I'm done editing" moment) and on Enter; Escape
  // reverts to whatever the parent last passed in. The useEffect keeps
  // the draft in sync if the server-side value changes from outside
  // (refetch after a PATCH, or another user's edit).
  const [draft, setDraft] = useState(value);
  useEffect(() => { setDraft(value); }, [value]);
  return (
    <div>
      <div className="flex items-center gap-1 text-[11px] uppercase tracking-wider muted">
        {icon} {T(label)}
      </div>
      <input
        type="text"
        value={draft}
        disabled={disabled}
        placeholder={placeholder}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => onCommit(draft)}
        onKeyDown={(e) => {
          if (e.key === "Enter") (e.currentTarget as HTMLInputElement).blur();
          if (e.key === "Escape") {
            setDraft(value);
            (e.currentTarget as HTMLInputElement).blur();
          }
        }}
        className="mt-1 w-full bg-transparent border-0 border-b border-dashed border-ink-200 hover:border-brand-300 focus:border-brand-500 focus:outline-none text-ink-900 text-sm py-0.5 px-0 disabled:opacity-50"
      />
    </div>
  );
}

/**
 * Every supplier order feeding this job, as the deliveries they actually are.
 *
 * A job nobody could fill on their own arrives in pieces: the chain from one
 * vendor, the sprockets from another, on different trucks on different days.
 * The project's own `est_arrive_*` fields hold one answer, so this is where
 * the several live — numbered in the order they are expected, each naming the
 * vendor bringing it and the items on it.
 *
 * An order can also be *shared*: one vendor filling three customers' jobs on
 * one truck. Then it appears on all three project pages, marked, showing only
 * that job's share — because the rest of what is on that truck is somebody
 * else's and does not belong on this page.
 */
function SupplierShipments({ projectId }: { projectId: string }) {
  const t = useT();
  const q = useQuery({
    queryKey: ["project-shipments", projectId],
    queryFn: () => api.get(`/purchasing/po/for-project/${projectId}`)
      .then((r) => r.data as any),
    retry: false,
  });
  // Purchasing-side data; sales and anyone without the PO scope just gets a
  // 403 and the card stays out of the way rather than showing an error.
  if (q.error || !q.data || !(q.data.shipments ?? []).length) return null;
  const s = q.data;

  return (
    <div className="card overflow-hidden">
      <header className="px-5 py-3 border-b border-ink-100 flex items-center gap-2 flex-wrap">
        <Truck size={15} className="text-brand-600" />
        <span className="font-semibold">{t("Incoming shipments", "Pengiriman masuk")}</span>
        <span className="text-xs muted">
          {s.shipments.length}{" "}
          {s.shipments.length === 1
            ? t("delivery", "pengiriman")
            : t("deliveries", "pengiriman")}
          {s.supplier_count > 1 && (
            <> · {s.supplier_count} {t("suppliers", "pemasok")}</>
          )}
        </span>
        {s.last_eta && (() => {
          // The latest ETA is only the completion date if every shipment has
          // one. With a supplier who hasn't committed to a date, the honest
          // reading is "not before this" — a job is not complete while one of
          // its trucks is unscheduled, and printing a firm date here is how a
          // customer gets promised a week that nobody actually holds.
          const undated = s.shipments.filter((sh: any) => !sh.eta).length;
          return (
            <span className="ml-auto text-xs">
              <span className="muted">
                {undated
                  ? t("not complete before", "tidak lengkap sebelum")
                  : t("complete when the last lands", "lengkap saat yang terakhir tiba")}:{" "}
              </span>
              <span className="font-medium tabular-nums">{s.last_eta}</span>
              {undated > 0 && (
                <span className="ml-1 chip bg-amber-50 text-amber-700">
                  {undated} {undated === 1
                    ? t("shipment has no date", "pengiriman belum ada tanggal")
                    : t("shipments have no date", "pengiriman belum ada tanggal")}
                </span>
              )}
            </span>
          );
        })()}
      </header>
      <ul className="divide-y divide-ink-100">
        {s.shipments.map((sh: any) => (
          <li key={sh.po_id} className="p-4 flex items-start gap-3 flex-wrap">
            <div className="h-8 w-8 rounded-full bg-brand-100 text-brand-700 grid place-items-center text-sm font-semibold shrink-0">
              {sh.shipment_no}
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                {/* Named, not just numbered. A circled "2" beside a vendor is
                    ambiguous — the word is what makes "it comes in three
                    shipments" readable at a glance. */}
                <span className="font-semibold">
                  {t("Shipment", "Pengiriman")} {sh.shipment_no}
                </span>
                {/* Admin are served these rows with the vendor stripped out —
                    they need the dates, not who is sending them — so there is
                    no number to print and nothing to link to. */}
                {sh.po_id && (
                  <Link to={`/purchase-orders/${sh.po_id}`}
                    className="font-mono text-xs text-brand-700 hover:underline">
                    {sh.number}
                  </Link>
                )}
                {sh.supplier_name && (
                  <span className="font-medium">{sh.supplier_name}</span>
                )}
                <span className="chip bg-ink-100 text-ink-700 uppercase">{sh.status}</span>
                {sh.is_shared && (
                  <span className="chip bg-amber-50 text-amber-700"
                    title={t("This truck also carries another job's goods",
                             "Truk ini juga membawa barang pekerjaan lain")}>
                    {t("shared truck", "satu truk bersama")}
                  </span>
                )}
                {sh.received && (
                  <span className="chip bg-emerald-50 text-emerald-700">
                    {t("received", "diterima")}
                  </span>
                )}
              </div>
              <div className="mt-1 text-xs text-ink-600">
                {sh.items.map((i: any, n: number) => (
                  <span key={n}>
                    {n > 0 && " · "}
                    {i.description}{" "}
                    {/* A line whose UoM was never filled in must not print
                        "(2 )" with a hole where the unit goes. */}
                    <span className="muted">({i.qty}{i.uom ? ` ${i.uom}` : ""})</span>
                  </span>
                ))}
              </div>
            </div>
            <div className="text-right shrink-0">
              <div className="text-[10px] uppercase tracking-wider muted">
                {t("Expected", "Perkiraan")}
              </div>
              <div className="tabular-nums text-sm">
                {sh.eta ?? (sh.quoted_lead_days != null
                  ? `${sh.quoted_lead_days} ${t("days", "hari")}`
                  : "—")}
              </div>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function EditableDateField({
  label, icon, value, disabled, onChange, readOnly, readOnlyHint,
}: {
  label: string;
  icon?: React.ReactNode;
  value: string;
  disabled?: boolean;
  onChange: (v: string) => void;
  /** Show the date, don't offer to change it. Used where the role may see a
   *  date but is not the one who sets it — the backend refuses those writes,
   *  and an input that 403s reads as a broken page rather than a rule. */
  readOnly?: boolean;
  readOnlyHint?: string;
}) {
  // The PATCH endpoint refuses to wipe a date when null is sent — once a
  // date is set, the user can change it but not clear it from this field.
  // Editing fires onChange only on a real value to keep semantics matching
  // the backend's "protected date fields" rule.
  if (readOnly) {
    return (
      <div>
        <div className="flex items-center gap-1 text-[11px] uppercase tracking-wider muted">
          {icon} {T(label)}
        </div>
        <div className="mt-1 text-sm text-ink-900 py-0.5">{value || "—"}</div>
        {readOnlyHint && (
          <div className="text-[10px] muted mt-0.5">{readOnlyHint}</div>
        )}
      </div>
    );
  }
  return (
    <div>
      <div className="flex items-center gap-1 text-[11px] uppercase tracking-wider muted">
        {icon} {T(label)}
      </div>
      <input
        type="date"
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        className="mt-1 w-full bg-transparent border-0 border-b border-dashed border-ink-200 hover:border-brand-300 focus:border-brand-500 focus:outline-none text-ink-900 text-sm py-0.5 px-0 cursor-pointer disabled:opacity-50"
      />
    </div>
  );
}

function Stat({ label, value, tone }: {
  label: string; value: string;
  tone: "brand" | "emerald" | "amber" | "red";
}) {
  const cls = {
    brand:   "bg-brand-50 text-brand-700",
    emerald: "bg-emerald-50 text-emerald-700",
    amber:   "bg-amber-50 text-amber-700",
    red:     "bg-red-50 text-red-700",
  }[tone];
  return (
    <div className="card p-4">
      <div className={`inline-block text-[11px] uppercase tracking-wider px-2 py-0.5 rounded ${cls}`}>
        {T(label)}
      </div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
    </div>
  );
}


/**
 * "This job has no drawing" — said once, on the record, by the director.
 *
 * A catalogue part bought off the shelf has nothing to draw and nothing for
 * the customer to approve, but logistics cannot be set until the drawing is
 * settled. The way through used to be to upload something — a photo, the
 * supplier's web page — and approve that. It costs a minute and it costs the
 * record: the file then says a drawing was approved on a job that never had
 * one, and nobody reading it later can tell which approvals were real.
 *
 * So the skip is its own decision, with a reason, and it is the director's.
 * Anyone else on the procurement or ops side may ask; theirs goes to the
 * approvals queue, and this row says so rather than looking like it worked.
 */
function SkipDrawingRow({
  project, canAsk, isDirector, hasApproved, note, dismissNote,
  onSkip, onUnskip, onDecide, busy,
}: {
  project: any;
  canAsk: boolean;
  isDirector: boolean;
  hasApproved: boolean;
  note: string | null;
  dismissNote: () => void;
  onSkip: (reason: string) => void;
  onUnskip: () => void;
  onDecide: (reqId: string, approve: boolean, notes?: string) => void;
  busy: boolean;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [declining, setDeclining] = useState(false);
  const [why, setWhy] = useState("");
  const skipped = !!project?.drawing_skipped;
  // A request already with the director.
  const pending: { id: string; reason: string | null; requested_by: string | null;
                   requested_at: string } | null = project?.drawing_skip_pending ?? null;

  if (!skipped && !pending && (!canAsk || hasApproved)) return note ? (
    <div className="px-5 py-2 border-b border-ink-100 text-xs text-emerald-800 bg-emerald-50 flex items-start gap-2">
      <span className="flex-1">{note}</span>
      <button onClick={dismissNote} className="opacity-60 hover:opacity-100">×</button>
    </div>
  ) : null;

  return (
    <div className="px-5 py-3 border-b border-ink-100 bg-ink-50/40 text-xs">
      {note && (
        <div className="mb-2 rounded-lg bg-emerald-50 text-emerald-800 px-3 py-2 flex items-start gap-2">
          <span className="flex-1">{note}</span>
          <button onClick={dismissNote} className="opacity-60 hover:opacity-100">×</button>
        </div>
      )}

      {!skipped && pending ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="chip bg-amber-50 text-amber-800">
              {isDirector
                ? t("Asked to skip the drawing", "Diminta melewati gambar")
                : t("Waiting for the director", "Menunggu direktur")}
            </span>
            <span className="text-ink-700">
              {pending.reason
                ? <>&ldquo;{pending.reason}&rdquo;</>
                : <span className="muted">{t("No reason given", "Tanpa alasan")}</span>}
            </span>
            <span className="muted">
              — {pending.requested_by ?? t("someone", "seseorang")}
              {pending.requested_at && <>, {new Date(pending.requested_at).toLocaleDateString(locale())}</>}
            </span>
          </div>
          {isDirector && (declining ? (
            <div className="flex flex-wrap items-end gap-2">
              <input className="input text-xs flex-1 min-w-[220px]" value={why} autoFocus
                aria-label={t("Why not?", "Kenapa tidak?")}
                onChange={(e) => setWhy(e.target.value)}
                placeholder={t("Why not? They will see this (optional)",
                               "Kenapa tidak? Mereka akan melihat ini (opsional)")} />
              <button type="button" disabled={busy} className="btn-ghost text-xs text-red-600"
                onClick={() => { onDecide(pending.id, false, why.trim() || undefined); setDeclining(false); setWhy(""); }}>
                {t("Decline", "Tolak")}
              </button>
              <button type="button" className="btn-ghost text-xs" onClick={() => setDeclining(false)}>
                {t("Cancel", "Batal")}
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" disabled={busy} className="btn-primary text-xs"
                onClick={() => onDecide(pending.id, true)}>
                {t("Approve — skip the drawing", "Setujui — lewati gambar")}
              </button>
              <button type="button" disabled={busy} className="btn-ghost text-xs text-red-600"
                onClick={() => setDeclining(true)}>
                {t("Decline", "Tolak")}
              </button>
            </div>
          ))}
        </div>
      ) : skipped ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="chip bg-amber-50 text-amber-800">
            {t("Drawing stage skipped — customer and supplier drawings",
               "Tahap gambar dilewati — gambar pelanggan dan supplier")}
          </span>
          <span className="muted">
            {project.drawing_skip_reason
              ? project.drawing_skip_reason
              : t("No reason recorded", "Tanpa alasan tercatat")}
          </span>
          {isDirector && (
            <button
              type="button"
              disabled={busy}
              onClick={onUnskip}
              className="text-brand-700 hover:underline disabled:opacity-50"
            >
              {t("Put the drawing stage back", "Kembalikan tahap gambar")}
            </button>
          )}
        </div>
      ) : open ? (
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex-1 min-w-[220px]">
            <label className="block text-[11px] uppercase muted mb-1">
              {t("Why does this job need no drawing?", "Kenapa proyek ini tanpa gambar?")}
            </label>
            <input
              className="input" value={reason} autoFocus
              onChange={(e) => setReason(e.target.value)}
              placeholder={t("Catalogue part, nothing to draw",
                             "Barang katalog, tidak ada yang digambar")}
            />
          </div>
          <button
            type="button"
            disabled={busy}
            className="btn-primary text-xs"
            onClick={() => { onSkip(reason.trim()); setOpen(false); setReason(""); }}
          >
            {isDirector
              ? t("Skip the drawing", "Lewati gambar")
              : t("Ask the director", "Minta ke direktur")}
          </button>
          <button type="button" className="btn-ghost text-xs"
                  onClick={() => setOpen(false)}>
            {t("Cancel", "Batal")}
          </button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <span className="muted">
            {t("Nothing to draw on this job?",
               "Tidak ada yang perlu digambar di proyek ini?")}
          </span>
          <button type="button" className="text-brand-700 hover:underline"
                  onClick={() => setOpen(true)}>
            {isDirector
              ? t("Skip the drawing stage", "Lewati tahap gambar")
              : t("Ask the director to skip it", "Minta direktur melewatinya")}
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * The supplier drawing's own skip line. Skipping the drawing stage covers it
 * too — then it says so, with the stage's reason, rather than looking like a
 * drawing still missing. Otherwise the director can skip just the vendor's
 * sheet (a standard part, or one made to the customer's drawing); nothing
 * waits on it, so this only records the decision.
 */
function SkipSupplierDrawingRow({ project, isDirector, hasApproved, onSkip, onUnskip, busy }: {
  project: any; isDirector: boolean; hasApproved: boolean;
  onSkip: (reason: string) => void; onUnskip: () => void; busy: boolean;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const skipped = !!project?.supplier_drawing_skipped;
  const viaStage = !!project?.supplier_drawing_skip_via_stage;
  if (!skipped && (!isDirector || hasApproved)) return null;
  return (
    <div className="px-5 py-3 border-b border-ink-100 bg-ink-50/40 text-xs">
      {skipped ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="chip bg-amber-50 text-amber-800">
            {viaStage
              ? t("Skipped with the drawing stage", "Dilewati bersama tahap gambar")
              : t("Supplier drawing skipped", "Gambar supplier dilewati")}
          </span>
          <span className="muted">
            {project.supplier_drawing_skip_reason || t("No reason recorded", "Tanpa alasan tercatat")}
          </span>
          {isDirector && !viaStage && (
            <button type="button" disabled={busy} onClick={onUnskip}
              className="text-brand-700 hover:underline disabled:opacity-50">
              {t("Put the supplier drawing back", "Kembalikan gambar supplier")}
            </button>
          )}
        </div>
      ) : open ? (
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex-1 min-w-[220px]">
            <label className="block text-[11px] uppercase muted mb-1">
              {t("Why is there no supplier drawing?", "Kenapa tanpa gambar supplier?")}
            </label>
            <input className="input" value={reason} autoFocus
              onChange={(e) => setReason(e.target.value)}
              placeholder={t("Standard part from the vendor's catalogue",
                             "Barang standar dari katalog vendor")} />
          </div>
          <button type="button" disabled={busy} className="btn-primary text-xs"
            onClick={() => { onSkip(reason.trim()); setOpen(false); setReason(""); }}>
            {t("Skip the supplier drawing", "Lewati gambar supplier")}
          </button>
          <button type="button" className="btn-ghost text-xs" onClick={() => setOpen(false)}>
            {t("Cancel", "Batal")}
          </button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <span className="muted">{t("No supplier drawing on this job?",
                                     "Tidak ada gambar supplier di proyek ini?")}</span>
          <button type="button" className="text-brand-700 hover:underline" onClick={() => setOpen(true)}>
            {t("Skip the supplier drawing", "Lewati gambar supplier")}
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * What arrived, ticked off against what was ordered.
 *
 * This is where goods enter stock. A supplier order moves no quantity when it
 * opens; the receiving work order records what actually arrived, and that is
 * what goes into inventory — against the goods receipt, the paperwork of
 * receiving. The same act makes the supplier owed for it: utang usaha, which
 * lands in finance's payables list.
 *
 * Every line on every supplier order feeding the job, with what was ordered
 * and what has been received so far. Tick the lines that arrived, set the
 * quantity, record. Recording the same figure twice moves nothing.
 *
 * Quantities start at the ordered figure because that is the common case: the
 * whole delivery turned up and there is nothing to type. A short delivery is
 * the one that needs a person, and it is the one thing this makes easy.
 */
function ReceivingPanel({ projectId, onDone }: {
  projectId: string; onDone: () => void;
}) {
  const t = useT();
  const qc = useQueryClient();
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [qty, setQty] = useState<Record<string, string>>({});
  const [flash, setFlash] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const q = useQuery({
    queryKey: ["receiving", projectId],
    queryFn: () => api.get(`/operation/projects/${projectId}/receiving`)
      .then((r) => r.data as any),
  });

  const sync = useMutation({
    mutationFn: (body: { po_id: string; lines: { line_no: number; qty: number }[] }) =>
      api.post(`/operation/projects/${projectId}/receiving`, body).then((r) => r.data),
    onSuccess: (res: any) => {
      const moved = res?.stock_changed?.length ?? 0;
      const owed = Number(res?.payable_added || 0);
      const idrTxt = "Rp " + new Intl.NumberFormat("id-ID").format(Math.round(owed));
      setErr(null);
      setFlash(moved
        ? tt(`Received. ${moved} item(s) into stock${owed ? ` — ${idrTxt} added to utang usaha for finance` : ""}.`,
             `Diterima. ${moved} barang masuk stok${owed ? ` — ${idrTxt} menjadi utang usaha di keuangan` : ""}.`)
        : tt("Recorded. Nothing new arrived — stock already says this.",
             "Tercatat. Tidak ada tambahan — stok sudah sesuai."));
      qc.invalidateQueries({ queryKey: ["receiving", projectId] });
      qc.invalidateQueries({ queryKey: ["inventory"] });
      onDone();
    },
    onError: (e: any) => {
      setFlash(null);
      setErr(e?.response?.data?.errors?.[0]?.message
        ?? e?.response?.data?.detail
        ?? tt("Could not record it", "Gagal mencatat"));
    },
  });

  if (q.isLoading) {
    return <div className="px-5 py-4 text-xs muted">{t("Loading…", "Memuat…")}</div>;
  }
  const pos: any[] = q.data?.purchase_orders ?? [];
  if (!pos.length) {
    return (
      <div className="px-5 py-4 text-xs muted">
        {t("No supplier order is feeding this job yet, so there is nothing to receive against.",
           "Belum ada pesanan supplier untuk proyek ini, jadi belum ada yang bisa diterima.")}
      </div>
    );
  }

  const key = (poId: string, lineNo: number) => `${poId}:${lineNo}`;
  const valueFor = (poId: string, line: any) => {
    const k = key(poId, line.line_no);
    if (qty[k] !== undefined) return qty[k];
    // Pre-filled with the ordered figure: everything arriving is the common
    // case, and it should cost nothing to confirm.
    return String(line.last_received ?? line.ordered ?? 0);
  };

  return (
    <div className="px-5 py-4 space-y-4">
      {flash && (
        <div className="rounded-lg bg-emerald-50 text-emerald-800 px-3 py-2 text-xs flex items-start gap-2">
          <span className="flex-1">{flash}</span>
          <button onClick={() => setFlash(null)} className="opacity-60 hover:opacity-100">×</button>
        </div>
      )}
      {err && (
        <div className="rounded-lg bg-red-50 text-red-800 px-3 py-2 text-xs flex items-start gap-2">
          <span className="flex-1">{err}</span>
          <button onClick={() => setErr(null)} className="opacity-60 hover:opacity-100">×</button>
        </div>
      )}

      {pos.map((po) => {
        const chosen = po.lines.filter((l: any) => picked[key(po.po_id, l.line_no)]);
        return (
          <div key={po.po_id} className="rounded-lg border border-ink-200 bg-white overflow-hidden">
            <div className="px-3 py-2 border-b border-ink-100 flex flex-wrap items-center gap-2 text-xs">
              <span className="font-mono font-medium">{po.number}</span>
              <span className="chip bg-ink-100 text-ink-700">{po.status}</span>
              {po.supplier_name && <span className="muted">{po.supplier_name}</span>}
              {po.receipts?.length > 0 && (
                <span className="muted">
                  · {po.receipts.length} {t("receipt(s) on file", "penerimaan tercatat")}
                </span>
              )}
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-ink-50/60 text-[11px] uppercase muted">
                  <tr>
                    <th className="px-3 py-2 text-left w-8"></th>
                    <th className="px-3 py-2 text-left">{t("Item", "Barang")}</th>
                    <th className="px-3 py-2 text-right">{t("Ordered", "Dipesan")}</th>
                    <th className="px-3 py-2 text-right">{t("In stock now", "Stok saat ini")}</th>
                    <th className="px-3 py-2 text-right w-28">{t("Received", "Diterima")}</th>
                  </tr>
                </thead>
                <tbody>
                  {po.lines.map((l: any) => {
                    const k = key(po.po_id, l.line_no);
                    return (
                      <tr key={k} className="border-t border-ink-100">
                        <td className="px-3 py-2">
                          <input
                            type="checkbox"
                            aria-label={`${t("Receive", "Terima")} ${l.description ?? l.line_no}`}
                            checked={!!picked[k]}
                            onChange={(e) =>
                              setPicked((s) => ({ ...s, [k]: e.target.checked }))}
                          />
                        </td>
                        <td className="px-3 py-2">
                          <div>{l.description ?? "—"}</div>
                          {l.sku && <div className="font-mono text-[11px] muted">{l.sku}</div>}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums">
                          {l.ordered}{l.uom ? ` ${l.uom}` : ""}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums muted">
                          {l.stock_now ?? "—"}
                        </td>
                        <td className="px-3 py-2 text-right">
                          <input
                            className="input text-right py-1"
                            type="number" min="0" step="any"
                            aria-label={`${t("Quantity received", "Jumlah diterima")} ${l.line_no}`}
                            disabled={!picked[k]}
                            value={valueFor(po.po_id, l)}
                            onChange={(e) => setQty((s) => ({ ...s, [k]: e.target.value }))}
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="px-3 py-2 border-t border-ink-100 flex flex-wrap items-center justify-between gap-2">
              <span className="text-[11px] muted">
                {t("Ticked lines are set to the quantity you enter — the stock figure is corrected to match, not added to.",
                   "Baris yang dicentang disetel ke jumlah yang Anda isi — stok dikoreksi agar sesuai, bukan ditambah.")}
              </span>
              <button
                type="button"
                className="btn-primary text-xs"
                disabled={!chosen.length || sync.isPending}
                onClick={() => sync.mutate({
                  po_id: po.po_id,
                  lines: chosen.map((l: any) => ({
                    line_no: l.line_no,
                    qty: Number(valueFor(po.po_id, l)) || 0,
                  })),
                })}
              >
                {sync.isPending
                  ? t("Syncing…", "Menyinkronkan…")
                  : t("Record & sync stock", "Catat & sinkronkan stok")}
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}

// ── Jobs filled from stock ──────────────────────────────────────────────────

/** Replaces "Logistics & import documents" on a job wholly from stock: no
 *  supplier, so no supplier documents — a date and one button. */
function ReadyFromStock({ logistics, canAct, onSetDate, onPick, busy }: {
  projectId: string; logistics: any; canAct: boolean;
  onSetDate: (d: string) => void; onPick: () => void; busy: boolean;
}) {
  const t = useT();
  return (
    <div className="card overflow-hidden">
      <div className="px-5 py-3 border-b border-ink-100">
        <div className="font-semibold flex items-center gap-2">
          <Boxes size={15} className="text-teal-700" /> {t("Ready from stock", "Siap dari stok")}
        </div>
        <div className="text-xs muted">
          {t("Everything on this job is held on our shelf. Nothing to buy, ship in or receive — so no supplier documents.",
             "Semua barang proyek ini ditahan di gudang. Tidak ada yang dibeli, dikirim masuk, atau diterima — jadi tidak perlu dokumen supplier.")}
        </div>
      </div>
      <div className="p-5 grid grid-cols-1 md:grid-cols-2 gap-4 items-end">
        <div>
          <div className="text-[11px] uppercase tracking-wider muted mb-1">{t("Deliver on", "Kirim pada")}</div>
          {canAct && !logistics.delivery_confirmed_at ? (
            <input type="date" className="input" aria-label={t("Deliver on", "Kirim pada")}
              defaultValue={logistics.est_delivery_date ?? ""}
              onChange={(e) => e.target.value && onSetDate(e.target.value)} />
          ) : <div>{logistics.est_delivery_date
                ? new Date(logistics.est_delivery_date + "T00:00:00").toLocaleDateString(locale())
                : "—"}</div>}
          {logistics.days_to_delivery != null && !logistics.delivery_confirmed_at && (
            <div className="text-[11px] muted mt-0.5">{logistics.days_to_delivery} {t("day(s) to go", "hari lagi")}</div>
          )}
        </div>
        <div className="md:text-right">
          {logistics.delivery_confirmed_at ? (
            <div className="text-emerald-700 text-sm">
              {t("Picking since", "Diambil sejak")} {new Date(logistics.delivery_confirmed_at).toLocaleDateString(locale())}
              <div className="text-[11px] muted">{t("Tick the goods off on the pick list under Work orders.",
                                                     "Centang barangnya di daftar ambil pada Work order.")}</div>
            </div>
          ) : canAct ? (
            <>
              <button className="btn-primary" disabled={!logistics.est_delivery_date || busy} onClick={onPick}>
                {busy ? <Loader2 size={14} className="animate-spin" /> : <CheckCircle size={14} />}
                {t("Pick from stock → pick list", "Ambil dari stok → daftar ambil")}
              </button>
              {!logistics.est_delivery_date && (
                <div className="text-[11px] text-amber-700 mt-1">{t("Set the date to deliver first.", "Isi tanggal kirim dulu.")}</div>
              )}
            </>
          ) : <div className="muted text-sm">{t("Not picked yet", "Belum diambil")}</div>}
        </div>
      </div>
    </div>
  );
}

/** A mixed job: the part held on our shelf can be picked, checked and sent
 *  ahead of the goods still coming from a supplier. */
function StockPartCard({ project, hasPickList, canPick, canQc, onDone, onErr }: {
  project: any; hasPickList: boolean; canPick: boolean; canQc: boolean;
  onDone: () => void; onErr: (e: any) => void;
}) {
  const t = useT();
  const [findings, setFindings] = useState("");
  const pick = useMutation({
    mutationFn: () => api.post(`/operation/projects/${project.id}/pick-stock`),
    onSuccess: onDone, onError: onErr,
  });
  const qc = useMutation({
    mutationFn: (decision: "pass" | "fail") => api.post(`/operation/projects/${project.id}/qc`,
      { decision, part: "stock", findings: findings.trim() || undefined }),
    onSuccess: onDone, onError: onErr,
  });
  const sent: string[] = project.stock_first_dos ?? [];
  return (
    <div className="card overflow-hidden">
      <div className="px-5 py-3 border-b border-ink-100">
        <div className="font-semibold flex items-center gap-2">
          <Boxes size={15} className="text-teal-700" /> {t("The stock part", "Bagian dari stok")}
        </div>
        <div className="text-xs muted">
          {t("Part of this job is held on our shelf. It can go out first on its own delivery order; the rest follows when the supplier's goods arrive. One invoice at the end, as now.",
             "Sebagian proyek ini ditahan di gudang. Bagian itu bisa dikirim lebih dulu dengan surat jalan sendiri; sisanya menyusul saat barang supplier tiba. Faktur tetap satu di akhir.")}
        </div>
      </div>
      <div className="p-5 space-y-3 text-sm">
        <div className="flex items-center gap-3 flex-wrap">
          <span className="w-28 shrink-0 font-medium">1. {t("Pick", "Ambil")}</span>
          {hasPickList ? (
            <span className="chip bg-emerald-50 text-emerald-700">{t("Pick list open — under Work orders", "Daftar ambil terbuka — di Work order")}</span>
          ) : canPick ? (
            <button className="btn-ghost text-teal-800" disabled={pick.isPending} onClick={() => pick.mutate()}>
              <Boxes size={13} /> {t("Pick the stock part now", "Ambil bagian dari stok sekarang")}
            </button>
          ) : <span className="muted">{t("Purchasing opens the pick list", "Pembelian membuka daftar ambil")}</span>}
        </div>
        <div className="flex items-start gap-3 flex-wrap">
          <span className="w-28 shrink-0 font-medium pt-1">2. QC</span>
          {project.stock_qc_passed_at ? (
            <span className="chip bg-emerald-50 text-emerald-700">
              {t("Passed", "Lulus")} {new Date(project.stock_qc_passed_at).toLocaleDateString(locale())}
            </span>
          ) : canQc ? (
            <div className="flex items-center gap-2 flex-wrap flex-1">
              <input className="input flex-1 min-w-[12rem]" value={findings}
                onChange={(e) => setFindings(e.target.value)}
                placeholder={t("Findings (optional)", "Temuan (opsional)")}
                aria-label={t("QC findings for the stock part", "Temuan QC bagian dari stok")} />
              <button className="btn-primary" disabled={qc.isPending} onClick={() => qc.mutate("pass")}>
                <CheckCircle size={14} /> {t("Pass the stock part", "Luluskan bagian dari stok")}
              </button>
              <button className="btn-ghost text-red-700" disabled={qc.isPending} onClick={() => qc.mutate("fail")}>
                <XCircle size={14} /> {t("Fail", "Gagal")}
              </button>
              {project.stock_qc_decision === "fail" && (
                <span className="chip bg-red-50 text-red-700">{t("Failed", "Gagal")}{project.stock_qc_findings ? `: ${project.stock_qc_findings}` : ""}</span>
              )}
            </div>
          ) : <span className="muted pt-1">{t("Operations records it", "Operasi yang mencatat")}</span>}
        </div>
        <div className="flex items-center gap-3 flex-wrap">
          <span className="w-28 shrink-0 font-medium">3. {t("Send", "Kirim")}</span>
          {sent.length ? (
            <span className="chip bg-emerald-50 text-emerald-700">{t("Sent on", "Dikirim dengan")} {sent.join(", ")}</span>
          ) : (
            <span className="muted">{project.stock_qc_passed_at
              ? t("Admin raises it: Deliveries → Send the stock part", "Admin membuatnya: Pengiriman → Kirim bagian dari stok")
              : t("After its QC", "Setelah QC-nya")}</span>
          )}
        </div>
      </div>
    </div>
  );
}

/** The pick list work order: what is held for the job, where it sits, ticked
 *  off as it is set aside. Nothing leaves the stock count until the delivery
 *  order. */
function PickPanel({ projectId, onDone }: { projectId: string; onDone: () => void }) {
  const t = useT();
  const q = useQuery({
    queryKey: ["picking", projectId],
    queryFn: () => api.get(`/operation/projects/${projectId}/picking`).then((r) => r.data as {
      lines: { allocation_id: string; sku: string | null; name: string | null; uom: string | null;
               location: string | null; qty: number; outstanding: number; delivered: boolean; picked: boolean }[];
      work_order: { completed_at: string | null } | null;
    }),
  });
  const set = useMutation({
    mutationFn: (body: { allocation_ids?: string[]; picked?: boolean; all?: boolean }) =>
      api.post(`/operation/projects/${projectId}/picking`, body),
    onSuccess: () => { q.refetch(); onDone(); },
  });
  const lines = q.data?.lines ?? [];
  if (q.isLoading) return <div className="p-4 text-sm muted"><Loader2 size={14} className="animate-spin inline" /> {t("Loading…", "Memuat…")}</div>;
  return (
    <div className="p-4 space-y-2">
      <div className="text-xs muted">
        {t("Set aside for this job. Tick each line once it's on the packing bench — all ticked completes the work order.",
           "Disisihkan untuk proyek ini. Centang tiap baris begitu sudah di meja kemas — semua dicentang menyelesaikan work order.")}
      </div>
      {lines.length === 0 ? (
        <div className="text-sm muted">{t("Nothing is held for this job.", "Tidak ada barang yang ditahan untuk proyek ini.")}</div>
      ) : (
        <table className="w-full text-sm bg-white rounded-lg">
          <thead className="bg-ink-50/60">
            <tr>
              <th className="th w-16">{t("Picked", "Diambil")}</th>
              <th className="th">{t("Item", "Barang")}</th>
              <th className="th">{t("Location", "Lokasi")}</th>
              <th className="th text-right">{t("Qty", "Jml")}</th>
            </tr>
          </thead>
          <tbody>
            {lines.map((l) => (
              <tr key={l.allocation_id} className="border-t border-ink-100">
                <td className="td">
                  <input type="checkbox" className="h-4 w-4 rounded border-ink-300 text-brand-600"
                    checked={l.picked} disabled={l.delivered || set.isPending}
                    aria-label={`${t("Picked", "Diambil")}: ${l.name ?? l.sku ?? ""}`}
                    onChange={(e) => set.mutate({ allocation_ids: [l.allocation_id], picked: e.target.checked })} />
                </td>
                <td className="td"><span className="font-mono text-xs muted">{l.sku}</span> {l.name}
                  {l.delivered && <span className="ml-2 chip bg-emerald-50 text-emerald-700 text-[10px]">{t("delivered", "terkirim")}</span>}
                </td>
                <td className="td">{l.location || <span className="muted">{t("not set on the stock card", "belum diisi di kartu stok")}</span>}</td>
                <td className="td text-right tabular-nums">{l.qty} {l.uom}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="flex items-center justify-between gap-2">
        {q.data?.work_order?.completed_at
          ? <span className="chip bg-emerald-50 text-emerald-700">{t("All picked", "Semua sudah diambil")}</span>
          : <span />}
        {lines.some((l) => !l.picked) && (
          <button className="btn-ghost" disabled={set.isPending} onClick={() => set.mutate({ all: true })}>
            <Check size={13} /> {t("Mark all picked", "Tandai semua diambil")}
          </button>
        )}
      </div>
    </div>
  );
}
