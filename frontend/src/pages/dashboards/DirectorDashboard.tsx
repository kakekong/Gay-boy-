import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Loader2 } from "lucide-react";
import {
  Bar as RBar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api } from "@/api/client";
import { poll } from "@/lib/activity";
import { locale, useT } from "@/store/lang";
import { Door, Empty, Kpi, Meter, Note, Panel, Pill, ago, rp } from "@/components/dash/DashKit";

interface Data {
  doors: {
    quotes_to_approve: { n: number; oldest_days: number | null };
    prices_to_set: { n: number; oldest_days: number | null };
    other_approvals: { n: number; kinds: string[] };
    projects_at_risk: { n: number; late: number };
  };
  kpis: {
    won_month: number; target_month: number; target_pct: number | null; days_left: number;
    won_spark: number[]; pipeline: number; pipeline_quotes: number;
    win_rate: number | null; win_rate_prev: number | null; decided: number;
    cash_mtd: number; cash_prev_same_days: number; overdue: number; overdue_customers: number;
  };
  won_vs_target: { period: string; won: number; target: number }[];
  waiting: { kind: string; label: string; what: string; total: number | null; days: number | null; link: string }[];
  waiting_total: number;
  team: {
    id: string; name: string; won_mtd: number; target: number | null; target_pct: number | null;
    pipeline: number; open_quotes: number; win_rate: number | null;
    going_cold: number; going_cold_value: number; cold: number;
  }[];
  at_risk: { id: string; code: string; customer: string | null; status: string; level: string; why: string }[];
  notes: ({ kind: "cold_rep"; id: string; name: string; n: number; cold: number; value: number }
    | { kind: "overdue"; value: number; customers: number; top: string | null; top_value: number })[];
}

const KIND: Record<string, [string, string]> = {
  customer: ["stage move", "pindah tahap"], followup: ["follow-up", "tindak lanjut"],
  customer_po: ["customer PO", "PO pelanggan"], purchase_request: ["purchase request", "permintaan pembelian"],
  supplier_po: ["supplier PO", "PO supplier"], delivery_order: ["DO release", "rilis SJ"],
  project: ["shipping", "pengiriman"], inventory_item: ["new stock items", "barang stok baru"],
  quotation_won: ["mark won", "tandai menang"], price_request_revision: ["price request revision", "revisi permintaan harga"],
};

function monthLabel(period: string): string {
  const [y, m] = period.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString(locale(), { month: "short" });
}

