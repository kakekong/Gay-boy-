import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ClipboardCheck, ClipboardX, Clock, Loader2, PackageCheck, Ship } from "lucide-react";
import { api } from "@/api/client";
import { poll } from "@/lib/activity";
import { locale, useT } from "@/store/lang";
import { Door, Empty, Kpi, Panel, Pill, ago, rp } from "@/components/dash/DashKit";

interface Row { id: string; link: string }
interface Data {
  doors: {
    to_cost: { n: number; oldest_days: number | null };
    quotes_awaited: { n: number; overdue: number };
    jobs_to_order: { n: number };
    missing_wo: { n: number; red: number; ready: number };
    picks: { n: number };
  };
  kpis: {
    turnaround_days: number | null; turnaround_prev: number | null;
    open_pos: number; open_pos_value: number; arriving_week: number; arriving_week_late: number;
  };
  to_cost: (Row & { number: string; rep: string | null; lines: number; days: number | null; hours: number })[];
  missing_wo: (Row & { code: string; customer: string | null; status: string; level: "red" | "amber" | "grey"; why: string; action: string })[];
  jobs_to_order: (Row & { code: string; customer: string | null; status: string; days: number | null; why: string })[];
  shipments: (Row & { number: string; supplier: string | null; projects: string[]; eta: string | null; level: "red" | "grey" | "green"; note: string })[];
  awaited: (Row & { number: string; supplier: string | null; days: number | null })[];
  picks: { code: string; project: string | null; link: string }[];
  to_cost_total: number; missing_wo_total: number; jobs_to_order_total: number;
  shipments_total: number; awaited_total: number; picks_total: number;
}

/** "All 177 →" when a panel shows only the first rows of its list. */
function AllLink({ n, shown, to }: { n: number; shown: number; to: string }) {
  const t = useT();
  if (n <= shown) return null;
  return <Link to={to} className="text-xs text-brand-700 hover:underline whitespace-nowrap">{t(`All ${n}`, `Semua ${n}`)} →</Link>;
}

const STAGES: Record<string, [string, string]> = {
  new: ["New", "Baru"], purchasing: ["Purchasing", "Pembelian"], drawing: ["Drawing", "Gambar"],
  drawing_approved: ["Drawing approved", "Gambar disetujui"], production: ["Production", "Produksi"],
  qc: ["QC", "QC"], packaging: ["Packaging", "Pengemasan"], delivered: ["Delivered", "Terkirim"],
};
const stageLabel = (s: string, t: (en: string, id: string) => string) =>
  STAGES[s] ? t(STAGES[s][0], STAGES[s][1]) : s.replace(/_/g, " ");

