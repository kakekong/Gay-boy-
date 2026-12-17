// Admin's home, the "Paperwork desk": what to ship, bill and chase, what is
// waiting on finance, and every open work order by stage. Every door, tile and
// stage column opens /paperwork/<metric> with the rows that make it up
// (backend: desk_home.py).
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { FileCheck2, FileWarning, Loader2, Truck } from "lucide-react";
import { api } from "@/api/client";
import { poll } from "@/lib/activity";
import { locale, useT } from "@/store/lang";
import { Door, Empty, Kpi, Panel, Pill, ago, rp } from "@/components/dash/DashKit";
import { AllLink } from "./FinanceDashboard";

export const WO_STAGES: Record<string, [string, string]> = {
  receiving: ["Receiving", "Penerimaan"], warehousing: ["Warehousing", "Gudang"], qc: ["QC", "QC"],
  packaging: ["Packaging", "Pengemasan"], delivery: ["Delivery", "Pengiriman"],
};
export const WO_TONE: Record<string, string> = {
  receiving: "border-t-blue-500", warehousing: "border-t-violet-500", qc: "border-t-amber-500",
  packaging: "border-t-yellow-500", delivery: "border-t-emerald-500",
};

export interface PaperDoors {
  to_ship: { n: number };
  to_invoice: { n: number; value: number };
  proof_due: { n: number; oldest_days: number | null };
  with_finance: { n: number };
}
export interface PaperKpis { work_orders: number; delivered: number; invoiced: number; invoiced_n: number }
export interface JobRow { id: string; link: string; project: string; project_id: string; customer: string | null; status: string; value: number; days: number | null; do_number?: string; delivered?: boolean }
export interface PDoRow { id: string; number: string; link: string; project: string | null; project_id: string | null; customer: string | null; courier?: string | null; days: number | null; kind?: "release" | "verify" | "invoice"; total?: number }
export interface WoRow { id: string; code: string; stage: string; link: string; project: string; project_id: string; customer: string | null; status: string; value: number; target: string | null; days: number | null }
interface Data {
  doors: PaperDoors; kpis: PaperKpis;
  board: { stage: string; n: number; rows: WoRow[] }[];
  to_ship: JobRow[]; to_invoice: JobRow[]; proof_due: PDoRow[]; with_finance: PDoRow[];
  to_ship_total: number; to_invoice_total: number; proof_due_total: number; with_finance_total: number;
}