export default function DirectorDashboard({ name }: { name: string }) {
  const t = useT();
  const nav = useNavigate();
  const q = useQuery({
    queryKey: ["dashboard-director"],
    queryFn: () => api.get("/dashboard/director").then((r) => r.data as Data),
    refetchInterval: poll(120_000),
  });
  const d = q.data;
  const today = new Date().toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short" });

  if (q.isLoading) {
    return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  }
  if (!d) {
    return <div className="card p-6 text-sm text-red-700">{t("Couldn't load the dashboard.", "Gagal memuat dasbor.")}</div>;
  }
  const k = d.kpis;
  const cashDelta = k.cash_mtd - k.cash_prev_same_days;
  const rateDelta = k.win_rate != null && k.win_rate_prev != null ? k.win_rate - k.win_rate_prev : null;
  const ytdWon = d.won_vs_target.reduce((s, r) => s + r.won, 0);
  const ytdTarget = d.won_vs_target.reduce((s, r) => s + r.target, 0);

  return (
    <div className="space-y-5">
      <div className="flex items-end justify-between gap-4 flex-wrap">
        <div>
          <p className="muted text-sm">{t("Good day", "Selamat datang")}, {name} · {today}</p>
          <h1 className="text-2xl font-semibold tracking-tight">{t("Company cockpit", "Kokpit perusahaan")}</h1>
          <p className="text-sm muted">{t("What needs your decision, and how the month is going.",
            "Yang menunggu keputusan Anda, dan bagaimana bulan ini berjalan.")}</p>
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
        <Door n={d.doors.quotes_to_approve.n} tone="red" to="/approvals"
          label={t("Quotations to approve", "Penawaran untuk disetujui")}
          sub={d.doors.quotes_to_approve.n ? t(`Oldest waiting ${ago(d.doors.quotes_to_approve.oldest_days, t)}`,
            `Terlama menunggu ${ago(d.doors.quotes_to_approve.oldest_days, t)}`) : t("Nothing waiting", "Tidak ada")} />
        <Door n={d.doors.prices_to_set.n} tone="amber" to="/price-requests"
          label={t("Sell prices to set", "Harga jual untuk ditetapkan")}
          sub={t("Price requests costed by purchasing", "Permintaan harga sudah dihitung purchasing")} />
        <Door n={d.doors.other_approvals.n} tone="brand" to="/approvals"
          label={t("Other approvals", "Persetujuan lain")}
          sub={d.doors.other_approvals.kinds.map((x) => t(KIND[x]?.[0] ?? x, KIND[x]?.[1] ?? x)).join(" · ")
            || t("Nothing waiting", "Tidak ada")} />
        <Door n={d.doors.projects_at_risk.n} tone="red" to="/cockpit/at-risk"
          label={t("Projects at risk", "Proyek berisiko")}
          sub={d.doors.projects_at_risk.n ? t(`${d.doors.projects_at_risk.late} already late`,
            `${d.doors.projects_at_risk.late} sudah terlambat`) : t("All on schedule", "Semua sesuai jadwal")} />
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-3">
        <Kpi to="/cockpit/won" label={t("Won this month", "Menang bulan ini")} value={rp(k.won_month)} spark={k.won_spark}
          delta={k.target_pct != null ? t(`${k.target_pct}% of target`, `${k.target_pct}% target`) : null}
          deltaGood={(k.target_pct ?? 0) >= 70}
          foot={k.target_month ? t(`${k.days_left} days left`, `sisa ${k.days_left} hari`) : t("No targets set", "Belum ada target")} />
        <Kpi to="/cockpit/pipeline" label={t("Open pipeline", "Pipeline terbuka")} value={rp(k.pipeline)}
          foot={t(`${k.pipeline_quotes} quotes with customers`, `${k.pipeline_quotes} penawaran di pelanggan`)} />
        <Kpi to="/cockpit/win-rate" label={t("Win rate · 90 days", "Rasio menang · 90 hari")} value={k.win_rate != null ? `${k.win_rate}%` : "—"}
          delta={rateDelta != null && rateDelta !== 0 ? `${Math.abs(rateDelta)} pts` : null} deltaGood={(rateDelta ?? 0) > 0}
          foot={t(`${k.decided} decided`, `${k.decided} diputuskan`)} />
        <Kpi to="/cockpit/cash" label={t("Cash collected", "Kas masuk")} value={rp(k.cash_mtd)}
          delta={cashDelta ? rp(Math.abs(cashDelta)) : null} deltaGood={cashDelta > 0}
          foot={t("vs this point last month", "vs titik sama bulan lalu")} />
        <Kpi to="/cockpit/overdue" label={t("Overdue > 30 days", "Telat > 30 hari")} value={rp(k.overdue)}
          foot={t(`${k.overdue_customers} customers`, `${k.overdue_customers} pelanggan`)} />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Panel className="xl:col-span-2" title={t("Won vs target", "Menang vs target")}
          sub={t("Job value by month · last 6 months · click a month for its jobs", "Nilai job per bulan · 6 bulan terakhir · klik bulan untuk lihat job")}
          right={ytdTarget ? <Pill tone={ytdWon >= ytdTarget ? "emerald" : "amber"}>{rp(ytdWon)} · {Math.round(100 * ytdWon / ytdTarget)}%</Pill>
            : <Pill>{rp(ytdWon)}</Pill>}>
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={d.won_vs_target.map((r) => ({ ...r, m: monthLabel(r.period) }))}
                margin={{ top: 8, right: 8, left: 4, bottom: 0 }}>
                <CartesianGrid stroke="#8c8c8833" vertical={false} />
                <XAxis dataKey="m" tick={{ fontSize: 12, fill: "#8c8c88" }} axisLine={false} tickLine={false} />
                <YAxis tickFormatter={(v) => rp(v).replace("Rp ", "")} tick={{ fontSize: 11, fill: "#8c8c88" }}
                  axisLine={false} tickLine={false} width={56} />
                <Tooltip formatter={(v: number) => rp(v)} />
                <RBar dataKey="won" name={t("Won", "Menang")} fill="#2a5992" radius={[3, 3, 0, 0]} barSize={30} isAnimationActive={false}
                  cursor="pointer" onClick={(b: any) => b?.period && nav(`/cockpit/won?period=${b.period}`)} />
                <Line dataKey="target" name={t("Target", "Target")} stroke="#f36c21" strokeWidth={2}
                  strokeDasharray="5 4" dot={false} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <div className="flex gap-4 text-xs muted mt-1">
            <span className="inline-flex items-center gap-1.5"><i className="inline-block h-2.5 w-2.5 rounded-sm bg-brand-500" /> {t("Won", "Menang")}</span>
            <span className="inline-flex items-center gap-1.5"><i className="inline-block h-0.5 w-4 bg-accent-500" /> {t("Target (sum of reps' targets)", "Target (jumlah target sales)")}</span>
          </div>
        </Panel>

        <Panel title={t("Waiting on you", "Menunggu Anda")}
          sub={t("Oldest first", "Terlama dulu")}
          right={d.waiting_total > d.waiting.length ? <Link to="/approvals" className="text-xs text-brand-700 hover:underline">{t(`All ${d.waiting_total}`, `Semua ${d.waiting_total}`)}</Link> : undefined}>
          {d.waiting.length === 0 ? <Empty>{t("Nothing is waiting for you.", "Tidak ada yang menunggu Anda.")}</Empty> : (
            <div className="divide-y divide-ink-100 -mx-1">
              {d.waiting.map((w, i) => (
                <Link key={i} to={w.link} className="flex items-center gap-2 px-1 py-2.5 hover:bg-ink-50 rounded">
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-medium text-ink-900 truncate font-mono">{w.label}</div>
                    <div className="text-xs text-ink-500 truncate">{w.what}{w.total ? ` · ${rp(w.total)}` : ""}</div>
                  </div>
                  <Pill tone={(w.days ?? 0) >= 3 ? "red" : (w.days ?? 0) >= 1 ? "amber" : "ink"}>{ago(w.days, t)}</Pill>
                </Link>
              ))}
            </div>
          )}
        </Panel>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Panel className="xl:col-span-2" title={t("Sales team", "Tim sales")}
          sub={t("This month · deals count for the customer's salesperson · click a name or figure", "Bulan ini · deal dihitung untuk sales pemilik pelanggan · klik nama atau angka")}>
          {d.team.length === 0 ? <Empty>{t("No active salespeople.", "Tidak ada sales aktif.")}</Empty> : (
            <div className="overflow-x-auto -mx-1">
              <table className="w-full text-sm min-w-[640px]">
                <thead>
                  <tr className="text-[11px] uppercase tracking-[0.12em] text-ink-500 border-b border-ink-200">
                    <th className="text-left py-2 px-1 font-semibold">{t("Rep", "Sales")}</th>
                    <th className="text-left py-2 px-1 font-semibold w-[26%]">{t("Target", "Target")}</th>
                    <th className="text-right py-2 px-1 font-semibold">{t("Won", "Menang")}</th>
                    <th className="text-right py-2 px-1 font-semibold">{t("Pipeline", "Pipeline")}</th>
                    <th className="text-right py-2 px-1 font-semibold">{t("Win rate", "Rasio")}</th>
                    <th className="text-right py-2 px-1 font-semibold">{t("Going cold", "Mendingin")}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink-100">
                  {d.team.map((r) => {
                    const to = (tab: string) => `/cockpit/rep/${r.id}?tab=${tab}`;
                    const cell = "block py-2.5 px-1";
                    return (
                      <tr key={r.id} className="hover:bg-ink-50">
                        <td><Link to={to("won")} className={clsx(cell, "font-medium text-brand-700 hover:underline")}>{r.name}</Link></td>
                        <td className="pr-4">
                          <Link to={to("won")} className={cell}>
                            {r.target ? (
                              <div className="flex items-center gap-2">
                                <div className="flex-1"><Meter pct={r.target_pct} /></div>
                                <span className="text-xs tabular-nums text-ink-600 w-10 text-right">{r.target_pct}%</span>
                              </div>
                            ) : <span className="text-xs muted">{t("no target", "tanpa target")}</span>}
                          </Link>
                        </td>
                        <td><Link to={to("won")} className={clsx(cell, "text-right tabular-nums")}>{rp(r.won_mtd)}</Link></td>
                        <td><Link to={to("pipeline")} className={clsx(cell, "text-right tabular-nums")}
                          title={t(`${r.open_quotes} quotes`, `${r.open_quotes} penawaran`)}>{rp(r.pipeline)}</Link></td>
                        <td><Link to={to("win-rate")} className={clsx(cell, "text-right tabular-nums")}>{r.win_rate != null ? `${r.win_rate}%` : "—"}</Link></td>
                        <td><Link to={to("going-cold")} className={clsx(cell, "text-right")}>
                          {r.going_cold === 0 ? <span className="muted">0</span> : (
                            <Pill tone={r.cold > 0 ? "red" : "amber"}>{r.going_cold} · {rp(r.going_cold_value)}</Pill>
                          )}
                        </Link></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <p className="text-[11px] muted mt-2">{t(
            "Going cold: quotes with the customer and no logged contact for 14+ days (red: 30+). Exporting a PDF doesn't count as contact.",
            "Mendingin: penawaran di pelanggan tanpa kontak tercatat 14+ hari (merah: 30+). Ekspor PDF tidak dihitung sebagai kontak.")}</p>
        </Panel>

        <Panel title={t("Projects at risk", "Proyek berisiko")}
          sub={t("Past the promised date, or supplier arriving after it", "Lewat tanggal janji, atau supplier tiba setelahnya")}
          right={d.doors.projects_at_risk.n ? <Link to="/cockpit/at-risk" className="text-xs text-brand-700 hover:underline whitespace-nowrap">{t(`All ${d.doors.projects_at_risk.n}`, `Semua ${d.doors.projects_at_risk.n}`)} →</Link> : undefined}>
          <div className="space-y-2.5">
            {d.at_risk.length === 0 ? <Empty>{t("Every job is on schedule.", "Semua job sesuai jadwal.")}</Empty>
              : d.at_risk.map((p) => (
                <Link key={p.id} to={`/projects/${p.id}`} className="block rounded-lg border border-ink-200 p-3 hover:border-ink-400">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-ink-900">{p.code}</span>
                    <Pill tone={p.level === "late" ? "red" : "amber"}>{p.level === "late" ? t("Late", "Terlambat") : t("At risk", "Berisiko")}</Pill>
                  </div>
                  <div className="text-sm text-ink-800 mt-1 truncate">{p.customer ?? "—"} · <span>{({ qc: "QC", drawing_approved: t("Drawing approved", "Gambar disetujui") } as Record<string, string>)[p.status] ?? (p.status.charAt(0).toUpperCase() + p.status.slice(1).replace(/_/g, " "))}</span></div>
                  <div className="text-xs text-ink-500">{p.why}</div>
                </Link>
              ))}
            {d.notes.map((n, i) => <Link key={i} className="block hover:opacity-90" to={n.kind === "cold_rep" ? `/cockpit/rep/${n.id}?tab=going-cold` : "/cockpit/overdue"}><Note>{n.kind === "cold_rep"
              ? t(`${n.name} has ${n.n} quotes with no customer contact in 14+ days (${n.cold} of them 30+), worth ${rp(n.value)}. Worth a word at the next sales meeting.`,
                  `${n.name} punya ${n.n} penawaran tanpa kontak pelanggan 14+ hari (${n.cold} di antaranya 30+), senilai ${rp(n.value)}. Layak dibahas di rapat sales berikutnya.`)
              : t(`${rp(n.value)} is more than 30 days overdue across ${n.customers} customer${n.customers === 1 ? "" : "s"}${n.top ? `; the biggest is ${n.top} (${rp(n.top_value)})` : ""}.`,
                  `${rp(n.value)} telat lebih dari 30 hari di ${n.customers} pelanggan${n.top ? `; terbesar ${n.top} (${rp(n.top_value)})` : ""}.`)}</Note></Link>)}
          </div>
        </Panel>
      </div>
    </div>
  );
}
