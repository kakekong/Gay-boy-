import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronDown, ChevronRight, Cog, ExternalLink, FileText, Link2, Loader2,
  Paperclip, Pencil, Plus, Trash2, X,
} from "lucide-react";
import clsx from "clsx";
import { api } from "@/api/client";
import { useAuthStore } from "@/store/auth";
import { FilePreviewModal } from "@/components/FilePreviewModal";
import { locale, useT } from "@/store/lang";

// ─── Shapes ──────────────────────────────────────────────────────────────────
// Station → parts → types. A type lists what it's made of (one thing a line)
// and carries files and links (attachments, owner `customer_part_type`).

export interface SiteAttachment {
  id: string;
  filename: string;
  content_type: string | null;
  size: number;
  is_link: boolean;
  external_url: string | null;
  uploaded_by: string | null;
  uploaded_by_name: string | null;
}
export interface SiteType { id: string; name: string; items: string[]; attachments: SiteAttachment[] }
export interface SitePart {
  id: string; station: string; part: string; qty: number | null; unit: string | null;
  life_time: string | null; last_change: string | null; note: string | null; types: SiteType[];
}
export interface SitePartsData {
  stations: { station: string; parts: SitePart[] }[];
  part_count: number;
  updated_at: string | null;
  updated_by_name: string | null;
}

export const sitePartsKey = (customerId: string) => ["customer-site-parts", customerId];

export function useSiteParts(customerId: string, enabled = true) {
  return useQuery({
    queryKey: sitePartsKey(customerId),
    queryFn: () => api.get(`/customers/${customerId}/site-parts`).then((r) => r.data as SitePartsData),
    enabled,
    retry: false,
  });
}

function newId(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (ch) => {
      const r = (Math.random() * 16) | 0;
      return (ch === "x" ? r : (r & 0x3) | 0x8).toString(16);
    });
  }
}

function fmtDay(d: string | null): string {
  if (!d) return "—";
  try {
    return new Date(d + "T00:00:00").toLocaleDateString(locale(), { day: "2-digit", month: "short", year: "numeric" });
  } catch {
    return d;
  }
}

function fmtQty(p: { qty: number | null; unit: string | null }): string {
  if (p.qty == null) return "—";
  const n = p.qty.toLocaleString(locale(), { maximumFractionDigits: 3 });
  return p.unit ? `${n} ${p.unit}` : n;
}

function errText(e: any, fallback: string): string {
  return e?.response?.data?.errors?.[0]?.message ?? e?.response?.data?.detail ?? fallback;
}

// ─── One type's files and links ──────────────────────────────────────────────

function AttachmentChips({
  list, onOpen, onRemove,
}: {
  list: SiteAttachment[];
  onOpen: (a: SiteAttachment) => void;
  onRemove?: (a: SiteAttachment) => void;
}) {
  const t = useT();
  const me = useAuthStore((s) => s.user);
  if (!list.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {list.map((a) => (
        <span key={a.id}
          className="inline-flex items-center gap-1 rounded-md border border-ink-200 bg-white pl-2 pr-1 py-0.5 text-xs max-w-full">
          {a.is_link ? <Link2 size={12} className="text-brand-600 shrink-0" />
            : <FileText size={12} className="text-brand-600 shrink-0" />}
          <button type="button" className="truncate text-brand-700 hover:underline text-left"
            title={a.is_link ? (a.external_url ?? "") : t("Open", "Buka")}
            onClick={() => onOpen(a)}>
            {a.filename}
          </button>
          {a.is_link && <ExternalLink size={11} className="muted shrink-0" />}
          {onRemove && me && (a.uploaded_by === me.id || me.role === "director") && (
            <button type="button" className="p-0.5 rounded hover:bg-red-50 text-red-600 shrink-0"
              title={t("Remove", "Hapus")} onClick={() => onRemove(a)}>
              <X size={11} />
            </button>
          )}
        </span>
      ))}
    </div>
  );
}

