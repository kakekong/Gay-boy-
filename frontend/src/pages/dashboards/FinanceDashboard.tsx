// Finance's home, the "Money desk": what waits for finance's sign-off, cash
// held, money owed to us and by us. Every door, tile and bar opens
// /money/<metric> with the rows that make it up (backend: desk_home.py).
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "@/api/client";
import { poll } from "@/lib/activity";
import { locale, useT } from "@/store/lang";
import { Door, Empty, Kpi, Panel, Pill, ago, rp } from "@/components/dash/DashKit";

export const AGING = ["current", "1-30", "31-60", "61-90", "90+"] as const;
export const AGING_COLOR: Record<string, string> = {
  current: "#6e97c2", "1-30": "#2a5992", "31-60": "#f5894a", "61-90": "#da5817", "90+": "#b91c1c",
};
export const agingLabel = (b: string, t: (en: string, id: string) => string) =>
  b === "current" ? t("Not due", "Belum jatuh tempo") : `${b} ${t("days", "hari")}`;

export interface MoneyDoors {
  to_approve: { n: number; value: number };
  to_release: { n: number };
  to_verify: { n: number };
  dp: { n: number; value: number };
  commission: { n: number; value: number; approved: number };
  faktur: { n: number };
}
export interface MoneyKpis {
  cash: number; cash_accounts: number;
  receivables: number; receivables_n: number;
  overdue: number; overdue_n: number;
  collected: number; collected_n: number; collected_prev: number;
  payables: number; payables_n: number;
}
export interface InvRow {
  id: string; number: string; link: string; customer: string | null; rep: string | null; project: string | null;
  type: string; status: string; issue_date: string | null; due_date: string | null; total: number; paid: number;
  outstanding?: number; days_overdue?: number; bucket?: string; days?: number | null;
}
export interface DoRow { id: string; number: string; link: string; project: string; project_id: string; customer: string | null; items?: number; courier?: string | null; days: number | null }
export interface PayableRow { id: string; number: string; link: string; supplier: string | null; outstanding: number; status: string; received_at: string | null; supplier_invoices: number }
interface Data {
  aging: Record<string, number>;
  doors: MoneyDoors; kpis: MoneyKpis;
  to_approve: InvRow[]; overdue: InvRow[]; payables: PayableRow[]; to_release: DoRow[]; to_verify: DoRow[];
  to_approve_total: number; overdue_total: number; payables_total: number; to_release_total: number; to_verify_total: number;
}

/** "All 17 →" when a panel shows only the first rows of its list. */
export function AllLink({ n, shown, to }: { n: number; shown: number; to: string }) {
  const t = useT();
  if (n <= shown) return null;
  return <Link to={to} className="text-xs text-brand-700 hover:underline whitespace-nowrap">{t(`All ${n}`, `Semua ${n}`)} →</Link>;
}

export function collectedDelta(k: MoneyKpis, t: (en: string, id: string) => string) {
  if (!k.collected_prev) return null;
  const d = k.collected - k.collected_prev;
  return { delta: `${rp(Math.abs(d))} ${t("vs last month", "vs bulan lalu")}`, good: d >= 0 };
}