export default function AdminDashboard({ name }: { name: string }) {
  const t = useT();
  const q = useQuery({
    queryKey: ["dashboard-admin"],
    queryFn: () => api.get("/dashboard/admin").then((r) => r.data as Data),
    refetchInterval: poll(120_000),
  });
  const d = q.data;
  const today = new Date().toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short" });
  const month = new Date().toLocaleDateString(locale(), { month: "short" });

  if (q.isLoading) return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  if (!d) return <div className="card p-6 text-sm text-red-700">{t("Couldn't load the dashboard.", "Gagal memuat dasbor.")}</div>;
  const dr = d.doors, k = d.kpis;

  return (
    <div className="space-y-5">
      <div>
        <p className="muted text-sm">{t("Good day", "Selamat datang")}, {name} · {today}</p>
        <h1 className="text-2xl font-semibold tracking-tight">{t("Paperwork desk", "Meja dokumen")}</h1>
        <p className="text-sm muted">{t("Documents to raise, send and chase, so jobs ship and get paid.",
          "Dokumen untuk dibuat, dikirim, dan ditagih, agar job terkirim dan dibayar.")}</p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
        <Door n={dr.to_ship.n} tone="amber" to="/paperwork/to-ship" label={t("Ready to ship", "Siap dikirim")}
          sub={t("QC passed · no DO yet", "Lolos QC · belum ada SJ")} />
        <Door n={dr.to_invoice.n} tone="red" to="/paperwork/to-invoice" label={t("Invoices to issue", "Invoice untuk dibuat")}
          sub={dr.to_invoice.n ? t(`Shipped, not billed · ${rp(dr.to_invoice.value)}`, `Terkirim, belum ditagih · ${rp(dr.to_invoice.value)}`) : t("Everything shipped is billed", "Semua sudah ditagih")} />
        <Door n={dr.proof_due.n} tone="amber" to="/paperwork/proof" label={t("Signed DOs not back", "SJ bertanda tangan belum kembali")}
          sub={dr.proof_due.n ? t(`Oldest sent ${ago(dr.proof_due.oldest_days, t)} ago`, `Terlama ${ago(dr.proof_due.oldest_days, t)} lalu`) : t("All proofs in", "Semua bukti masuk")} />
        <Door n={dr.with_finance.n} tone="ink" to="/paperwork/with-finance" label={t("Waiting on finance", "Menunggu keuangan")}
          sub={t("To release, verify or approve", "Untuk dirilis, diverifikasi, atau disetujui")} />
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <Kpi to="/paperwork/work-orders" label={t("Open work orders", "Work order terbuka")} value={String(k.work_orders)}
          foot={t("on the operation board", "di papan operasi")} />
        <Kpi to="/paperwork/delivered" label={t(`Delivered · ${month}`, `Terkirim · ${month}`)} value={String(k.delivered)}
          foot={t("delivery orders closed", "surat jalan selesai")} />
        <Kpi to="/paperwork/invoiced" label={t(`Invoiced · ${month}`, `Ditagih · ${month}`)} value={rp(k.invoiced)}
          foot={t(`${k.invoiced_n} invoices issued`, `${k.invoiced_n} invoice dibuat`)} />
      </div>

      <Panel title={t("Work orders by stage", "Work order per tahap")}
        sub={t("Which job is at which stage. Click a stage for its full list, or a job to open it.", "Job mana di tahap mana. Klik tahap untuk daftar lengkapnya, atau job untuk membukanya.")}
        right={<Link to="/operation" className="text-xs text-brand-700 hover:underline whitespace-nowrap">{t("Operation board", "Papan operasi")} →</Link>}>
        <div className="overflow-x-auto -mx-1 px-1">
          <div className="grid grid-cols-5 gap-3 min-w-[760px]">
            {d.board.map((col) => (
              <div key={col.stage} className={`rounded-lg border border-ink-200 border-t-4 ${WO_TONE[col.stage]} min-w-0`}>
                <Link to={`/paperwork/work-orders?stage=${col.stage}`} className="flex items-center justify-between px-3 py-2 hover:bg-ink-50">
                  <span className="text-sm font-semibold text-ink-900">{t(...WO_STAGES[col.stage])}</span>
                  <span className="text-xl font-display tabular-nums text-ink-900">{col.n}</span>
                </Link>
                <div className="border-t border-ink-100 divide-y divide-ink-100">
                  {col.rows.length === 0 && <div className="px-3 py-3 text-xs text-ink-400">{t("None", "Kosong")}</div>}
                  {col.rows.map((w) => (
                    <Link key={w.id} to={w.link} className="block px-3 py-2 hover:bg-ink-50">
                      <div className="font-mono text-xs font-semibold text-brand-700">{w.project}</div>
                      <div className="text-xs text-ink-600 truncate">{w.customer ?? "—"}</div>
                      <div className="text-[11px] text-ink-400">{ago(w.days, t)}</div>
                    </Link>
                  ))}
                  {col.n > col.rows.length && (
                    <Link to={`/paperwork/work-orders?stage=${col.stage}`} className="block px-3 py-2 text-xs text-brand-700 hover:underline">
                      +{col.n - col.rows.length} {t("more", "lagi")} →
                    </Link>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      </Panel>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Panel title={t("Ready to invoice", "Siap ditagih")} sub={t("On a delivery order, no invoice yet", "Sudah ada surat jalan, belum ada invoice")}
          right={<AllLink n={d.to_invoice_total} shown={d.to_invoice.length} to="/paperwork/to-invoice" />}>
          {d.to_invoice.length === 0 ? <Empty>{t("Everything shipped is billed.", "Semua yang terkirim sudah ditagih.")}</Empty> : (
            <div className="divide-y divide-ink-100">
              {d.to_invoice.map((r) => (
                <div key={r.id} className="flex items-center gap-2 py-2.5">
                  <FileCheck2 size={15} className="text-emerald-600 shrink-0" />
                  <div className="flex-1 min-w-0"><div className="text-sm text-ink-900 truncate">{r.customer ?? "—"}</div>
                    <div className="text-xs font-mono text-ink-500 truncate">{r.project} · {r.do_number}</div></div>
                  <span className="text-sm tabular-nums whitespace-nowrap">{rp(r.value)}</span>
                  <Link to={r.link} className="btn-primary px-2.5 py-1 text-xs">{t("Issue", "Buat")}</Link>
                </div>
              ))}
            </div>
          )}
        </Panel>

        <Panel title={t("Signed DOs to chase", "SJ bertanda tangan untuk dikejar")} sub={t("Released and sent, signed copy not uploaded", "Sudah dirilis dan dikirim, salinan belum diunggah")}
          right={<AllLink n={d.proof_due_total} shown={d.proof_due.length} to="/paperwork/proof" />}>
          {d.proof_due.length === 0 ? <Empty>{t("Every signed copy is back.", "Semua salinan sudah kembali.")}</Empty> : (
            <div className="divide-y divide-ink-100">
              {d.proof_due.map((r) => (
                <Link key={r.id} to={r.link} className="flex items-center gap-2 py-2.5 hover:text-brand-700">
                  <FileWarning size={15} className="text-amber-600 shrink-0" />
                  <div className="flex-1 min-w-0"><div className="text-sm text-ink-900 truncate">{r.customer ?? "—"}</div>
                    <div className="text-xs font-mono text-ink-500">{r.number}</div></div>
                  <Pill tone={(r.days ?? 0) > 14 ? "red" : "amber"}>{ago(r.days, t)}</Pill>
                </Link>
              ))}
            </div>
          )}
        </Panel>

        <Panel title={t("Ready to ship", "Siap dikirim")} sub={t("QC passed: raise the delivery order", "Lolos QC: buat surat jalan")}
          right={<AllLink n={d.to_ship_total} shown={d.to_ship.length} to="/paperwork/to-ship" />}>
          {d.to_ship.length === 0 ? <Empty>{t("Nothing waiting to ship.", "Tidak ada yang menunggu dikirim.")}</Empty> : (
            <div className="divide-y divide-ink-100">
              {d.to_ship.map((r) => (
                <Link key={r.id} to={r.link} className="flex items-center gap-2 py-2.5 hover:text-brand-700">
                  <Truck size={15} className="text-brand-600 shrink-0" />
                  <div className="flex-1 min-w-0"><div className="text-sm text-ink-900 truncate">{r.customer ?? "—"}</div>
                    <div className="text-xs font-mono text-ink-500">{r.project}</div></div>
                  <Pill tone={(r.days ?? 0) >= 2 ? "amber" : "ink"}>{ago(r.days, t)}</Pill>
                </Link>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