function useOpener() {
  const [preview, setPreview] = useState<SiteAttachment | null>(null);
  const open = (a: SiteAttachment) => {
    if (a.is_link && a.external_url) window.open(a.external_url, "_blank", "noopener");
    else setPreview(a);
  };
  const modal = preview ? (
    <FilePreviewModal attachmentId={preview.id} filename={preview.filename}
      contentType={preview.content_type} onClose={() => setPreview(null)} />
  ) : null;
  return { open, modal };
}

// ─── The card on the customer page ───────────────────────────────────────────

export function SitePartsCard({
  customerId, canEdit, onEdit,
}: {
  customerId: string;
  canEdit: boolean;
  onEdit: () => void;
}) {
  const t = useT();
  const q = useSiteParts(customerId);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const { open: openFile, modal } = useOpener();
  const data = q.data;

  return (
    <div className="card overflow-hidden">
      <header className="px-5 py-3 border-b border-ink-100 flex items-center justify-between gap-3 flex-wrap">
        <div>
          <div className="font-semibold flex items-center gap-2">
            <Cog size={15} className="text-brand-600" /> {t("Installed parts", "Part terpasang")}
          </div>
          <div className="text-xs muted">
            {t(
              "What's fitted at their plant, station by station: how many, how long it lasts, when it was last changed.",
              "Yang terpasang di pabrik mereka, per stasiun: berapa banyak, berapa lama umurnya, kapan terakhir diganti.",
            )}
            {data?.updated_at && (
              <> · {t("updated", "diperbarui")} {fmtDay(data.updated_at.slice(0, 10))}
                {data.updated_by_name ? ` ${t("by", "oleh")} ${data.updated_by_name}` : ""}</>
            )}
          </div>
        </div>
        {canEdit && (
          <button className="btn-ghost" onClick={onEdit}>
            <Pencil size={14} /> {data?.part_count ? t("Edit parts", "Ubah part") : t("Add parts", "Tambah part")}
          </button>
        )}
      </header>

      {q.isLoading ? (
        <div className="px-5 py-6 text-sm muted flex items-center gap-2"><Loader2 size={14} className="animate-spin" /> {t("Loading…", "Memuat…")}</div>
      ) : q.isError ? (
        <div className="px-5 py-4 text-sm text-red-700">{errText(q.error, t("Couldn't load the parts.", "Gagal memuat part."))}</div>
      ) : !data?.stations.length ? (
        <div className="px-5 py-6 text-sm muted">
          {t("No parts recorded yet.", "Belum ada part yang dicatat.")}
          {canEdit && <> {t("Add them with Edit → Installed parts.", "Tambahkan lewat Edit → Part terpasang.")}</>}
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm min-w-[860px]">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wide text-ink-500 bg-ink-50/60 border-b border-ink-100">
                <th className="px-4 py-2 font-medium w-[13%]">{t("Station", "Stasiun")}</th>
                <th className="px-3 py-2 font-medium w-[13%]">{t("Parts", "Part")}</th>
                <th className="px-3 py-2 font-medium">{t("Description", "Deskripsi")}</th>
                <th className="px-3 py-2 font-medium text-right w-[9%]">{t("QTY", "Jml")}</th>
                <th className="px-3 py-2 font-medium w-[11%]">{t("Life time", "Umur pakai")}</th>
                <th className="px-3 py-2 font-medium w-[11%]">{t("Last change", "Terakhir ganti")}</th>
                <th className="px-3 py-2 font-medium w-[16%]">{t("Note", "Catatan")}</th>
              </tr>
            </thead>
            {data.stations.map((s) => (
              <tbody key={s.station} className="border-b-2 border-ink-200 last:border-b-0">
                {s.parts.map((p, i) => (
                  <tr key={p.id} className={clsx("align-top", i > 0 && "border-t border-ink-100")}>
                    {i === 0 && (
                      <td rowSpan={s.parts.length} className="px-4 py-2.5 font-semibold text-ink-900 bg-ink-50/40 border-r border-ink-100">
                        {s.station}
                        <div className="text-[11px] font-normal muted">
                          {s.parts.length} {t(s.parts.length === 1 ? "part" : "parts", "part")}
                        </div>
                      </td>
                    )}
                    <td className="px-3 py-2.5 font-medium">{p.part}</td>
                    <td className="px-3 py-2">
                      {p.types.length === 0 ? <span className="muted">—</span> : (
                        <div className="space-y-1">
                          {p.types.map((ty) => {
                            const isOpen = !!open[ty.id];
                            const files = ty.attachments.length;
                            return (
                              <div key={ty.id} className="rounded-md border border-ink-100">
                                <button type="button" aria-expanded={isOpen}
                                  className="w-full flex items-center gap-1.5 px-2 py-1 text-left hover:bg-ink-50"
                                  onClick={() => setOpen((o) => ({ ...o, [ty.id]: !isOpen }))}>
                                  {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                                  <span className="font-medium">{ty.name}</span>
                                  <span className="text-[11px] muted">
                                    {ty.items.length} {t(ty.items.length === 1 ? "item" : "items", "item")}
                                    {files > 0 && <> · <Paperclip size={10} className="inline -mt-0.5" /> {files}</>}
                                  </span>
                                </button>
                                {isOpen && (
                                  <div className="px-3 pb-2 pt-1 space-y-2 border-t border-ink-100">
                                    {ty.items.length ? (
                                      <ul className="list-disc pl-4 space-y-0.5">
                                        {ty.items.map((it, k) => <li key={k}>{it}</li>)}
                                      </ul>
                                    ) : <div className="text-xs muted">{t("Nothing listed.", "Belum ada isi.")}</div>}
                                    <AttachmentChips list={ty.attachments} onOpen={openFile} />
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums whitespace-nowrap">{fmtQty(p)}</td>
                    <td className="px-3 py-2.5">{p.life_time || <span className="muted">—</span>}</td>
                    <td className="px-3 py-2.5 whitespace-nowrap">{fmtDay(p.last_change)}</td>
                    <td className="px-3 py-2.5 whitespace-pre-line text-ink-700">{p.note || <span className="muted">—</span>}</td>
                  </tr>
                ))}
              </tbody>
            ))}
          </table>
        </div>
      )}
      {modal}
    </div>
  );
}

// ─── The editor (customer Edit form, step 3) ────────────────────────────────

export interface DraftType { id: string; name: string; items: string[]; attachments: SiteAttachment[] }
export interface DraftPart {
  id: string; part: string; qty: string; unit: string; life_time: string;
  last_change: string; note: string; types: DraftType[];
}
export interface DraftStation { key: string; station: string; parts: DraftPart[] }

export function toDraft(data: SitePartsData | undefined): DraftStation[] {
  return (data?.stations ?? []).map((s) => ({
    key: newId(),
    station: s.station,
    parts: s.parts.map((p) => ({
      id: p.id, part: p.part, qty: p.qty == null ? "" : String(p.qty), unit: p.unit ?? "",
      life_time: p.life_time ?? "", last_change: p.last_change ?? "", note: p.note ?? "",
      types: p.types.map((ty) => ({ id: ty.id, name: ty.name, items: [...ty.items], attachments: ty.attachments })),
    })),
  }));
}

const blankPart = (): DraftPart => ({
  id: newId(), part: "", qty: "", unit: "", life_time: "", last_change: "", note: "", types: [],
});
const blankType = (n: number): DraftType => ({ id: newId(), name: `Type ${n}`, items: [""], attachments: [] });

function partIsBlank(p: DraftPart) {
  return !p.part.trim() && !p.qty.trim() && !p.life_time.trim() && !p.last_change && !p.note.trim()
    && p.types.every((ty) => !ty.items.some((i) => i.trim()) && !ty.attachments.length);
}

/** The payload for PUT /site-parts, or the first thing that's missing. */
export function fromDraft(stations: DraftStation[], t: (en: string, id: string) => string):
  { parts: any[] } | { error: string } {
  const parts: any[] = [];
  for (const s of stations) {
    const rows = s.parts.filter((p) => !partIsBlank(p));
    if (!rows.length) continue;
    if (!s.station.trim()) return { error: t("Give every station a name.", "Beri nama setiap stasiun.") };
    for (const p of rows) {
      if (!p.part.trim()) {
        return { error: t(`A part at ${s.station} has no name.`, `Ada part di ${s.station} tanpa nama.`) };
      }
      if (p.qty.trim() && isNaN(Number(p.qty.replace(",", ".")))) {
        return { error: t(`QTY for ${p.part} isn't a number.`, `Jumlah untuk ${p.part} bukan angka.`) };
      }
      parts.push({
        id: p.id, station: s.station.trim(), part: p.part.trim(),
        qty: p.qty.trim() || null, unit: p.unit.trim() || null, life_time: p.life_time.trim() || null,
        last_change: p.last_change || null, note: p.note.trim() || null,
        types: p.types.map((ty) => ({ id: ty.id, name: ty.name.trim(), items: ty.items.filter((i) => i.trim()) })),
      });
    }
  }
  return { parts };
}

export function SitePartsEditor({
  value, onChange, saveNow,
}: {
  value: DraftStation[];
  onChange: (next: DraftStation[]) => void;
  /** Saves the table as it stands, so a file can hang on a type. Resolves
   *  to the ids of the types now saved, or null when the save failed. */
  saveNow: () => Promise<Set<string> | null>;
}) {
  const t = useT();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [linkFor, setLinkFor] = useState<string | null>(null);
  const [link, setLink] = useState({ url: "", label: "" });
  const fileRef = useRef<HTMLInputElement>(null);
  const fileFor = useRef<string | null>(null);
  const { open: openFile, modal } = useOpener();

  const setStation = (key: string, patch: Partial<DraftStation>) =>
    onChange(value.map((s) => (s.key === key ? { ...s, ...patch } : s)));
  const setPart = (key: string, id: string, patch: Partial<DraftPart>) =>
    onChange(value.map((s) => (s.key !== key ? s : {
      ...s, parts: s.parts.map((p) => (p.id === id ? { ...p, ...patch } : p)),
    })));
  const setType = (key: string, pid: string, tid: string, patch: Partial<DraftType>) =>
    onChange(value.map((s) => (s.key !== key ? s : {
      ...s, parts: s.parts.map((p) => (p.id !== pid ? p : {
        ...p, types: p.types.map((ty) => (ty.id === tid ? { ...ty, ...patch } : ty)),
      })),
    })));
  // Attachments are set on the latest draft the form holds, after a save.
  const patchAttachments = (tid: string, fn: (list: SiteAttachment[]) => SiteAttachment[], base: DraftStation[]) =>
    base.map((s) => ({
      ...s, parts: s.parts.map((p) => ({
        ...p, types: p.types.map((ty) => (ty.id === tid ? { ...ty, attachments: fn(ty.attachments) } : ty)),
      })),
    }));

  const latest = useRef(value);
  latest.current = value;

  async function savedFirst(tid: string): Promise<boolean> {
    const saved = await saveNow();
    if (!saved) return false;
    if (!saved.has(tid)) {
      setErr(t("Give the part a name first, then attach.", "Isi nama part dulu, lalu lampirkan."));
      return false;
    }
    return true;
  }

  async function attachFile(tid: string, file: File) {
    setErr(null); setBusy(tid);
    try {
      if (!(await savedFirst(tid))) return;
      const form = new FormData();
      form.append("file", file);
      form.append("owner_type", "customer_part_type");
      form.append("owner_id", tid);
      const r = await api.post("/attachments", form, { headers: { "Content-Type": "multipart/form-data" } });
      onChange(patchAttachments(tid, (l) => [...l, { ...r.data, is_link: false }], latest.current));
    } catch (e: any) {
      setErr(errText(e, t("Upload failed", "Gagal mengunggah")));
    } finally {
      setBusy(null);
    }
  }

  async function attachLink(tid: string) {
    if (!link.url.trim()) return;
    setErr(null); setBusy(tid);
    try {
      if (!(await savedFirst(tid))) return;
      const r = await api.post("/attachments/link", {
        owner_type: "customer_part_type", owner_id: tid,
        url: link.url.trim(), label: link.label.trim() || undefined,
      });
      onChange(patchAttachments(tid, (l) => [...l, { ...r.data, is_link: true }], latest.current));
      setLinkFor(null); setLink({ url: "", label: "" });
    } catch (e: any) {
      setErr(errText(e, t("Couldn't add the link", "Gagal menambah tautan")));
    } finally {
      setBusy(null);
    }
  }

  async function removeAttachment(tid: string, a: SiteAttachment) {
    if (!window.confirm(t(`Remove ${a.filename}?`, `Hapus ${a.filename}?`))) return;
    setErr(null);
    try {
      await api.delete(`/attachments/${a.id}`);
      onChange(patchAttachments(tid, (l) => l.filter((x) => x.id !== a.id), latest.current));
    } catch (e: any) {
      setErr(errText(e, t("Couldn't remove it", "Gagal menghapus")));
    }
  }

  return (
    <div className="space-y-3">
      <div className="text-sm muted">
        {t(
          "Parts fitted at this customer's plant, station by station. A part can come in several types; open a type to list what it's made of and attach files or links. Attaching saves the table first.",
          "Part yang terpasang di pabrik pelanggan, per stasiun. Satu part bisa punya beberapa tipe; buka tipe untuk mengisi isinya dan melampirkan berkas atau tautan. Melampirkan akan menyimpan tabel dulu.",
        )}
      </div>

      <input ref={fileRef} type="file" className="hidden" multiple
        onChange={(e) => {
          const tid = fileFor.current;
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (!tid) return;
          (async () => { for (const f of files) await attachFile(tid, f); })();
        }} />

      {value.length === 0 && (
        <div className="rounded-xl border border-dashed border-ink-200 p-6 text-center text-sm muted">
          {t("No stations yet. Start with the first one, e.g. Feeder.", "Belum ada stasiun. Mulai dengan yang pertama, misalnya Feeder.")}
        </div>
      )}

      {value.map((s) => (
        <section key={s.key} className="rounded-xl border border-ink-200 bg-white">
          <div className="flex items-center gap-2 px-3 py-2 bg-ink-50/70 border-b border-ink-100 rounded-t-xl">
            <span className="text-xs font-medium text-ink-600 shrink-0">{t("Station", "Stasiun")}</span>
            <input className="input py-1.5 font-semibold" value={s.station} aria-label={t("Station name", "Nama stasiun")}
              placeholder={t("e.g. Feeder", "mis. Feeder")}
              onChange={(e) => setStation(s.key, { station: e.target.value })} />
            <button type="button" className="btn-ghost text-red-600 hover:bg-red-50 shrink-0 px-2"
              title={t("Remove this station and its parts", "Hapus stasiun ini beserta part-nya")}
              onClick={() => {
                const hasFiles = s.parts.some((p) => p.types.some((ty) => ty.attachments.length));
                if (s.parts.some((p) => !partIsBlank(p)) && !window.confirm(t(
                  `Remove ${s.station || "this station"} and its ${s.parts.length} part(s)?${hasFiles ? " Their files go too, once you save." : ""}`,
                  `Hapus ${s.station || "stasiun ini"} dan ${s.parts.length} part-nya?${hasFiles ? " Berkasnya ikut terhapus saat disimpan." : ""}`,
                ))) return;
                onChange(value.filter((x) => x.key !== s.key));
              }}>
              <Trash2 size={14} />
            </button>
          </div>

          <div className="divide-y divide-ink-100">
            {s.parts.map((p) => (
              <div key={p.id} className="p-3 space-y-2">
                <div className="grid grid-cols-2 md:grid-cols-12 gap-2 items-end">
                  <label className="col-span-2 md:col-span-3 block">
                    <span className="block text-xs font-medium text-ink-600 mb-1">{t("Part *", "Part *")}</span>
                    <input className="input" value={p.part} placeholder={t("e.g. Chain", "mis. Chain")}
                      onChange={(e) => setPart(s.key, p.id, { part: e.target.value })} />
                  </label>
                  <label className="md:col-span-1 block">
                    <span className="block text-xs font-medium text-ink-600 mb-1">{t("QTY", "Jml")}</span>
                    <input className="input text-right" inputMode="decimal" value={p.qty}
                      onChange={(e) => setPart(s.key, p.id, { qty: e.target.value })} />
                  </label>
                  <label className="md:col-span-2 block">
                    <span className="block text-xs font-medium text-ink-600 mb-1">{t("Unit", "Satuan")}</span>
                    <input className="input" value={p.unit} placeholder="pcs"
                      onChange={(e) => setPart(s.key, p.id, { unit: e.target.value })} />
                  </label>
                  <label className="md:col-span-2 block">
                    <span className="block text-xs font-medium text-ink-600 mb-1">{t("Life time", "Umur pakai")}</span>
                    <input className="input" value={p.life_time} placeholder={t("12 months", "12 bulan")}
                      onChange={(e) => setPart(s.key, p.id, { life_time: e.target.value })} />
                  </label>
                  <label className="md:col-span-2 block">
                    <span className="block text-xs font-medium text-ink-600 mb-1">{t("Last change", "Terakhir ganti")}</span>
                    <input className="input" type="date" value={p.last_change}
                      onChange={(e) => setPart(s.key, p.id, { last_change: e.target.value })} />
                  </label>
                  <label className="col-span-2 md:col-span-2 block">
                    <span className="block text-xs font-medium text-ink-600 mb-1">{t("Note", "Catatan")}</span>
                    <div className="flex gap-1">
                      <input className="input" value={p.note}
                        onChange={(e) => setPart(s.key, p.id, { note: e.target.value })} />
                      <button type="button" className="btn-ghost text-red-600 hover:bg-red-50 px-2 shrink-0"
                        title={t("Remove this part", "Hapus part ini")}
                        onClick={() => {
                          if (!partIsBlank(p) && !window.confirm(t(`Remove ${p.part || "this part"}?`, `Hapus ${p.part || "part ini"}?`))) return;
                          setStation(s.key, { parts: s.parts.filter((x) => x.id !== p.id) });
                        }}>
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </label>
                </div>

                <div className="pl-1">
                  <div className="text-xs font-medium text-ink-600 mb-1">{t("Description — types", "Deskripsi — tipe")}</div>
                  <div className="space-y-1.5">
                    {p.types.map((ty) => {
                      const isOpen = open[ty.id] ?? !ty.items.some((i) => i.trim());
                      return (
                        <div key={ty.id} className="rounded-lg border border-ink-200">
                          <div className="flex items-center gap-1.5 px-2 py-1">
                            <button type="button" aria-expanded={isOpen} className="p-1 rounded hover:bg-ink-50"
                              title={isOpen ? t("Collapse", "Tutup") : t("Expand", "Buka")}
                              onClick={() => setOpen((o) => ({ ...o, [ty.id]: !isOpen }))}>
                              {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                            </button>
                            <input className="input py-1 text-sm font-medium max-w-[220px]" value={ty.name}
                              aria-label={t("Type name", "Nama tipe")}
                              onChange={(e) => setType(s.key, p.id, ty.id, { name: e.target.value })} />
                            <span className="text-[11px] muted flex-1">
                              {ty.items.filter((i) => i.trim()).length} {t("items", "item")}
                              {ty.attachments.length > 0 && <> · <Paperclip size={10} className="inline -mt-0.5" /> {ty.attachments.length}</>}
                            </span>
                            {busy === ty.id && <Loader2 size={13} className="animate-spin text-brand-600" />}
                            <button type="button" className="p-1 rounded hover:bg-red-50 text-red-600"
                              title={t("Remove this type", "Hapus tipe ini")}
                              onClick={() => {
                                if ((ty.items.some((i) => i.trim()) || ty.attachments.length) && !window.confirm(t(
                                  `Remove ${ty.name}?${ty.attachments.length ? " Its files go too, once you save." : ""}`,
                                  `Hapus ${ty.name}?${ty.attachments.length ? " Berkasnya ikut terhapus saat disimpan." : ""}`,
                                ))) return;
                                setPart(s.key, p.id, { types: p.types.filter((x) => x.id !== ty.id) });
                              }}>
                              <Trash2 size={13} />
                            </button>
                          </div>
                          {isOpen && (
                            <div className="border-t border-ink-100 px-3 py-2 space-y-2">
                              {ty.items.map((it, k) => (
                                <div key={k} className="flex items-center gap-1.5">
                                  <span className="text-ink-400 text-xs w-4 text-right">{k + 1}.</span>
                                  <input className="input py-1 text-sm" value={it}
                                    placeholder={t("e.g. RS120 chain, connecting link…", "mis. RS120 chain, connecting link…")}
                                    onChange={(e) => setType(s.key, p.id, ty.id, { items: ty.items.map((x, j) => (j === k ? e.target.value : x)) })}
                                    onKeyDown={(e) => {
                                      if (e.key === "Enter") {
                                        e.preventDefault();
                                        setType(s.key, p.id, ty.id, { items: [...ty.items.slice(0, k + 1), "", ...ty.items.slice(k + 1)] });
                                      }
                                    }} />
                                  <button type="button" className="p-1 rounded hover:bg-ink-50 muted" title={t("Remove line", "Hapus baris")}
                                    onClick={() => setType(s.key, p.id, ty.id, { items: ty.items.filter((_, j) => j !== k) })}>
                                    <X size={13} />
                                  </button>
                                </div>
                              ))}
                              <button type="button" className="text-xs text-brand-700 hover:underline inline-flex items-center gap-1"
                                onClick={() => setType(s.key, p.id, ty.id, { items: [...ty.items, ""] })}>
                                <Plus size={12} /> {t("Add a line", "Tambah baris")}
                              </button>

                              <div className="pt-1 space-y-1.5">
                                <AttachmentChips list={ty.attachments} onOpen={openFile}
                                  onRemove={(a) => removeAttachment(ty.id, a)} />
                                <div className="flex flex-wrap gap-1.5">
                                  <button type="button" className="btn-ghost text-xs px-2 py-1" disabled={!!busy}
                                    onClick={() => { fileFor.current = ty.id; fileRef.current?.click(); }}>
                                    <Paperclip size={12} /> {t("Attach file", "Lampirkan berkas")}
                                  </button>
                                  <button type="button" className="btn-ghost text-xs px-2 py-1" disabled={!!busy}
                                    onClick={() => { setLinkFor(linkFor === ty.id ? null : ty.id); setLink({ url: "", label: "" }); }}>
                                    <Link2 size={12} /> {t("Add link", "Tambah tautan")}
                                  </button>
                                </div>
                                {linkFor === ty.id && (
                                  <div className="flex flex-wrap gap-1.5 items-center">
                                    <input className="input py-1 text-sm flex-1 min-w-[200px]" autoFocus value={link.url}
                                      placeholder="https://drive.google.com/…" aria-label={t("Link", "Tautan")}
                                      onChange={(e) => setLink({ ...link, url: e.target.value })} />
                                    <input className="input py-1 text-sm w-40" value={link.label}
                                      placeholder={t("Label (optional)", "Label (opsional)")}
                                      onChange={(e) => setLink({ ...link, label: e.target.value })} />
                                    <button type="button" className="btn-primary text-xs px-2.5 py-1"
                                      disabled={!link.url.trim() || !!busy} onClick={() => attachLink(ty.id)}>
                                      {t("Add", "Tambah")}
                                    </button>
                                  </div>
                                )}
                              </div>
                            </div>
                          )}
                        </div>
                      );
                    })}
                    <button type="button" className="text-xs text-brand-700 hover:underline inline-flex items-center gap-1"
                      onClick={() => {
                        const ty = blankType(p.types.length + 1);
                        setOpen((o) => ({ ...o, [ty.id]: true }));
                        setPart(s.key, p.id, { types: [...p.types, ty] });
                      }}>
                      <Plus size={12} /> {t("Add type", "Tambah tipe")}
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
          <div className="px-3 py-2 border-t border-ink-100">
            <button type="button" className="btn-ghost text-sm"
              onClick={() => setStation(s.key, { parts: [...s.parts, blankPart()] })}>
              <Plus size={14} /> {t(`Add part to ${s.station || "this station"}`, `Tambah part ke ${s.station || "stasiun ini"}`)}
            </button>
          </div>
        </section>
      ))}

      {err && (
        <div className="rounded-lg bg-red-50 border border-red-100 px-3 py-2 text-sm text-red-700">{err}</div>
      )}

      <button type="button" className="btn-ghost"
        onClick={() => onChange([...value, { key: newId(), station: "", parts: [blankPart()] }])}>
        <Plus size={14} /> {t("Add station", "Tambah stasiun")}
      </button>
      {modal}
    </div>
  );
}