export default function PurchasingDashboard({ name }: { name: string }) {
  const t = useT();
  const q = useQuery({
    queryKey: ["dashboard-purchasing"],
    queryFn: () => api.get("/dashboard/purchasing").then((r) => r.data as Data),
    refetchInterval: poll(120_000),
  });
  const d = q.data;
  const today = new Date().toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short" });
  const fmtDay = (s: string | null) => s
    ? new Date(s + "T00:00:00").toLocaleDateString(locale(), { day: "numeric", month: "short" }) : "—";

  if (q.isLoading) {
    return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  }
  if (!d) {
    return <div className="card p-6 text-sm text-red-700">{t("Couldn't load the dashboard.", "Gagal memuat dasbor.")}</div>;
  }
  const k = d.kpis;
  const turnDelta = k.turnaround_days != null && k.turnaround_prev != null
    ? k.turnaround_prev - k.turnaround_days : null;
  // Under a day reads better in hours ("5 hours", not "0,2 days").
  const dur = (days: number) => days < 1
    ? ((h) => `${h} ${t(h === 1 ? "hour" : "hours", "jam")}`)(Math.max(1, Math.round(days * 24)))
    : `${(Math.round(days * 10) / 10).toLocaleString("id-ID")} ${t("days", "hari")}`;
  const age = (r: { days: number | null; hours: number }) =>
    (r.days ?? 0) >= 1 ? ago(r.days, t) : `${r.hours} ${t("h", "j")}`;

  return (
    <div className="space-y-5">
      <div>
        <p className="muted text-sm">{t("Good day", "Selamat datang")}, {name} · {today}</p>
        <h1 className="text-2xl font-semibold tracking-tight">{t("Buying desk", "Meja pembelian")}</h1>
        <p className="text-sm muted">{t("What to cost, what to order, and what's arriving.",
          "Yang perlu dihitung, dipesan, dan yang sedang datang.")}</p>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-3">
        <Door n={d.doors.to_cost.n} tone="red" to="/desk/to-cost" label={t("Requests to cost", "Harga untuk dihitung")}
          sub={d.doors.to_cost.n ? t(`Oldest: ${ago(d.doors.to_cost.oldest_days, t)}`, `Terlama: ${ago(d.doors.to_cost.oldest_days, t)}`) : t("All costed", "Semua sudah")} />
        <Door n={d.doors.quotes_awaited.n} tone="amber" to="/desk/awaited" label={t("Quotes awaited", "Menunggu supplier")}
          sub={d.doors.quotes_awaited.overdue ? t(`${d.doors.quotes_awaited.overdue} waiting 5+ days`, `${d.doors.quotes_awaited.overdue} menunggu 5+ hari`) : t("From suppliers", "Dari supplier")} />
        <Door n={d.doors.jobs_to_order.n} tone="red" to="/desk/to-order" label={t("Jobs to order", "Job untuk dipesan")}
          sub={t("No supplier PO yet", "Belum ada PO supplier")} />
        <Door n={d.doors.missing_wo.n} tone="red" to="/desk/no-wo" label={t("No work order", "Tanpa work order")}
          sub={d.doors.missing_wo.red ? t(`${d.doors.missing_wo.red} already in production`, `${d.doors.missing_wo.red} sudah produksi`)
            : d.doors.missing_wo.ready ? t(`${d.doors.missing_wo.ready} ready to confirm`, `${d.doors.missing_wo.ready} siap dikonfirmasi`) : t("All set", "Semua beres")} />
        <Door n={d.doors.picks.n} tone="emerald" to="/desk/picks" label={t("Pick from stock", "Ambil dari stok")}
          sub={t("Open pick lists", "Pick list terbuka")} />
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <Kpi to="/desk/turnaround" label={t("Avg cost turnaround", "Rata-rata waktu hitung")}
          value={k.turnaround_days != null ? dur(k.turnaround_days) : "—"}
          delta={turnDelta && Math.abs(turnDelta) * 24 >= 1 ? `${dur(Math.abs(turnDelta))} ${t(turnDelta > 0 ? "faster" : "slower", turnDelta > 0 ? "lebih cepat" : "lebih lambat")}` : null}
          deltaGood={(turnDelta ?? 0) > 0} foot={t("request → costed · 30 days", "permintaan → dihitung · 30 hari")} />
        <Kpi to="/desk/open-pos" label={t("Supplier POs open", "PO supplier terbuka")} value={String(k.open_pos)}
          foot={t(`${rp(k.open_pos_value)} not yet received`, `${rp(k.open_pos_value)} belum diterima`)} />
        <Kpi to="/desk/arriving" label={t("Arriving this week", "Tiba minggu ini")} value={`${k.arriving_week}`}
          foot={k.arriving_week_late ? t(`${k.arriving_week_late} late vs the customer's date`, `${k.arriving_week_late} terlambat vs tanggal pelanggan`)
            : t("shipments", "pengiriman")} />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Panel className="xl:col-span-2" title={t("Price requests to cost", "Permintaan harga untuk dihitung")}
          sub={t("From sales · oldest first", "Dari sales · terlama dulu")} right={<AllLink n={d.to_cost_total} shown={d.to_cost.length} to="/desk/to-cost" />}>
          {d.to_cost.length === 0 ? <Empty>{t("Nothing to cost. All caught up.", "Tidak ada yang perlu dihitung.")}</Empty> : (
            <div className="divide-y divide-ink-100">
              {d.to_cost.map((r) => (
                <div key={r.id} className="flex items-center gap-3 py-2.5">
                  <div className="min-w-0 flex-1">
                    <div className="font-mono text-xs font-semibold text-ink-900">{r.number}</div>
                    <div className="text-xs text-ink-500">{r.rep ?? "—"}</div>
                  </div>
                  <span className="text-sm text-ink-600 whitespace-nowrap">{r.lines} {t(r.lines === 1 ? "line" : "lines", "baris")}</span>
                  <Pill tone={(r.days ?? 0) >= 2 ? "red" : (r.days ?? 0) >= 1 ? "amber" : "ink"}>{age(r)}</Pill>
                  <Link to={r.link} className="btn-primary px-2.5 py-1 text-xs">{t("Cost it", "Hitung")}</Link>
                </div>
              ))}
            </div>
          )}
        </Panel>

        <Panel title={t("Projects missing work orders", "Proyek tanpa work order")}
          sub={t("The warehouse can't see these until they have one", "Gudang belum bisa melihatnya sebelum ada work order")}
          right={<AllLink n={d.missing_wo_total} shown={d.missing_wo.length} to="/desk/no-wo" />}>
          {d.missing_wo.length === 0 ? <Empty>{t("Every job has its work order.", "Semua job punya work order.")}</Empty> : (
            <div className="space-y-2.5">
              {d.missing_wo.map((r) => {
                const Icon = r.level === "red" ? ClipboardX : ClipboardCheck;
                const tone = r.level === "red" ? "red" : r.level === "amber" ? "amber" : "ink";
                return (
                  <Link key={r.id} to={r.link} className="block rounded-lg border border-ink-200 p-3 hover:border-ink-400">
                    <div className="flex items-center gap-2">
                      <Icon size={15} className={r.level === "red" ? "text-red-600" : r.level === "amber" ? "text-amber-600" : "text-ink-500"} />
                      <span className="font-mono text-xs font-semibold text-ink-900">{r.code}</span>
                      <span className="ml-auto text-xs text-brand-700 font-medium">{t(r.action, ({ "Create WO": "Buat WO", "Confirm delivery": "Konfirmasi kirim", Open: "Buka" } as any)[r.action] ?? r.action)} →</span>
                    </div>
                    <div className="text-sm text-ink-800 mt-1 truncate">{r.customer ?? stageLabel(r.status, t)}</div>
                    <div className="mt-1"><Pill tone={tone}>{r.why}</Pill></div>
                  </Link>
                );
              })}
            </div>
          )}
        </Panel>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Panel className="xl:col-span-2" title={t("Incoming shipments", "Kiriman masuk")}
          sub={t("Open supplier POs due in the next 3 weeks · problems first", "PO supplier terbuka 3 minggu ke depan · masalah dulu")}
          right={<AllLink n={d.shipments_total} shown={d.shipments.length} to="/desk/arriving?span=three" />}>
          {d.shipments.length === 0 ? <Empty>{t("Nothing due in the next 3 weeks.", "Tidak ada yang jatuh tempo 3 minggu ke depan.")}</Empty> : (
            <div className="space-y-2">
              {d.shipments.map((s) => {
                const Icon = s.level === "red" ? Ship : s.level === "grey" ? AlertTriangle : PackageCheck;
                return (
                  <Link key={s.id} to={s.link} className="flex items-center gap-3 rounded-lg border border-ink-200 p-3 hover:border-ink-400">
                    <Icon size={18} className={s.level === "red" ? "text-red-600" : s.level === "grey" ? "text-amber-600" : "text-emerald-600"} />
                    <div className="min-w-0 flex-1">
                      <div className="text-sm truncate"><span className="font-mono text-xs font-semibold text-ink-900">{s.number}</span>
                        <span className="text-ink-700"> · {s.supplier ?? "—"} → {s.projects.join(", ")}</span></div>
                      <div className="text-xs text-ink-500">ETA {fmtDay(s.eta)}</div>
                    </div>
                    <Pill tone={s.level === "red" ? "red" : s.level === "grey" ? "amber" : "emerald"}>{s.note}</Pill>
                  </Link>
                );
              })}
            </div>
          )}
        </Panel>

        <div className="space-y-4 min-w-0">
          <Panel title={t("Supplier quotes awaited", "Menunggu harga supplier")} sub={t("Asked, no price back yet", "Sudah diminta, belum ada harga")}
            right={<AllLink n={d.awaited_total} shown={d.awaited.length} to="/desk/awaited" />}>
            {d.awaited.length === 0 ? <Empty>{t("No open requests to suppliers.", "Tidak ada permintaan terbuka.")}</Empty> : (
              <div className="divide-y divide-ink-100 text-sm">
                {d.awaited.map((a) => (
                  <Link key={a.id} to={a.link} className="flex items-center gap-2 py-2.5 hover:text-brand-700">
                    <div className="flex-1 min-w-0"><div className="text-ink-900 truncate">{a.supplier ?? "—"}</div>
                      <div className="text-xs font-mono text-ink-500">{a.number}</div></div>
                    <Pill tone={(a.days ?? 0) >= 5 ? "red" : "ink"}><Clock size={10} className="inline -mt-0.5" /> {ago(a.days, t)}</Pill>
                  </Link>
                ))}
              </div>
            )}
          </Panel>
          <Panel title={t("Jobs to order", "Job untuk dipesan")} sub={t("Won, no supplier PO yet", "Menang, belum ada PO supplier")}
            right={<AllLink n={d.jobs_to_order_total} shown={d.jobs_to_order.length} to="/desk/to-order" />}>
            {d.jobs_to_order.length === 0 ? <Empty>{t("Every job is ordered.", "Semua job sudah dipesan.")}</Empty> : (
              <div className="divide-y divide-ink-100 text-sm">
                {d.jobs_to_order.map((j) => (
                  <Link key={j.id} to={j.link} className="flex items-center gap-2 py-2.5 hover:text-brand-700">
                    <div className="flex-1 min-w-0"><div className="font-mono text-xs font-semibold text-ink-900">{j.code}</div>
                      <div className="text-xs text-ink-500 truncate">{j.customer ? `${j.customer} · ` : ""}{j.why}</div></div>
                    <Pill tone={(j.days ?? 0) >= 3 ? "red" : "ink"}>{ago(j.days, t)}</Pill>
                  </Link>
                ))}
              </div>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
}
