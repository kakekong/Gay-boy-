// Shared pieces of the salesperson's home ("My day") and its list pages:
// the data shape, a follow-up row with WhatsApp / Call / Done, and the words
// for each reason a customer is on today's list.
import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, MessageCircle, Phone, X } from "lucide-react";
import { api } from "@/api/client";
import { useAuthStore } from "@/store/auth";
import { locale, useT } from "@/store/lang";
import { Pill, rp, type Tone } from "@/components/dash/DashKit";

export type Reason =
  | { kind: "going_cold"; level: Lv; days: number; n: number; value: number; quotes: string[] }
  | { kind: "reminder"; level: Lv; days: number; message: string | null; reminder_id: string }
  | { kind: "ready_to_quote"; level: Lv; days: number; number: string; request_id: string }
  | { kind: "invoice"; level: Lv; days: number; number: string; due: string; left: number; in_days: number };
type Lv = "red" | "amber" | "brand" | "ink";
export interface Followup {
  customer_id: string; customer: string; pic: string | null; phone: string | null; whatsapp: string | null;
  reasons: Reason[]; level: Lv; days: number; link: string;
}
export interface Quote { id: string; number: string; customer: string; total: number; days: number; link: string }
export interface SalesHome {
  as_of: string; person: { id: string; name: string };
  line: { won_mtd: number; target: number | null; target_pct: number | null; pipeline: number; open_quotes: number;
    win_rate: number | null; going_cold: number; going_cold_value: number; cold: number };
  target: { won: number; target: number | null; pct: number | null; gap: number; gap_quote: Quote | null; days_left: number };
  followups: Followup[]; done_today: number;
  stages: { requests: { n: number; ready: number }; drafts: { n: number; value: number }; awaiting: { n: number; value: number };
    with_customer: { n: number; value: number; going_cold: number }; won: { n: number; value: number } };
  requests: { id: string; number: string; customer: string; status: string; state: string; lines: number; days: number | null; link: string }[];
  drafts: Quote[]; awaiting: Quote[]; with_customer: Quote[]; going_cold: Quote[];
  won: { id: string; code: string; customer: string | null; value: number; date: string; status: string; link: string }[];
  going_cold_value: number; cold: number;
  jobs: { id: string; code: string; customer: string; status: string; progress: number; promised: string | null;
    late_days: number | null; supplier_late: boolean; value: number; link: string }[];
  commission: { claimable: number; claimable_jobs: number; pending: number; pending_claims: number; approved: number; approved_claims: number };
  replacements: { id: string; part: string; station: string; customer: string; customer_id: string; life: string;
    last_change: string; due: string; days_to_due: number; link: string }[];
  note: null
    | { kind: "gap_quote_cold"; customer: string; n: number; value: number; days: number; quote: string; quote_value: number; link: string }
    | { kind: "gap_quote"; customer: string; quote: string; quote_value: number; link: string }
    | { kind: "priced_no_quote"; customer: string; number: string; days: number; link: string }
    | { kind: "quiet_repeat"; customer: string; orders: number; days: number; link: string };
}

export const TONE: Record<Lv, Tone> = { red: "red", amber: "amber", brand: "brand", ink: "ink" };

export function shortDate(s: string) {
  return new Date(s + (s.length === 10 ? "T00:00:00" : "")).toLocaleDateString(locale(), { day: "numeric", month: "short" });
}

/** What the row says, and the label beside it. */
export function useReasonText() {
  const t = useT();
  return (r: Reason): { what: string; when: string } => {
    switch (r.kind) {
      case "going_cold":
        return { what: t(`${r.n} ${r.n === 1 ? "quote" : "quotes"} going cold · ${rp(r.value)}`, `${r.n} penawaran mendingin · ${rp(r.value)}`),
                 when: t(`${r.days} days silent`, `${r.days} hari tanpa kontak`) };
      case "reminder":
        return { what: r.message || t("Your follow-up reminder", "Pengingat tindak lanjut Anda"),
                 when: r.days ? t(`${r.days} d overdue`, `telat ${r.days} hari`) : t("Due today", "Hari ini") };
      case "ready_to_quote":
        return { what: t(`Price request ${r.number} is priced · ready to quote`, `Permintaan harga ${r.number} sudah ada harga · siap ditawarkan`),
                 when: t("Ready", "Siap") };
      case "invoice":
        return { what: t(`Invoice ${r.number} due ${shortDate(r.due)} · ${rp(r.left)} unpaid`, `Faktur ${r.number} jatuh tempo ${shortDate(r.due)} · ${rp(r.left)} belum dibayar`),
                 when: r.in_days < 0 ? t(`Overdue ${-r.in_days} d`, `Telat ${-r.in_days} hari`)
                   : r.in_days === 0 ? t("Due today", "Hari ini") : t(`In ${r.in_days} days`, `${r.in_days} hari lagi`) };
    }
  };
}

