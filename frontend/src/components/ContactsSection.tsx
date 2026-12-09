import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Users, Plus, Star, Trash2, Pencil, Save, X, Loader2, Phone, Mail,
  MessageCircle, AlertCircle, FileText, Upload, ChevronDown, ChevronRight,
} from "lucide-react";
import clsx from "clsx";
import { api } from "@/api/client";
import { FilePreviewModal } from "@/components/FilePreviewModal";
import { useT, t as tt, T } from "@/store/lang";

/**
 * The people at a company, on the company's page.
 *
 * Written for customers, now used by suppliers too: the two directories are
 * the same job seen from opposite ends of the same deal, and a card that
 * behaves differently on one of them is a card somebody has to relearn. The
 * only differences are the URL the rows live at, the attachment owner type
 * for their ID cards, and one line of copy.
 */
type OwnerKind = "customer" | "supplier";

const OWNER: Record<OwnerKind, {
  base: (id: string) => string;
  attachmentOwner: string;
  queryKey: string;
}> = {
  customer: {
    base: (id) => `/customers/${id}/contacts`,
    attachmentOwner: "customer_contact",
    queryKey: "customer-contacts",
  },
  supplier: {
    base: (id) => `/purchasing/suppliers/${id}/contacts`,
    attachmentOwner: "supplier_contact",
    queryKey: "supplier-contacts",
  },
};

interface Contact {
  id: string;
  name: string;
  position: string | null;
  phone: string | null;
  whatsapp: string | null;
  email: string | null;
  is_primary: boolean;
  notes: string | null;
  /** Customer contacts: the team they're filed under, and whether it was
   *  chosen or worked out from the position. */
  group?: GroupKey;
  group_chosen?: boolean;
}

// A customer's people, by the team they sit in. Left on Auto, the server
// works the team out from the position (services/contact_groups).
type GroupKey = "procurement" | "engineering" | "maintenance" | "others";
const GROUPS: { key: GroupKey; en: string; id: string }[] = [
  { key: "procurement", en: "Procurement / Purchasing", id: "Pengadaan / Pembelian" },
  { key: "engineering", en: "Planner / Engineering", id: "Perencana / Engineering" },
  { key: "maintenance", en: "Maintenance / User", id: "Maintenance / User" },
  { key: "others", en: "Others", id: "Lainnya" },
];
const OPEN_KEY = "contacts-open-groups";

interface ContactForm {
  name: string;
  position: string;
  phone: string;
  whatsapp: string;
  email: string;
  is_primary: boolean;
  notes: string;
  /** "" = Auto: worked out from the position. */
  contact_group: "" | GroupKey;
}

const EMPTY: ContactForm = {
  name: "", position: "", phone: "", whatsapp: "", email: "",
  is_primary: false, notes: "", contact_group: "",
};

