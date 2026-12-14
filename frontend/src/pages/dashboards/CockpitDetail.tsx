// The rows behind the director's cockpit. Every tile on the cockpit, and every
// figure in its sales-team table, opens here — and the rows on this page add up
// to the figure that was clicked (the backend works both out from one list).
//
//   /cockpit/:metric            company-wide  (won · pipeline · win-rate · cash · overdue · at-risk)
//   /cockpit/rep/:id?tab=…      one salesperson (won · pipeline · win-rate · going-cold)
import clsx from "clsx";
import { useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import { api } from "@/api/client";
import { locale, useT } from "@/store/lang";
import { Empty, Kpi, Meter, Panel, Pill, ago, rp } from "@/components/dash/DashKit";

type Rep = { rep_id: string | null; rep: string | null };
interface Detail {
  periods: string[]; this_period: string; targets: number[];
  rep: null | {
    id: string; name: string; won_mtd: number; target: number | null; target_pct: number | null;
    pipeline: number; open_quotes: number; win_rate: number | null;
    going_cold: number; going_cold_value: number; cold: number;
  };
  headline: {
    won_month: number; target_month: number; target_pct: number | null; days_left: number; won_jobs: number;
    pipeline: number; pipeline_quotes: number; win_rate: number | null; win_rate_prev: number | null;
    decided: number; wins: number; cash_mtd: number; cash_prev_same_days: number | null;
    overdue: number; overdue_customers: number; going_cold: number; going_cold_value: number; cold: number;
    at_risk: number; late: number;
  };
  won: (Rep & { id: string; code: string; customer: string | null; value: number; date: string; period: string; status: string; link: string })[];
  pipeline: (Rep & { id: string; number: string; customer: string; total: number; days: number; state: string; link: string })[];
  decided: (Rep & { id: string; outcome: "won" | "lost"; label: string; customer: string | null; value: number; date: string; reason: string | null; link: string })[];
  cash: (Rep & { id: string; invoice: string; customer: string | null; amount: number; date: string; method: string | null; reversal: boolean; link: string })[];
  overdue: (Rep & { id: string; invoice: string; customer: string | null; total: number; left: number; due_date: string; days_overdue: number; link: string })[];
  at_risk: (Rep & { id: string; code: string; customer: string | null; status: string; level: string; promised: string; eta: string | null; supplier_po: string | null; supplier_po_link: string | null; value: number; why: string; link: string })[];
}

const COMPANY_TABS = ["won", "pipeline", "win-rate", "cash", "overdue", "at-risk"] as const;
const REP_TABS = ["won", "pipeline", "win-rate", "going-cold"] as const;
type Tab = typeof COMPANY_TABS[number] | typeof REP_TABS[number];

const STAGES: Record<string, [string, string]> = {
  new: ["New", "Baru"], purchasing: ["Purchasing", "Pembelian"], drawing: ["Drawing", "Gambar"],
  drawing_approved: ["Drawing approved", "Gambar disetujui"], production: ["Production", "Produksi"],
  qc: ["QC", "QC"], packaging: ["Packaging", "Pengemasan"], delivered: ["Delivered", "Terkirim"],
  invoiced: ["Invoiced", "Ditagih"], paid: ["Paid", "Lunas"], closed: ["Closed", "Selesai"],
};

function day(s: string | null | undefined): string {
  if (!s) return "—";
  return new Date(s).toLocaleDateString(locale(), { day: "numeric", month: "short", year: "numeric" });
}
function monthName(period: string): string {
  const [y, m] = period.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString(locale(), { month: "long", year: "numeric" });
}

export default function CockpitDetail() {
  const t = useT();
  const { metric, id } = useParams();
  const [sp, setSp] = useSearchParams();
  const repId = id ?? null;
  const tabs: readonly Tab[] = repId ? REP_TABS : COMPANY_TABS;
  const tab: Tab = (repId ? sp.get("tab") : metric) as Tab;
  const active: Tab = tabs.includes(tab) ? tab : tabs[0];

  const q = useQuery({
    queryKey: ["cockpit-detail", repId],
    queryFn: () => api.get("/dashboard/director/detail", { params: repId ? { rep: repId } : {} })
      .then((r) => r.data as Detail),
  });
  const d = q.data;

  const hrefFor = (next: Tab) => repId ? `/cockpit/rep/${repId}?tab=${next}` : `/cockpit/${next}`;

  if (q.isLoading) return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  if (!d) return <div className="card p-6 text-sm text-red-700">{t("Couldn't load these figures.", "Gagal memuat angka ini.")}</div>;
  const h = d.headline;
  const rateDelta = h.win_rate != null && h.win_rate_prev != null ? h.win_rate - h.win_rate_prev : null;
  const cashDelta = h.cash_prev_same_days != null ? h.cash_mtd - h.cash_prev_same_days : null;

  const tiles: Record<Tab, ReactNode> = {
    won: <Kpi to={hrefFor("won")} active={active === "won"} label={t("Won this month", "Menang bulan ini")} value={rp(h.won_month)}
      delta={h.target_pct != null ? t(`${h.target_pct}% of target`, `${h.target_pct}% target`) : null} deltaGood={(h.target_pct ?? 0) >= 70}
      foot={t(`${h.won_jobs} jobs`, `${h.won_jobs} job`)} />,
    pipeline: <Kpi to={hrefFor("pipeline")} active={active === "pipeline"} label={t("Open pipeline", "Pipeline terbuka")} value={rp(h.pipeline)}
      foot={t(`${h.pipeline_quotes} quotes with customers`, `${h.pipeline_quotes} penawaran di pelanggan`)} />,
    "win-rate": <Kpi to={hrefFor("win-rate")} active={active === "win-rate"} label={t("Win rate · 90 days", "Rasio menang · 90 hari")}
      value={h.win_rate != null ? `${h.win_rate}%` : "—"}
      delta={rateDelta ? `${Math.abs(rateDelta)} pts` : null} deltaGood={(rateDelta ?? 0) > 0}
      foot={t(`${h.wins} won of ${h.decided} decided`, `${h.wins} menang dari ${h.decided}`)} />,
    cash: <Kpi to={hrefFor("cash")} active={active === "cash"} label={t("Cash collected", "Kas masuk")} value={rp(h.cash_mtd)}
      delta={cashDelta ? rp(Math.abs(cashDelta)) : null} deltaGood={(cashDelta ?? 0) > 0}
      foot={t("vs this point last month", "vs titik sama bulan lalu")} />,
    overdue: <Kpi to={hrefFor("overdue")} active={active === "overdue"} label={t("Overdue > 30 days", "Telat > 30 hari")} value={rp(h.overdue)}
      foot={t(`${h.overdue_customers} customers`, `${h.overdue_customers} pelanggan`)} />,
    "at-risk": <Kpi to={hrefFor("at-risk")} active={active === "at-risk"} label={t("Projects at risk", "Proyek berisiko")} value={String(h.at_risk)}
      foot={t(`${h.late} already late`, `${h.late} sudah terlambat`)} />,
    "going-cold": <Kpi to={hrefFor("going-cold")} active={active === "going-cold"} label={t("Going cold", "Mendingin")}
      value={rp(h.going_cold_value)} foot={t(`${h.going_cold} quotes · ${h.cold} cold`, `${h.going_cold} penawaran · ${h.cold} dingin`)} />,
  };

  return (
    <div className="space-y-5">
      <div>
        <Link to="/" className="inline-flex items-center gap-1 text-sm text-brand-700 hover:underline">
          <ArrowLeft size={14} /> {t("Company cockpit", "Kokpit perusahaan")}
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight mt-1">
          {d.rep ? d.rep.name : t("Behind the figures", "Di balik angka")}
        </h1>
        <p className="text-sm muted">{d.rep
          ? t("This salesperson's customers. The figures match their line in the sales-team table.",
              "Pelanggan milik sales ini. Angkanya sama dengan barisnya di tabel tim sales.")
          : t("Each figure from the cockpit, with the rows it adds up from.",
              "Setiap angka dari kokpit, dengan baris-baris penyusunnya.")}</p>
      </div>

      {d.rep && (
        <div className="card p-4 flex items-center gap-4 flex-wrap">
          <div className="text-[11px] uppercase tracking-[0.14em] font-semibold text-ink-500">{t("Target this month", "Target bulan ini")}</div>
          {d.rep.target ? (
            <div className="flex items-center gap-2 flex-1 min-w-[200px]">
              <div className="flex-1"><Meter pct={d.rep.target_pct} /></div>
              <span className="text-sm tabular-nums">{rp(d.rep.won_mtd)} / {rp(d.rep.target)} · {d.rep.target_pct}%</span>
            </div>
          ) : <span className="text-sm muted">{t("No target set", "Belum ada target")} · <Link to="/sales-targets" className="text-brand-700 hover:underline">{t("Set targets", "Atur target")}</Link></span>}
        </div>
      )}

      <div className={clsx("grid gap-3 grid-cols-2", repId ? "lg:grid-cols-4" : "lg:grid-cols-3")}>
        {tabs.map((x) => <div key={x} className="min-w-0">{tiles[x]}</div>)}
      </div>

      {active === "won" && <WonList d={d} period={sp.get("period") ?? d.this_period} company={!repId}
        setPeriod={(p) => setSp(repId ? { tab: "won", period: p } : { period: p }, { replace: true })} />}
      {active === "pipeline" && <PipelineList rows={d.pipeline} company={!repId} />}
      {active === "going-cold" && <PipelineList rows={d.pipeline.filter((r) => r.days >= 14)} company={!repId} cold />}
      {active === "win-rate" && <DecidedList d={d} company={!repId} />}
      {active === "cash" && <CashList d={d} />}
      {active === "overdue" && <OverdueList d={d} />}
      {active === "at-risk" && <AtRiskList d={d} />}
    </div>
  );
}

// ─── Shared table bits ───────────────────────────────────────────────────────

function Table({ head, children, foot }: { head: ReactNode; children: ReactNode; foot?: ReactNode }) {
  return (
    <div className="overflow-x-auto -mx-1">
      <table className="w-full text-sm min-w-[680px]">
        <thead>
          <tr className="text-[11px] uppercase tracking-[0.12em] text-ink-500 border-b border-ink-200 text-left">{head}</tr>
        </thead>
        <tbody className="divide-y divide-ink-100">{children}</tbody>
        {foot && <tfoot><tr className="border-t-2 border-ink-200 font-semibold">{foot}</tr></tfoot>}
      </table>
    </div>
  );
}
const th = "py-2 px-1.5 font-semibold";
const td = "py-2.5 px-1.5 align-top";
const num = "text-right tabular-nums whitespace-nowrap";

/** A row that opens its record; the first cell is also a real link for keyboards. */
function Row({ to, children }: { to: string; children: ReactNode }) {
  const nav = useNavigate();
  return <tr className="hover:bg-ink-50 cursor-pointer" onClick={(e) => {
    if ((e.target as HTMLElement).closest("a")) return;
    nav(to);
  }}>{children}</tr>;
}

/** Long lists show the first 100 rows; the total in the footer always covers all of them. */
function useCap<T>(rows: T[], n = 100): [T[], ReactNode] {
  const t = useT();
  const [all, setAll] = useState(false);
  if (all || rows.length <= n) return [rows, null];
  return [rows.slice(0, n), (
    <button type="button" onClick={() => setAll(true)} className="mt-3 text-sm text-brand-700 hover:underline">
      {t(`Showing ${n} of ${rows.length} · show all`, `Menampilkan ${n} dari ${rows.length} · tampilkan semua`)}
    </button>
  )];
}

function Chips<T extends string>({ value, options, onChange }: {
  value: T; options: { v: T; label: string }[]; onChange: (v: T) => void;
}) {
  return (
    <div className="flex gap-1.5 flex-wrap">
      {options.map((o) => (
        <button key={o.v} type="button" onClick={() => onChange(o.v)}
          className={clsx("chip border", o.v === value ? "bg-brand-600 text-white border-brand-600" : "bg-white text-ink-700 border-ink-200 hover:border-ink-400")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

// ─── Won ─────────────────────────────────────────────────────────────────────

function WonList({ d, period, setPeriod, company }: {
  d: Detail; period: string; setPeriod: (p: string) => void; company: boolean;
}) {
  const t = useT();
  const rows = d.won.filter((r) => r.period === period);
  const [shown, more] = useCap(rows);
  const total = rows.reduce((s, r) => s + r.value, 0);
  const target = d.targets[d.periods.indexOf(period)] ?? 0;
  return (
    <Panel title={t(`Jobs won · ${monthName(period)}`, `Job menang · ${monthName(period)}`)}
      sub={t("By the date on the customer's PO. A deal counts for the customer's salesperson.",
        "Menurut tanggal PO pelanggan. Deal dihitung untuk sales pemilik pelanggan.")}
      right={<Pill tone="brand">{rp(total)}{target ? ` · ${Math.round(100 * total / target)}% ${t("of target", "target")}` : ""}</Pill>}>
      <div className="mb-3">
        <Chips value={period} onChange={setPeriod}
          options={d.periods.map((p) => ({ v: p, label: `${new Date(+p.slice(0, 4), +p.slice(5) - 1, 1).toLocaleDateString(locale(), { month: "short" })} · ${rp(d.won.filter((r) => r.period === p).reduce((s, r) => s + r.value, 0))}` }))} />
      </div>
      {rows.length === 0 ? <Empty>{t("No jobs won this month.", "Belum ada job menang bulan ini.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("PO date", "Tgl PO")}</th><th className={th}>{t("Job", "Job")}</th>
          <th className={th}>{t("Customer", "Pelanggan")}</th>{company && <th className={th}>{t("Sales", "Sales")}</th>}
          <th className={th}>{t("Stage", "Tahap")}</th><th className={clsx(th, "text-right")}>{t("Value", "Nilai")}</th>
        </>} foot={<>
          <td className={td} colSpan={company ? 5 : 4}>{t(`${rows.length} jobs`, `${rows.length} job`)}</td>
          <td className={clsx(td, num)}>{rp(total)}</td>
        </>}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={clsx(td, "whitespace-nowrap")}>{day(r.date)}</td>
              <td className={td}><Link to={r.link} className="font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap">{r.code}</Link></td>
              <td className={td}>{r.customer ?? "—"}</td>
              {company && <td className={td}>{r.rep ?? <span className="muted">—</span>}</td>}
              <td className={td}><StageText s={r.status} /></td>
              <td className={clsx(td, num)}>{rp(r.value)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

function StageText({ s }: { s: string }) {
  const t = useT();
  const v = STAGES[s];
  return <span className="text-ink-700">{v ? t(v[0], v[1]) : s.replace(/_/g, " ")}</span>;
}

// ─── Pipeline / going cold ───────────────────────────────────────────────────

function PipelineList({ rows, company, cold }: { rows: Detail["pipeline"]; company: boolean; cold?: boolean }) {
  const t = useT();
  const [shown, more] = useCap(rows);
  const total = rows.reduce((s, r) => s + r.total, 0);
  return (
    <Panel title={cold ? t("Quotes going cold", "Penawaran mendingin") : t("Open pipeline", "Pipeline terbuka")}
      sub={cold
        ? t("With the customer and no logged contact for 14+ days (red: 30+). Log a call or visit on the customer to reset the clock.",
            "Di pelanggan tanpa kontak tercatat 14+ hari (merah: 30+). Catat telepon/kunjungan di pelanggan untuk mengulang hitungan.")
        : t("Quotations the customer has (approved or sent). Longest without contact first.",
            "Penawaran yang sudah di pelanggan (disetujui/terkirim). Paling lama tanpa kontak di atas.")}
      right={<Pill tone={cold ? "red" : "brand"}>{rp(total)}</Pill>}>
      {rows.length === 0 ? <Empty>{cold ? t("Nothing is going cold.", "Tidak ada yang mendingin.") : t("No open quotations.", "Tidak ada penawaran terbuka.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Quotation", "Penawaran")}</th><th className={th}>{t("Customer", "Pelanggan")}</th>
          {company && <th className={th}>{t("Sales", "Sales")}</th>}
          <th className={clsx(th, "text-right")}>{t("Since contact", "Sejak kontak")}</th><th className={clsx(th, "text-right")}>{t("Value", "Nilai")}</th>
        </>} foot={<>
          <td className={td} colSpan={company ? 4 : 3}>{t(`${rows.length} quotations`, `${rows.length} penawaran`)}</td>
          <td className={clsx(td, num)}>{rp(total)}</td>
        </>}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className="font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap">{r.number}</Link></td>
              <td className={td}>{r.customer}</td>
              {company && <td className={td}>{r.rep ?? <span className="muted">—</span>}</td>}
              <td className={clsx(td, "text-right")}>
                <Pill tone={r.days >= 30 ? "red" : r.days >= 14 ? "amber" : "ink"}>{ago(r.days, t)}</Pill>
              </td>
              <td className={clsx(td, num)}>{rp(r.total)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Win rate ────────────────────────────────────────────────────────────────

function DecidedList({ d, company }: { d: Detail; company: boolean }) {
  const t = useT();
  const [sp, setSp] = useSearchParams();
  const show = (sp.get("show") ?? "all") as "all" | "won" | "lost";
  const rows = useMemo(() => d.decided.filter((r) => show === "all" || r.outcome === show), [d.decided, show]);
  const [shown, more] = useCap(rows);
  const wins = d.decided.filter((r) => r.outcome === "won").length;
  const lost = d.decided.length - wins;
  return (
    <Panel title={t("Decided in the last 90 days", "Diputuskan 90 hari terakhir")}
      sub={t("Win rate = jobs won ÷ (jobs won + quotes lost). A job counts on the day it was created; a lost quote on the day it was marked lost.",
        "Rasio = job menang ÷ (job menang + penawaran kalah). Job dihitung saat dibuat; penawaran kalah saat ditandai kalah.")}
      right={<Pill tone="brand">{wins} / {d.decided.length} = {d.headline.win_rate ?? "—"}%</Pill>}>
      <div className="mb-3">
        <Chips value={show} onChange={(v) => { const n = new URLSearchParams(sp); n.set("show", v); setSp(n, { replace: true }); }}
          options={[{ v: "all", label: t(`All ${d.decided.length}`, `Semua ${d.decided.length}`) },
            { v: "won", label: t(`Won ${wins}`, `Menang ${wins}`) }, { v: "lost", label: t(`Lost ${lost}`, `Kalah ${lost}`) }]} />
      </div>
      {rows.length === 0 ? <Empty>{t("Nothing decided in this window.", "Belum ada yang diputuskan.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Date", "Tanggal")}</th><th className={th}>{t("Result", "Hasil")}</th>
          <th className={th}>{t("Job / quote", "Job / penawaran")}</th><th className={th}>{t("Customer", "Pelanggan")}</th>
          {company && <th className={th}>{t("Sales", "Sales")}</th>}
          <th className={th}>{t("Reason lost", "Alasan kalah")}</th><th className={clsx(th, "text-right")}>{t("Value", "Nilai")}</th>
        </>}>
          {shown.map((r) => (
            <Row key={r.outcome + r.id} to={r.link}>
              <td className={clsx(td, "whitespace-nowrap")}>{day(r.date)}</td>
              <td className={td}><Pill tone={r.outcome === "won" ? "emerald" : "red"}>{r.outcome === "won" ? t("Won", "Menang") : t("Lost", "Kalah")}</Pill></td>
              <td className={td}><Link to={r.link} className="font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap">{r.label}</Link></td>
              <td className={td}>{r.customer ?? "—"}</td>
              {company && <td className={td}>{r.rep ?? <span className="muted">—</span>}</td>}
              <td className={clsx(td, "text-ink-600 max-w-[260px]")}>{r.reason ?? ""}</td>
              <td className={clsx(td, num)}>{rp(r.value)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Cash ────────────────────────────────────────────────────────────────────

function CashList({ d }: { d: Detail }) {
  const t = useT();
  const rows = d.cash;
  const [shown, more] = useCap(rows);
  const prev = d.headline.cash_prev_same_days ?? 0;
  return (
    <Panel title={t("Payments received this month", "Pembayaran diterima bulan ini")}
      sub={t(`Same days last month: ${rp(prev)}. Reversals show as negative amounts.`,
        `Hari yang sama bulan lalu: ${rp(prev)}. Pembatalan tampil sebagai angka negatif.`)}
      right={<Pill tone="brand">{rp(d.headline.cash_mtd)}</Pill>}>
      {rows.length === 0 ? <Empty>{t("No payments yet this month.", "Belum ada pembayaran bulan ini.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Paid on", "Tgl bayar")}</th><th className={th}>{t("Invoice", "Faktur")}</th>
          <th className={th}>{t("Customer", "Pelanggan")}</th><th className={th}>{t("Method", "Metode")}</th>
          <th className={clsx(th, "text-right")}>{t("Amount", "Jumlah")}</th>
        </>} foot={<>
          <td className={td} colSpan={4}>{t(`${rows.length} payments`, `${rows.length} pembayaran`)}</td>
          <td className={clsx(td, num)}>{rp(d.headline.cash_mtd)}</td>
        </>}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={clsx(td, "whitespace-nowrap")}>{day(r.date)}</td>
              <td className={td}><Link to={r.link} className="font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap">{r.invoice}</Link></td>
              <td className={td}>{r.customer ?? "—"}</td>
              <td className={clsx(td, "capitalize")}>{r.reversal ? <Pill tone="red">{t("Reversal", "Pembatalan")}</Pill> : (r.method ?? "—")}</td>
              <td className={clsx(td, num, r.amount < 0 && "text-red-700")}>{rp(r.amount)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Overdue ─────────────────────────────────────────────────────────────────

function OverdueList({ d }: { d: Detail }) {
  const t = useT();
  const rows = d.overdue;
  const [shown, more] = useCap(rows);
  return (
    <Panel title={t("Invoices more than 30 days overdue", "Faktur telat lebih dari 30 hari")}
      sub={t("Unpaid balance after payments received. Biggest first.", "Sisa belum dibayar setelah pembayaran. Terbesar di atas.")}
      right={<Pill tone="red">{rp(d.headline.overdue)}</Pill>}>
      {rows.length === 0 ? <Empty>{t("Nothing is more than 30 days overdue.", "Tidak ada yang telat lebih dari 30 hari.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Invoice", "Faktur")}</th><th className={th}>{t("Customer", "Pelanggan")}</th>
          <th className={th}>{t("Sales", "Sales")}</th><th className={th}>{t("Due", "Jatuh tempo")}</th>
          <th className={clsx(th, "text-right")}>{t("Overdue", "Telat")}</th>
          <th className={clsx(th, "text-right")}>{t("Invoice total", "Total faktur")}</th><th className={clsx(th, "text-right")}>{t("Unpaid", "Belum dibayar")}</th>
        </>} foot={<>
          <td className={td} colSpan={6}>{t(`${rows.length} invoices · ${d.headline.overdue_customers} customers`, `${rows.length} faktur · ${d.headline.overdue_customers} pelanggan`)}</td>
          <td className={clsx(td, num)}>{rp(d.headline.overdue)}</td>
        </>}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className="font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap">{r.invoice}</Link></td>
              <td className={td}>{r.customer ?? "—"}</td>
              <td className={td}>{r.rep ?? <span className="muted">—</span>}</td>
              <td className={clsx(td, "whitespace-nowrap")}>{day(r.due_date)}</td>
              <td className={clsx(td, "text-right")}><Pill tone={r.days_overdue >= 60 ? "red" : "amber"}>{ago(r.days_overdue, t)}</Pill></td>
              <td className={clsx(td, num, "text-ink-500")}>{rp(r.total)}</td>
              <td className={clsx(td, num)}>{rp(r.left)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Projects at risk ────────────────────────────────────────────────────────

function AtRiskList({ d }: { d: Detail }) {
  const t = useT();
  const [sp, setSp] = useSearchParams();
  const show = (sp.get("show") ?? "all") as "all" | "late" | "at_risk";
  const rows = d.at_risk.filter((r) => show === "all" || r.level === show);
  const [shown, more] = useCap(rows);
  const late = d.at_risk.filter((r) => r.level === "late").length;
  return (
    <Panel title={t("Projects at risk", "Proyek berisiko")}
      sub={t("Open jobs past the date promised to the customer, or whose supplier PO arrives after it. Promised date = target delivery, else estimated delivery.",
        "Job terbuka yang lewat tanggal janji ke pelanggan, atau PO supplier-nya tiba setelah tanggal itu. Tanggal janji = target kirim, kalau kosong estimasi kirim.")}
      right={<Pill tone="red">{d.at_risk.length}</Pill>}>
      <div className="mb-3">
        <Chips value={show} onChange={(v) => { const n = new URLSearchParams(sp); n.set("show", v); setSp(n, { replace: true }); }}
          options={[{ v: "all", label: t(`All ${d.at_risk.length}`, `Semua ${d.at_risk.length}`) },
            { v: "late", label: t(`Late ${late}`, `Terlambat ${late}`) },
            { v: "at_risk", label: t(`Supplier late ${d.at_risk.length - late}`, `Supplier telat ${d.at_risk.length - late}`) }]} />
      </div>
      {rows.length === 0 ? <Empty>{t("Every job is on schedule.", "Semua job sesuai jadwal.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Job", "Job")}</th><th className={th}>{t("Customer", "Pelanggan")}</th>
          <th className={th}>{t("Sales", "Sales")}</th><th className={th}>{t("Stage", "Tahap")}</th>
          <th className={th}>{t("Promised", "Dijanjikan")}</th><th className={th}>{t("Problem", "Masalah")}</th>
          <th className={clsx(th, "text-right")}>{t("Value", "Nilai")}</th>
        </>}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}>
                <Link to={r.link} className="font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap">{r.code}</Link>
                <div className="mt-1"><Pill tone={r.level === "late" ? "red" : "amber"}>{r.level === "late" ? t("Late", "Terlambat") : t("At risk", "Berisiko")}</Pill></div>
              </td>
              <td className={td}>{r.customer ?? "—"}</td>
              <td className={td}>{r.rep ?? <span className="muted">—</span>}</td>
              <td className={td}><StageText s={r.status} /></td>
              <td className={clsx(td, "whitespace-nowrap")}>{day(r.promised)}</td>
              <td className={clsx(td, "text-ink-600")}>
                {r.why}
                {r.supplier_po_link && <> · <Link to={r.supplier_po_link} className="text-brand-700 hover:underline">{r.supplier_po}</Link></>}
              </td>
              <td className={clsx(td, num)}>{rp(r.value)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}