/** Indonesian numbers for wa.me: digits only, 08… → 628…. */
function waNumber(raw: string | null): string | null {
  if (!raw) return null;
  let d = raw.replace(/\D/g, "");
  if (!d) return null;
  if (d.startsWith("0")) d = "62" + d.slice(1);
  else if (d.startsWith("8")) d = "62" + d;
  return d;
}

function waMessage(f: Followup, me: string): string {
  const hello = `Halo ${f.pic || "Bapak/Ibu"}, saya ${me} dari Transmisi.`;
  const r = f.reasons[0];
  const body = r.kind === "going_cold" ? `Menindaklanjuti penawaran kami ${r.quotes.join(", ")}. Apakah ada yang bisa kami bantu?`
    : r.kind === "invoice" ? `Mengingatkan faktur ${r.number} yang jatuh tempo ${shortDate(r.due)}. Terima kasih.`
    : r.kind === "ready_to_quote" ? "Penawaran untuk permintaan Bapak/Ibu sudah kami siapkan dan segera kami kirim."
    : "Menindaklanjuti pembicaraan kita sebelumnya.";
  return `${hello} ${body}`;
}

const OUTCOMES: { key: string; type: string; en: string; id: string; note?: string }[] = [
  { key: "called", type: "call", en: "Called", id: "Telepon" },
  { key: "whatsapp", type: "whatsapp_out", en: "WhatsApp", id: "WhatsApp" },
  { key: "visited", type: "follow_up", en: "Visited", id: "Kunjungan", note: "Visit" },
  { key: "email", type: "email", en: "Email", id: "Email" },
  { key: "no_answer", type: "call", en: "No answer", id: "Tidak diangkat", note: "No answer" },
];

/** One customer on today's list, with the three buttons. */
export function FollowupRow({ f }: { f: Followup }) {
  const t = useT();
  const text = useReasonText();
  const me = useAuthStore((s) => s.user?.full_name?.split(" ")[0] ?? "");
  const [open, setOpen] = useState(false);
  const first = f.reasons[0];
  const { what, when } = text(first);
  const wa = waNumber(f.whatsapp);
  const tel = f.phone?.replace(/[^\d+]/g, "");
  const more = f.reasons.slice(1).map((r) => text(r).what);
  return (
    <div className="py-2.5">
      <div className="flex items-center gap-2 sm:gap-3 flex-wrap sm:flex-nowrap">
        <Link to={f.link} className="min-w-0 flex-1 basis-full sm:basis-0 group">
          <div className="text-sm font-medium text-ink-900 group-hover:text-brand-700">{f.customer}</div>
          <div className="text-xs text-ink-500 truncate">{what}</div>
          {more.length > 0 && <div className="text-[11px] text-ink-400 truncate">+ {more.join(" · ")}</div>}
        </Link>
        <Pill tone={TONE[first.level]}>{when}</Pill>
        <div className="flex items-center gap-1.5 ml-auto sm:ml-0">
          <a href={wa ? `https://wa.me/${wa}?text=${encodeURIComponent(waMessage(f, me))}` : undefined} target="_blank" rel="noreferrer"
            aria-label={t("WhatsApp", "WhatsApp")} title={wa ? t("Open WhatsApp", "Buka WhatsApp") : t("No WhatsApp number on the customer", "Pelanggan belum punya nomor WhatsApp")}
            className={`h-9 w-9 grid place-items-center rounded-md border border-ink-200 ${wa ? "text-emerald-700 hover:bg-emerald-50" : "text-ink-300 pointer-events-none"}`}>
            <MessageCircle size={16} />
          </a>
          <a href={tel ? `tel:${tel}` : undefined} aria-label={t("Call", "Telepon")}
            title={tel ? `${t("Call", "Telepon")} ${f.phone}` : t("No phone number on the customer", "Pelanggan belum punya nomor telepon")}
            className={`h-9 w-9 grid place-items-center rounded-md border border-ink-200 ${tel ? "text-brand-700 hover:bg-brand-50" : "text-ink-300 pointer-events-none"}`}>
            <Phone size={16} />
          </a>
          <button type="button" onClick={() => setOpen(true)}
            className="h-9 px-2.5 rounded-md border border-ink-200 text-xs font-medium text-ink-700 inline-flex items-center gap-1 hover:bg-ink-50">
            <Check size={14} /> {t("Done", "Selesai")}
          </button>
        </div>
      </div>
      {open && <DoneDialog f={f} onClose={() => setOpen(false)} />}
    </div>
  );
}