export function ContactsSection(
  { customerId, supplierId }: { customerId?: string; supplierId?: string },
) {
  const kind: OwnerKind = supplierId ? "supplier" : "customer";
  const ownerId = (supplierId ?? customerId)!;
  const cfg = OWNER[kind];
  const t = useT();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState<ContactForm>(EMPTY);
  const [flash, setFlash] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const grouped = kind === "customer";
  // Which groups are open — remembered on this browser; empty groups start shut.
  const [open, setOpen] = useState<Record<string, boolean>>(() => {
    try { return JSON.parse(localStorage.getItem(OPEN_KEY) || "{}"); } catch { return {}; }
  });
  useEffect(() => {
    try { localStorage.setItem(OPEN_KEY, JSON.stringify(open)); } catch { /* private window */ }
  }, [open]);

  const list = useQuery({
    queryKey: [cfg.queryKey, ownerId],
    queryFn: () => api.get(cfg.base(ownerId)).then((r) => r.data as Contact[]),
  });

  const refresh = () => qc.invalidateQueries({ queryKey: [cfg.queryKey, ownerId] });
  const onErr = (e: any) => setFlash({
    kind: "err",
    text: e?.response?.data?.errors?.[0]?.message
      ?? e?.response?.data?.detail
      ?? tt("Save failed", "Gagal menyimpan"),
  });

  const create = useMutation({
    mutationFn: () => api.post(cfg.base(ownerId), payload()),
    onSuccess: () => {
      refresh(); setAdding(false); setForm(EMPTY);
      setFlash({ kind: "ok", text: tt("Contact added.", "PIC ditambahkan.") });
    },
    onError: onErr,
  });
  const patch = useMutation({
    mutationFn: (id: string) => api.patch(`${cfg.base(ownerId)}/${id}`, payload()),
    onSuccess: () => {
      refresh(); setEditing(null); setForm(EMPTY);
      setFlash({ kind: "ok", text: tt("Contact updated.", "PIC diperbarui.") });
    },
    onError: onErr,
  });
  const del = useMutation({
    mutationFn: (id: string) => api.delete(`${cfg.base(ownerId)}/${id}`),
    onSuccess: () => { refresh(); setFlash({ kind: "ok", text: tt("Contact removed.", "PIC dihapus.") }); },
    onError: onErr,
  });

  // Suppliers have no groups: the field isn't sent for them.
  function payload() {
    const { contact_group, ...rest } = form;
    return grouped ? { ...rest, contact_group: contact_group || null } : rest;
  }

  function startEdit(c: Contact) {
    setForm({
      name: c.name,
      position: c.position ?? "",
      phone: c.phone ?? "",
      whatsapp: c.whatsapp ?? "",
      email: c.email ?? "",
      is_primary: c.is_primary,
      notes: c.notes ?? "",
      contact_group: c.group_chosen && c.group ? c.group : "",
    });
    setEditing(c.id);
    setAdding(false);
  }

  return (
    <div className="card overflow-hidden">
      <header className="px-5 py-3 border-b border-ink-100 flex items-center justify-between gap-3 flex-wrap">
        <div>
          <div className="font-semibold flex items-center gap-2">
            <Users size={15} /> {t("Contacts (PICs)", "Kontak (PIC)")}
          </div>
          <div className="text-xs muted">
            {grouped
              ? t(
                  "Every person at this company you talk to, filed by team. The team follows their position unless you pick one.",
                  "Semua orang di perusahaan ini yang Anda hubungi, per tim. Tim mengikuti jabatan kecuali Anda memilihnya."
                )
              : t(
                  "Every person at this company you talk to. Mark one as primary.",
                  "Semua orang di perusahaan ini yang Anda hubungi. Tandai satu sebagai utama."
                )}
          </div>
        </div>
        {!adding && !editing && (
          <button
            className="btn-primary"
            onClick={() => { setForm(EMPTY); setAdding(true); }}
          >
            <Plus size={14} /> {t("Add contact", "Tambah PIC")}
          </button>
        )}
      </header>

      {flash && (
        <div className={clsx(
          "mx-5 mt-3 rounded-lg border px-3 py-2 text-sm flex items-start gap-2",
          flash.kind === "ok"
            ? "border-emerald-200 bg-emerald-50 text-emerald-800"
            : "border-red-200 bg-red-50 text-red-800",
        )}>
          {flash.kind === "ok"
            ? <Save size={14} className="mt-0.5 shrink-0" />
            : <AlertCircle size={14} className="mt-0.5 shrink-0" />}
          <span className="flex-1">{flash.text}</span>
          <button onClick={() => setFlash(null)} className="opacity-60 hover:opacity-100">×</button>
        </div>
      )}

      {(adding || editing) && (
        <div className="mx-5 mt-3 rounded-xl border border-brand-200 bg-brand-50/40 p-4">
          <div className="text-xs font-semibold uppercase muted mb-2">
            {editing ? t("Edit contact", "Ubah PIC") : t("New contact", "PIC baru")}
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <Field label={t("Full name *", "Nama lengkap *")}>
              <input className="input" required value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <Field label={t("Position / title", "Posisi / jabatan")}>
              <input className="input" value={form.position}
                onChange={(e) => setForm({ ...form, position: e.target.value })}
                placeholder={t("Procurement Manager", "Manajer Pengadaan")} />
            </Field>
            <Field label={t("Phone", "Telepon")}>
              <input className="input" value={form.phone}
                onChange={(e) => setForm({ ...form, phone: e.target.value })} />
            </Field>
            <Field label={T("WhatsApp")}>
              <input className="input" value={form.whatsapp}
                onChange={(e) => setForm({ ...form, whatsapp: e.target.value })} />
            </Field>
            <Field label={T("Email")}>
              <input className="input" type="email" value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </Field>
            {grouped && (
              <Field label={t("Group", "Kelompok")}>
                <select className="input" value={form.contact_group}
                  onChange={(e) => setForm({ ...form, contact_group: e.target.value as ContactForm["contact_group"] })}>
                  <option value="">{t("Auto — from the position", "Otomatis — dari jabatan")}</option>
                  {GROUPS.map((g) => <option key={g.key} value={g.key}>{t(g.en, g.id)}</option>)}
                </select>
              </Field>
            )}
            <label className="flex items-center gap-2 text-sm self-end pb-2">
              <input
                type="checkbox"
                checked={form.is_primary}
                onChange={(e) => setForm({ ...form, is_primary: e.target.checked })}
                className="h-4 w-4 rounded border-ink-300 text-brand-600"
              />
              {t("Primary contact", "PIC utama")}
            </label>
            <div className="md:col-span-2">
              <Field label={t("Notes", "Catatan")}>
                <textarea className="input" rows={2} value={form.notes}
                  onChange={(e) => setForm({ ...form, notes: e.target.value })}
                  placeholder={t(
                    "Best time to reach them, preferences, etc.",
                    "Waktu terbaik menghubungi, preferensi, dll."
                  )} />
              </Field>
            </div>
          </div>
          <div className="mt-3 flex justify-end gap-2">
            <button className="btn-ghost" onClick={() => {
              setAdding(false); setEditing(null); setForm(EMPTY);
            }}>
              {t("Cancel", "Batal")}
            </button>
            <button
              className="btn-primary"
              disabled={create.isPending || patch.isPending || !form.name.trim()}
              onClick={() => editing ? patch.mutate(editing) : create.mutate()}
            >
              {create.isPending || patch.isPending
                ? <Loader2 size={14} className="animate-spin" />
                : <Save size={14} />}
              {editing ? t("Save changes", "Simpan perubahan") : t("Add contact", "Tambah PIC")}
            </button>
          </div>
        </div>
      )}

      {list.isLoading ? (
        <div className="p-8 text-center text-sm muted flex items-center justify-center gap-2">
          <Loader2 size={14} className="animate-spin" /> {t("Loading…", "Memuat…")}
        </div>
      ) : !list.data?.length ? (
        <div className="p-8 text-center text-sm muted">
          {kind === "supplier"
            ? t("Nobody listed yet. Add the person who quotes, the one who confirms delivery, and whoever chases the invoice.",
                "Belum ada PIC. Tambahkan orang yang memberi penawaran, yang mengonfirmasi pengiriman, dan yang menagih faktur.")
            : t("No additional contacts yet. The primary PIC on the customer header is enough — add more people here.",
                "Belum ada kontak tambahan. PIC utama di header pelanggan sudah cukup — tambahkan orang lain di sini.")}
        </div>
      ) : (
        grouped ? (
          <div className="divide-y divide-ink-100">
            {GROUPS.map((g) => {
              const people = list.data!.filter((c) => (c.group ?? "others") === g.key);
              const isOpen = open[g.key] ?? people.length > 0;
              return (
                <section key={g.key}>
                  <div className="flex items-center gap-2 px-4 py-2.5 bg-ink-50/60">
                    <button type="button" className="flex items-center gap-2 flex-1 text-left font-medium text-sm"
                      aria-expanded={isOpen}
                      onClick={() => setOpen((o) => ({ ...o, [g.key]: !isOpen }))}>
                      {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                      {t(g.en, g.id)}
                      <span className="chip bg-white text-ink-600 text-[11px]">{people.length}</span>
                    </button>
                    {!adding && !editing && (
                      <button type="button" className="btn-ghost text-xs px-2 py-1"
                        title={t(`Add a contact to ${g.en}`, `Tambah PIC ke ${g.id}`)}
                        onClick={() => {
                          setForm({ ...EMPTY, contact_group: g.key }); setAdding(true);
                          setOpen((o) => ({ ...o, [g.key]: true }));
                        }}>
                        <Plus size={12} /> {t("Add", "Tambah")}
                      </button>
                    )}
                  </div>
                  {isOpen && (people.length ? (
                    <ul className="divide-y divide-ink-100">
                      {people.map((c) => renderRow(c))}
                    </ul>
                  ) : (
                    <div className="px-11 py-3 text-xs muted">{t("Nobody here yet.", "Belum ada.")}</div>
                  ))}
                </section>
              );
            })}
          </div>
        ) : (
        <ul className="divide-y divide-ink-100">
          {list.data.map((c) => renderRow(c))}
        </ul>
        )
      )}
    </div>
  );

  function renderRow(c: Contact) {
    return (
            <li key={c.id} className="p-4 flex items-start gap-3 flex-wrap">
              <div className="h-10 w-10 rounded-full bg-brand-100 text-brand-700 grid place-items-center font-semibold shrink-0">
                {c.name.slice(0, 1).toUpperCase()}
              </div>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-medium">{c.name}</span>
                  {c.is_primary && (
                    <span className="chip bg-amber-50 text-amber-700 inline-flex items-center gap-1">
                      <Star size={11} /> {t("Primary", "Utama")}
                    </span>
                  )}
                  {c.position && <span className="text-xs muted">· {c.position}</span>}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-600">
                  {c.phone && (
                    <a href={`tel:${c.phone}`} className="inline-flex items-center gap-1 hover:text-brand-700">
                      <Phone size={11} /> {c.phone}
                    </a>
                  )}
                  {c.whatsapp && (
                    <a
                      href={`https://wa.me/${c.whatsapp.replace(/[^\d]/g, "")}`}
                      target="_blank" rel="noreferrer"
                      className="inline-flex items-center gap-1 hover:text-brand-700"
                    >
                      <MessageCircle size={11} /> {c.whatsapp}
                    </a>
                  )}
                  {c.email && (
                    <a href={`mailto:${c.email}`} className="inline-flex items-center gap-1 hover:text-brand-700">
                      <Mail size={11} /> {c.email}
                    </a>
                  )}
                </div>
                {c.notes && (
                  <div className="mt-1 text-xs muted">{c.notes}</div>
                )}
                <ContactIdCards contactId={c.id} ownerType={cfg.attachmentOwner} />
              </div>
              <div className="flex gap-1 shrink-0">
                <button
                  className="btn-ghost"
                  onClick={() => startEdit(c)}
                  title={t("Edit", "Ubah")}
                >
                  <Pencil size={13} />
                </button>
                <button
                  className="btn-ghost text-red-600 hover:bg-red-50"
                  onClick={() => {
                    if (window.confirm(tt(
                      `Remove ${c.name} from this company's contacts?`,
                      `Hapus ${c.name} dari daftar kontak perusahaan ini?`
                    ))) {
                      del.mutate(c.id);
                    }
                  }}
                  title={t("Remove", "Hapus")}
                >
                  <Trash2 size={13} />
                </button>
              </div>
            </li>
    );
  }
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="block text-xs font-medium text-ink-600 mb-1">{T(label)}</span>
      {children}
    </label>
  );
}