export default function FinanceDashboard({ name }: { name: string }) {
  const t = useT();
  const nav = useNavigate();
  const q = useQuery({
    queryKey: ["dashboard-finance"],
    queryFn: () => api.get("/dashboard/finance").then((r) => r.data as Data),
    refetchInterval: poll(120_000),
  });
  const d = q.data;
  const today = new Date().toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short" });
  const month = new Date().toLocaleDateString(locale(), { month: "short" });

  if (q.isLoading) return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  if (!d) return <div className="card p-6 text-sm text-red-700">{t("Couldn't load the dashboard.", "Gagal memuat dasbor.")}</div>;
  const dr = d.doors, k = d.kpis;
  const cd = collectedDelta(k, t);
  const aging = AGING.map((b) => ({ b, v: d.aging[b] ?? 0 }));

  return (
    <div className="space-y-5">
      <div>
        <p className="muted text-sm">{t("Good day", "Selamat datang")}, {name} · {today}</p>
        <h1 className="text-2xl font-semibold tracking-tight">{t("Money desk", "Meja keuangan")}</h1>
        <p className="text-sm muted">{t("What's waiting for your sign-off, cash held, and money owed both ways.",
          "Yang menunggu persetujuan Anda, kas, dan piutang serta utang.")}</p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3">
        <Door n={dr.to_approve.n} tone="red" to="/money/to-approve" label={t("Invoices to approve", "Invoice untuk disetujui")}
          sub={dr.to_approve.n ? t(`Issued by admin · ${rp(dr.to_approve.value)}`, `Dibuat admin · ${rp(dr.to_approve.value)}`) : t("Nothing waiting", "Tidak ada")} />
        <Door n={dr.to_release.n} tone="amber" to="/money/to-release" label={t("Delivery orders to release", "Surat jalan untuk dirilis")}
          sub={t("Nothing prints until you release it", "Belum bisa dicetak sebelum dirilis")} />
        <Door n={dr.to_verify.n} tone="amber" to="/money/to-verify" label={t("Delivery proofs to verify", "Bukti kirim untuk diverifikasi")}
          sub={t("Signed copy uploaded by admin", "Salinan bertanda tangan dari admin")} />
        <Door n={dr.dp.n} tone="brand" to="/money/dp" label={t("Down-payment POs", "PO uang muka")}
          sub={dr.dp.n ? t(`Approve or confirm the deposit · ${rp(dr.dp.value)}`, `Setujui atau konfirmasi DP · ${rp(dr.dp.value)}`) : t("Nothing waiting", "Tidak ada")} />
        <Door n={dr.commission.n} tone="brand" to="/money/commission" label={t("Commission claims", "Klaim komisi")}
          sub={dr.commission.n ? t(`${dr.commission.approved} approved, to pay · ${rp(dr.commission.value)}`, `${dr.commission.approved} disetujui, untuk dibayar · ${rp(dr.commission.value)}`) : t("Nothing waiting", "Tidak ada")} />
        <Door n={dr.faktur.n} tone="red" to="/money/faktur" label={t("Faktur pajak to enter", "Faktur pajak untuk diisi")}
          sub={t("Approved invoices without the number", "Invoice disetujui tanpa nomor")} />
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <Kpi to="/money/cash" label={t("Cash & bank", "Kas & bank")} value={rp(k.cash)}
          foot={t(`${k.cash_accounts} accounts, now`, `${k.cash_accounts} akun, saat ini`)} />
        <Kpi to="/money/receivables" label={t("Receivables", "Piutang")} value={rp(k.receivables)}
          foot={t(`${k.receivables_n} open invoices`, `${k.receivables_n} invoice terbuka`)} />
        <Kpi to="/money/overdue" label={t("Overdue > 30 days", "Lewat > 30 hari")} value={rp(k.overdue)}
          foot={t(`${k.overdue_n} invoices`, `${k.overdue_n} invoice`)} />
        <Kpi to="/money/collected" label={t(`Collected · ${month}`, `Diterima · ${month}`)} value={rp(k.collected)}
          delta={cd?.delta} deltaGood={cd?.good} foot={cd ? undefined : t(`${k.collected_n} payments`, `${k.collected_n} pembayaran`)} />
        <Kpi to="/money/payables" label={t("Owed to suppliers", "Utang ke supplier")} value={rp(k.payables)}
          foot={t(`${k.payables_n} supplier POs`, `${k.payables_n} PO supplier`)} />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Panel className="xl:col-span-2" title={t("Invoices to approve", "Invoice untuk disetujui")}
          sub={t("Issued by admin, waiting for you · oldest first", "Dibuat admin, menunggu Anda · terlama dulu")}
          right={<AllLink n={d.to_approve_total} shown={d.to_approve.length} to="/money/to-approve" />}>
          {d.to_approve.length === 0 ? <Empty>{t("No invoices waiting. All signed.", "Tidak ada invoice menunggu.")}</Empty> : (
            <div className="divide-y divide-ink-100">
              {d.to_approve.map((r) => (
                <div key={r.id} className="flex items-center gap-3 py-2.5 flex-wrap">
                  <div className="min-w-0 flex-1 basis-full sm:basis-0">
                    <div className="text-sm text-ink-900 truncate">{r.customer ?? "—"}</div>
                    <div className="text-xs font-mono text-ink-500">{r.number}{r.project ? ` · ${r.project}` : ""}</div>
                  </div>
                  <span className="text-sm tabular-nums whitespace-nowrap ml-auto sm:ml-0">{rp(r.total)}</span>
                  <Pill tone={(r.days ?? 0) >= 2 ? "red" : "ink"}>{ago(r.days, t)}</Pill>
                  <Link to={r.link} className="btn-primary px-2.5 py-1 text-xs">{t("Review", "Periksa")}</Link>
                </div>
              ))}
            </div>
          )}
        </Panel>

        <Panel title={t("Receivables by age", "Piutang menurut umur")} sub={t("Click a bar for its invoices", "Klik batang untuk invoicenya")}
          right={<Link to="/money/receivables" className="text-xs text-brand-700 hover:underline whitespace-nowrap">{rp(k.receivables)} →</Link>}>
          <div className="h-44">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={aging} margin={{ top: 6, right: 4, left: 4, bottom: 0 }}>
                <XAxis dataKey="b" tickFormatter={(b) => b === "current" ? t("Not due", "Belum") : b}
                  tick={{ fontSize: 11, fill: "#6e6e6e" }} axisLine={false} tickLine={false} />
                <YAxis hide />
                <Tooltip cursor={{ fill: "#f1f1ef" }} formatter={(v: number) => rp(v)} labelFormatter={(b: string) => agingLabel(b, t)} />
                <Bar dataKey="v" radius={[3, 3, 0, 0]} isAnimationActive={false} cursor="pointer"
                  onClick={(e: any) => nav(`/money/receivables?age=${encodeURIComponent(e.b)}`)}>
                  {aging.map((a) => <Cell key={a.b} fill={AGING_COLOR[a.b]} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="mt-2 divide-y divide-ink-100 text-sm">
            {aging.map((a) => (
              <Link key={a.b} to={`/money/receivables?age=${encodeURIComponent(a.b)}`} className="flex items-center gap-2 py-1.5 hover:text-brand-700">
                <i className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: AGING_COLOR[a.b] }} />
                <span className="flex-1">{agingLabel(a.b, t)}</span>
                <span className="tabular-nums">{rp(a.v)}</span>
              </Link>
            ))}
          </div>
        </Panel>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <Panel title={t("Chase list", "Daftar tagih")} sub={t("Overdue more than 30 days, biggest first", "Lewat lebih dari 30 hari, terbesar dulu")}
          right={<AllLink n={d.overdue_total} shown={d.overdue.length} to="/money/overdue" />}>
          {d.overdue.length === 0 ? <Empty>{t("Nothing more than 30 days late.", "Tidak ada yang lewat 30 hari.")}</Empty> : (
            <div className="divide-y divide-ink-100">
              {d.overdue.map((r) => (
                <Link key={r.id} to={r.link} className="flex items-center gap-3 py-2.5 hover:text-brand-700">
                  <div className="min-w-0 flex-1">
                    <div className="text-sm text-ink-900 truncate">{r.customer ?? "—"}</div>
                    <div className="text-xs text-ink-500 truncate"><span className="font-mono">{r.number}</span>{r.rep ? ` · ${t("sales", "sales")} ${r.rep}` : ""}</div>
                  </div>
                  <span className="text-sm tabular-nums whitespace-nowrap">{rp(r.outstanding)}</span>
                  <Pill tone="red">{r.days_overdue} {t("d late", "hr telat")}</Pill>
                </Link>
              ))}
            </div>
          )}
        </Panel>

        <Panel title={t("Owed to suppliers", "Utang ke supplier")} sub={t("Goods received, not fully paid · biggest first", "Barang diterima, belum lunas · terbesar dulu")}
          right={<AllLink n={d.payables_total} shown={d.payables.length} to="/money/payables" />}>
          {d.payables.length === 0 ? <Empty>{t("Nothing owed to suppliers.", "Tidak ada utang ke supplier.")}</Empty> : (
            <div className="divide-y divide-ink-100">
              {d.payables.map((r) => (
                <Link key={r.id} to={r.link} className="flex items-center gap-3 py-2.5 hover:text-brand-700">
                  <div className="min-w-0 flex-1">
                    <div className="text-sm text-ink-900 truncate">{r.supplier ?? "—"}</div>
                    <div className="text-xs font-mono text-ink-500">{r.number}</div>
                  </div>
                  <span className="text-sm tabular-nums whitespace-nowrap">{rp(r.outstanding)}</span>
                  <Pill tone={r.status === "partial" ? "amber" : "ink"}>{r.status === "partial" ? t("part paid", "sebagian") : t("unpaid", "belum bayar")}</Pill>
                </Link>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