function DoneDialog({ f, onClose }: { f: Followup; onClose: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const [pick, setPick] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const save = useMutation({
    mutationFn: () => {
      const o = OUTCOMES.find((x) => x.key === pick)!;
      const notes = [o.note, note.trim()].filter(Boolean).join(": ") || null;
      return api.post(`/customers/${f.customer_id}/activities`, {
        type: o.type, direction: "outbound", notes, meta: { source: "my_day", outcome: o.key },
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sales-home"] });
      onClose();
    },
  });
  return (
    <div className="fixed inset-0 z-50 bg-black/40 grid place-items-center p-4" role="dialog" aria-modal="true"
      aria-label={t(`Log contact with ${f.customer}`, `Catat kontak dengan ${f.customer}`)} onClick={onClose}>
      <div className="card w-full max-w-md p-5 space-y-4" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="font-semibold text-ink-900">{t("What did you do?", "Apa yang Anda lakukan?")}</div>
            <div className="text-sm text-ink-500">{f.customer}</div>
          </div>
          <button type="button" onClick={onClose} aria-label={t("Close", "Tutup")} className="text-ink-400 hover:text-ink-700"><X size={18} /></button>
        </div>
        <div className="flex flex-wrap gap-2">
          {OUTCOMES.map((o) => (
            <button key={o.key} type="button" onClick={() => setPick(o.key)}
              className={`chip border px-3 py-1.5 text-sm ${pick === o.key ? "bg-brand-600 text-white border-brand-600" : "bg-white text-ink-700 border-ink-200 hover:border-ink-400"}`}>
              {t(o.en, o.id)}
            </button>
          ))}
        </div>
        <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} className="input w-full"
          placeholder={t("Note (optional): what was agreed, next step…", "Catatan (opsional): apa yang disepakati, langkah berikutnya…")} />
        <p className="text-xs text-ink-500">{t("This logs the contact on the customer: their quotes stop going cold, and today’s follow-up reminders for them close.",
          "Ini mencatat kontak di pelanggan: penawarannya berhenti mendingin, dan pengingat tindak lanjut hari ini untuk mereka ditutup.")}</p>
        {save.isError && <p className="text-sm text-red-700">{t("Couldn't save. Try again.", "Gagal menyimpan. Coba lagi.")}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-ghost" onClick={onClose}>{t("Cancel", "Batal")}</button>
          <button type="button" className="btn-primary inline-flex items-center gap-1.5" disabled={!pick || save.isPending} onClick={() => save.mutate()}>
            {save.isPending && <Loader2 size={14} className="animate-spin" />} {t("Save", "Simpan")}
          </button>
        </div>
      </div>
    </div>
  );
}

/** The one-sentence note at the bottom of the page. */
export function useNoteText() {
  const t = useT();
  return (n: NonNullable<SalesHome["note"]>): string => {
    switch (n.kind) {
      case "gap_quote_cold":
        return t(`${n.customer} has ${n.n} ${n.n === 1 ? "quote" : "quotes"} worth ${rp(n.value)} and no contact for ${n.days} days. Closing ${n.quote} (${rp(n.quote_value)}) alone reaches your target this month.`,
          `${n.customer} punya ${n.n} penawaran senilai ${rp(n.value)} dan tanpa kontak ${n.days} hari. Closing ${n.quote} (${rp(n.quote_value)}) saja sudah mencapai target bulan ini.`);
      case "gap_quote":
        return t(`Closing ${n.quote} for ${n.customer} (${rp(n.quote_value)}) alone reaches your target this month.`,
          `Closing ${n.quote} untuk ${n.customer} (${rp(n.quote_value)}) saja sudah mencapai target bulan ini.`);
      case "priced_no_quote":
        return t(`Your price request ${n.number} for ${n.customer} was priced ${n.days} days ago and still has no quotation.`,
          `Permintaan harga ${n.number} untuk ${n.customer} sudah ada harganya ${n.days} hari lalu dan belum dibuat penawarannya.`);
      case "quiet_repeat":
        return t(`${n.customer} ordered ${n.orders} times in the last year, but there’s been no contact for ${n.days} days.`,
          `${n.customer} memesan ${n.orders} kali setahun terakhir, tapi sudah ${n.days} hari tanpa kontak.`);
    }
  };
}