// KTP / passport / other ID cards attached to a specific contact. Reuses the
// generic /attachments endpoints with owner_type='customer_contact'.
function ContactIdCards({ contactId, ownerType }: { contactId: string; ownerType: string }) {
  const t = useT();
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const list = useQuery({
    queryKey: ["contact-idcards", ownerType, contactId],
    queryFn: () => api.get("/attachments", {
      params: { owner_type: ownerType, owner_id: contactId },
    }).then((r) => r.data as any[]),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["contact-idcards", ownerType, contactId] });

  const upload = useMutation({
    mutationFn: (file: File) => {
      const fd = new FormData();
      fd.append("owner_type", ownerType);
      fd.append("owner_id", contactId);
      fd.append("description", "id_card");
      fd.append("file", file);
      return api.post("/attachments", fd);
    },
    onSuccess: refresh,
    onError: (e: any) => alert(e?.response?.data?.detail ?? tt("Upload failed", "Gagal mengunggah")),
  });
  const del = useMutation({
    mutationFn: (id: string) => api.delete(`/attachments/${id}`),
    onSuccess: refresh,
    onError: (e: any) => alert(e?.response?.data?.detail ?? tt("Delete failed", "Gagal menghapus")),
  });

  // Preview in-page. Fetching the blob and then window.open()ing it loses the
  // click's transient activation, so the popup gets blocked and nothing opens.
  const [preview, setPreview] = useState<{ id: string; filename: string } | null>(null);

  const files = list.data ?? [];
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px]">
      <span className="uppercase tracking-wider muted">{t("ID cards", "Kartu identitas")}</span>
      {files.map((f: any) => (
        <span key={f.id}
          className="inline-flex items-center gap-1 rounded-full bg-ink-50 border border-ink-200 px-2 py-0.5">
          <button type="button" onClick={() => setPreview({ id: f.id, filename: f.filename })}
            className="text-brand-700 hover:underline inline-flex items-center gap-1">
            <FileText size={10} /> {f.filename}
          </button>
          <button type="button" title={t("Remove", "Hapus")}
            className="text-red-600 hover:opacity-80"
            onClick={() => {
              if (window.confirm(tt(`Remove ${f.filename}?`, `Hapus ${f.filename}?`))) del.mutate(f.id);
            }}>
            <X size={10} />
          </button>
        </span>
      ))}
      <input ref={inputRef} type="file" className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) upload.mutate(f);
          if (inputRef.current) inputRef.current.value = "";
        }} />
      <button type="button"
        className="inline-flex items-center gap-1 text-brand-700 hover:underline"
        disabled={upload.isPending}
        onClick={() => inputRef.current?.click()}>
        {upload.isPending ? <Loader2 size={10} className="animate-spin" /> : <Upload size={10} />}
        {t("Upload ID", "Unggah KTP/ID")}
      </button>
      {preview && (
        <FilePreviewModal
          attachmentId={preview.id}
          filename={preview.filename}
          contentType={null}
          onClose={() => setPreview(null)}
        />
      )}
    </div>
  );
}
