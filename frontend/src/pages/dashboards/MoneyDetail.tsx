// The rows behind the money desk. Every door and figure on finance's home opens
// here, and the rows add up to the figure that was clicked: the backend works
// both out from the same lists (desk_home._finance_facts).
//
//   /money/:metric   to-approve · to-release · to-verify · dp · commission · faktur
//                    cash · receivables (?age=) · overdue · collected · payables
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import { api } from "@/api/client";
import { locale, useT } from "@/store/lang";
import { Empty, Kpi, Panel, Pill, ago, rp } from "@/components/dash/DashKit";
import { Chips, SpecTable, code, day, type Col } from "@/components/dash/ListKit";
import {
  AGING, AGING_COLOR, agingLabel, collectedDelta,
  type DoRow, type InvRow, type MoneyDoors, type MoneyKpis, type PayableRow,
} from "./FinanceDashboard";

interface Detail {
  doors: MoneyDoors; kpis: MoneyKpis; aging: Record<string, number>;
  to_approve: InvRow[]; faktur: InvRow[]; receivables: InvRow[]; overdue: InvRow[];
  to_release: DoRow[]; to_verify: DoRow[];
  dp: { id: string; number: string; link: string; customer: string | null; total: number; status: string; days: number | null }[];
  commission: { id: string; link: string; rep: string | null; project: string | null; amount: number; status: string; days: number | null }[];
  cash: { id: string; account_no: string; name: string; balance: number; link: string }[];
  collected: Pay[]; collected_prev: Pay[];
  payables: PayableRow[];
}
type Pay = { id: string; number: string; link: string; customer: string | null; amount: number; date: string; reference: string | null };

const TABS = ["to-approve", "to-release", "to-verify", "dp", "commission", "faktur",
  "cash", "receivables", "overdue", "collected", "payables"] as const;
type Tab = typeof TABS[number];

export default function MoneyDetail() {
  const t = useT();
  const { metric } = useParams();
  const active: Tab = (TABS as readonly string[]).includes(metric ?? "") ? metric as Tab : "to-approve";
  const q = useQuery({
    queryKey: ["money-detail"],
    queryFn: () => api.get("/dashboard/finance/detail").then((r) => r.data as Detail),
  });
  const d = q.data;
  if (q.isLoading) return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  if (!d) return <div className="card p-6 text-sm text-red-700">{t("Couldn't load these figures.", "Gagal memuat angka ini.")}</div>;
  const dr = d.doors, k = d.kpis;
  const month = new Date().toLocaleDateString(locale(), { month: "short" });
  const cd = collectedDelta(k, t);
  const tile = (x: Tab, label: string, value: string, foot?: string, extra?: { delta?: string | null; good?: boolean }) => (
    <Kpi key={x} to={`/money/${x}`} active={active === x} label={label} value={value} foot={foot}
      delta={extra?.delta} deltaGood={extra?.good} />
  );

  return (
    <div className="space-y-5">
      <div>
        <Link to="/" className="inline-flex items-center gap-1 text-sm text-brand-700 hover:underline">
          <ArrowLeft size={14} /> {t("Money desk", "Meja keuangan")}
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight mt-1">{t("Behind the figures", "Di balik angka")}</h1>
        <p className="text-sm muted">{t("Each figure from the money desk, with the rows it counts.",
          "Setiap angka dari meja keuangan, dengan baris-baris yang dihitungnya.")}</p>
      </div>

      <div className="text-[11px] uppercase tracking-[0.14em] font-semibold text-ink-500">{t("Waiting on you", "Menunggu Anda")}</div>
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-3 -mt-2">
        {tile("to-approve", t("Invoices to approve", "Invoice disetujui"), String(dr.to_approve.n), rp(dr.to_approve.value))}
        {tile("to-release", t("DOs to release", "SJ untuk dirilis"), String(dr.to_release.n))}
        {tile("to-verify", t("Proofs to verify", "Bukti diverifikasi"), String(dr.to_verify.n))}
        {tile("dp", t("Down-payment POs", "PO uang muka"), String(dr.dp.n), rp(dr.dp.value))}
        {tile("commission", t("Commission claims", "Klaim komisi"), String(dr.commission.n), rp(dr.commission.value))}
        {tile("faktur", t("Faktur pajak", "Faktur pajak"), String(dr.faktur.n), t("number to enter", "nomor untuk diisi"))}
      </div>
      <div className="text-[11px] uppercase tracking-[0.14em] font-semibold text-ink-500">{t("Money", "Uang")}</div>
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 -mt-2">
        {tile("cash", t("Cash & bank", "Kas & bank"), rp(k.cash), t(`${k.cash_accounts} accounts`, `${k.cash_accounts} akun`))}
        {tile("receivables", t("Receivables", "Piutang"), rp(k.receivables), t(`${k.receivables_n} invoices`, `${k.receivables_n} invoice`))}
        {tile("overdue", t("Overdue > 30 days", "Lewat > 30 hari"), rp(k.overdue), t(`${k.overdue_n} invoices`, `${k.overdue_n} invoice`))}
        {tile("collected", t(`Collected · ${month}`, `Diterima · ${month}`), rp(k.collected),
          cd ? undefined : t(`${k.collected_n} payments`, `${k.collected_n} pembayaran`), { delta: cd?.delta, good: cd?.good })}
        {tile("payables", t("Owed to suppliers", "Utang ke supplier"), rp(k.payables), t(`${k.payables_n} POs`, `${k.payables_n} PO`))}
      </div>

      {active === "to-approve" && <Invoices rows={d.to_approve} kind="approve" />}
      {active === "faktur" && <Invoices rows={d.faktur} kind="faktur" />}
      {active === "receivables" && <Receivables d={d} />}
      {active === "overdue" && <Invoices rows={d.overdue} kind="overdue" />}
      {active === "to-release" && <Dos rows={d.to_release} kind="release" />}
      {active === "to-verify" && <Dos rows={d.to_verify} kind="verify" />}
      {active === "dp" && <Dp d={d} />}
      {active === "commission" && <Commission d={d} />}
      {active === "cash" && <Cash d={d} />}
      {active === "collected" && <Collected d={d} />}
      {active === "payables" && <Payables d={d} />}
    </div>
  );
}

// ─── Invoices: to approve, faktur pajak, overdue ─────────────────────────────

function Invoices({ rows, kind }: { rows: InvRow[]; kind: "approve" | "faktur" | "overdue" }) {
  const t = useT();
  const meta = {
    approve: [t("Invoices to approve", "Invoice untuk disetujui"), t("Issued by admin, waiting for finance's sign-off. Oldest first.", "Dibuat admin, menunggu persetujuan keuangan. Terlama di atas."), t("No invoices waiting.", "Tidak ada invoice menunggu.")],
    faktur: [t("Faktur pajak to enter", "Faktur pajak untuk diisi"), t("Approved invoices still waiting for their faktur pajak number from e-Faktur.", "Invoice disetujui yang masih menunggu nomor faktur pajak dari e-Faktur."), t("Every approved invoice has its number.", "Semua invoice disetujui sudah bernomor.")],
    overdue: [t("Overdue more than 30 days", "Lewat lebih dari 30 hari"), t("What is still owed on invoices more than 30 days past due. Biggest first.", "Sisa tagihan invoice yang lewat jatuh tempo lebih dari 30 hari. Terbesar di atas."), t("Nothing more than 30 days late.", "Tidak ada yang lewat 30 hari.")],
  }[kind];
  const owed = kind === "overdue";
  const cols: Col<InvRow>[] = [
    { h: t("Invoice", "Invoice"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Job", "Job"), cell: (r) => <span className="font-mono text-xs">{r.project ?? "—"}</span> },
    { h: t("Sales", "Sales"), cell: (r) => r.rep ?? "—" },
    owed
      ? { h: t("Due", "Jatuh tempo"), cell: (r) => <span className="whitespace-nowrap">{day(r.due_date)} <Pill tone="red">{r.days_overdue} {t("d", "hr")}</Pill></span> }
      : { h: t("Waiting", "Menunggu"), cell: (r) => <Pill tone={(r.days ?? 0) >= 2 ? "red" : "ink"}>{ago(r.days, t)}</Pill> },
    { h: owed ? t("Still owed", "Sisa") : t("Total", "Total"), right: true, cell: (r) => rp(owed ? r.outstanding : r.total) },
  ];
  const sum = rows.reduce((a, r) => a + (owed ? r.outstanding ?? 0 : r.total), 0);
  return (
    <Panel title={meta[0]} sub={meta[1]} right={<Pill tone={owed || kind === "approve" ? "red" : "amber"}>{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{meta[2]}</Empty>
        : <SpecTable rows={rows} cols={cols} noun={["invoices", "invoice"]} sum={{ col: 5, value: rp(sum) }} />}
    </Panel>
  );
}

function Receivables({ d }: { d: Detail }) {
  const t = useT();
  const [sp, setSp] = useSearchParams();
  const age = sp.get("age") ?? "all";
  const rows = age === "all" ? d.receivables : d.receivables.filter((r) => r.bucket === age);
  const sum = rows.reduce((a, r) => a + (r.outstanding ?? 0), 0);
  const cols: Col<InvRow>[] = [
    { h: t("Invoice", "Invoice"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Sales", "Sales"), cell: (r) => r.rep ?? "—" },
    { h: t("Due", "Jatuh tempo"), cell: (r) => <span className="whitespace-nowrap">{day(r.due_date)}</span> },
    { h: t("Age", "Umur"), cell: (r) => <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><i className="inline-block h-2 w-2 rounded-sm" style={{ background: AGING_COLOR[r.bucket ?? "current"] }} />{agingLabel(r.bucket ?? "current", t)}</span> },
    { h: t("Invoice total", "Total invoice"), right: true, cell: (r) => rp(r.total) },
    { h: t("Still owed", "Sisa"), right: true, cell: (r) => rp(r.outstanding) },
  ];
  return (
    <Panel title={t("Receivables", "Piutang")} sub={t("Every invoice with money still owed after payments, by how late it is.", "Setiap invoice yang masih ada sisa setelah pembayaran, menurut keterlambatan.")}
      right={<Chips value={age} onChange={(v) => setSp(v === "all" ? {} : { age: v }, { replace: true })}
        options={[{ v: "all", label: t("All", "Semua") }, ...AGING.map((b) => ({ v: b, label: `${agingLabel(b, t)} · ${rp(d.aging[b])}` }))]} />}>
      {rows.length === 0 ? <Empty>{t("Nothing owed here.", "Tidak ada piutang di sini.")}</Empty>
        : <SpecTable rows={rows} cols={cols} noun={["invoices", "invoice"]} sum={{ col: 6, value: rp(sum) }} />}
    </Panel>
  );
}

// ─── Delivery orders: release, verify ────────────────────────────────────────

function Dos({ rows, kind }: { rows: DoRow[]; kind: "release" | "verify" }) {
  const t = useT();
  const release = kind === "release";
  const cols: Col<DoRow>[] = [
    { h: t("Delivery order", "Surat jalan"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Job", "Job"), cell: (r) => <Link to={`/projects/${r.project_id}`} className={code}>{r.project}</Link> },
    { h: t("Lines", "Baris"), right: true, cell: (r) => r.items ?? "—" },
    { h: t("Waiting", "Menunggu"), cell: (r) => <Pill tone={(r.days ?? 0) >= 2 ? "red" : "ink"}>{ago(r.days, t)}</Pill> },
  ];
  return (
    <Panel title={release ? t("Delivery orders to release", "Surat jalan untuk dirilis") : t("Delivery proofs to verify", "Bukti kirim untuk diverifikasi")}
      sub={release ? t("Raised by admin. Nothing is printed until finance releases it.", "Dibuat admin. Belum bisa dicetak sebelum keuangan merilis.")
        : t("Admin uploaded the signed copy or courier slip. Verify it, then mark the DO delivered.", "Admin mengunggah salinan bertanda tangan atau resi. Verifikasi, lalu tandai terkirim.")}
      right={<Pill tone="amber">{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("Nothing waiting.", "Tidak ada yang menunggu.")}</Empty>
        : <SpecTable rows={rows} cols={cols} noun={["delivery orders", "surat jalan"]} />}
    </Panel>
  );
}

// ─── Down payments, commission ───────────────────────────────────────────────

function Dp({ d }: { d: Detail }) {
  const t = useT();
  type R = Detail["dp"][number];
  const cols: Col<R>[] = [
    { h: t("Customer PO", "PO pelanggan"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Next step", "Langkah berikut"), cell: (r) => <Pill tone={r.status === "pending_finance" ? "red" : "amber"}>{r.status === "pending_finance" ? t("Approve + DP invoice", "Setujui + invoice DP") : t("Confirm deposit landed", "Konfirmasi DP masuk")}</Pill> },
    { h: t("Waiting", "Menunggu"), cell: (r) => ago(r.days, t) },
    { h: t("PO value", "Nilai PO"), right: true, cell: (r) => rp(r.total) },
  ];
  return (
    <Panel title={t("Down-payment POs", "PO uang muka")} sub={t("Both steps are finance's: approve and bill the deposit, then confirm it arrived.", "Kedua langkah milik keuangan: setujui dan tagih DP, lalu konfirmasi DP masuk.")}
      right={<Pill tone="brand">{d.dp.length}</Pill>}>
      {d.dp.length === 0 ? <Empty>{t("No down payments waiting.", "Tidak ada DP menunggu.")}</Empty>
        : <SpecTable rows={d.dp} cols={cols} noun={["POs", "PO"]} sum={{ col: 4, value: rp(d.doors.dp.value) }} />}
    </Panel>
  );
}

function Commission({ d }: { d: Detail }) {
  const t = useT();
  type R = Detail["commission"][number];
  const cols: Col<R>[] = [
    { h: t("Sales", "Sales"), cell: (r) => <span className="text-ink-900">{r.rep ?? "—"}</span> },
    { h: t("Job", "Job"), cell: (r) => <Link to={r.link} className={code}>{r.project ?? "—"}</Link> },
    { h: t("Status", "Status"), cell: (r) => <Pill tone={r.status === "approved" ? "emerald" : "amber"}>{r.status === "approved" ? t("Approved · to pay", "Disetujui · dibayar") : t("Waiting for approval", "Menunggu persetujuan")}</Pill> },
    { h: t("Filed", "Diajukan"), cell: (r) => ago(r.days, t) },
    { h: t("Amount", "Jumlah"), right: true, cell: (r) => rp(r.amount) },
  ];
  return (
    <Panel title={t("Commission claims", "Klaim komisi")} sub={t("Claims to approve, and approved ones still to pay with payroll.", "Klaim untuk disetujui, dan yang sudah disetujui untuk dibayar bersama gaji.")}
      right={<Link to="/finance/commissions" className="text-xs text-brand-700 hover:underline whitespace-nowrap">{t("Commissions page", "Halaman komisi")} →</Link>}>
      {d.commission.length === 0 ? <Empty>{t("No claims waiting.", "Tidak ada klaim menunggu.")}</Empty>
        : <SpecTable rows={d.commission} cols={cols} noun={["claims", "klaim"]} sum={{ col: 4, value: rp(d.doors.commission.value) }} />}
    </Panel>
  );
}

// ─── Cash, collected, payables ───────────────────────────────────────────────

function Cash({ d }: { d: Detail }) {
  const t = useT();
  type R = Detail["cash"][number];
  const cols: Col<R>[] = [
    { h: t("Account", "Akun"), cell: (r) => <Link to={r.link} className={code}>{r.account_no}</Link> },
    { h: t("Name", "Nama"), cell: (r) => <span className="text-ink-900">{r.name}</span> },
    { h: t("Balance now", "Saldo saat ini"), right: true, cell: (r) => rp(r.balance) },
  ];
  return (
    <Panel title={t("Cash & bank", "Kas & bank")} sub={t("Every cash and bank account holding money, from the ledger. Open one for its entries.", "Setiap akun kas dan bank yang berisi saldo, dari buku besar. Buka untuk melihat entrinya.")}
      right={<Link to="/cash-bank" className="text-xs text-brand-700 hover:underline whitespace-nowrap">{t("Kas & Bank", "Kas & Bank")} →</Link>}>
      {d.cash.length === 0 ? <Empty>{t("No cash or bank account holds a balance yet.", "Belum ada akun kas atau bank yang bersaldo.")}</Empty>
        : <SpecTable rows={d.cash} cols={cols} noun={["accounts", "akun"]} sum={{ col: 2, value: rp(d.kpis.cash) }} />}
    </Panel>
  );
}

function Collected({ d }: { d: Detail }) {
  const t = useT();
  const [sp, setSp] = useSearchParams();
  const prev = sp.get("month") === "prev";
  const rows = prev ? d.collected_prev : d.collected;
  const sum = prev ? d.kpis.collected_prev : d.kpis.collected;
  const cols: Col<Pay>[] = [
    { h: t("Date", "Tanggal"), cell: (r) => <span className="whitespace-nowrap">{day(r.date)}</span> },
    { h: t("Invoice", "Invoice"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Reference", "Referensi"), cell: (r) => r.reference ?? "—" },
    { h: t("Amount", "Jumlah"), right: true, cell: (r) => rp(r.amount) },
  ];
  return (
    <Panel title={t("Money collected", "Uang diterima")} sub={t("Customer payments recorded against invoices.", "Pembayaran pelanggan yang dicatat pada invoice.")}
      right={<Chips value={prev ? "prev" : "this"} onChange={(v) => setSp(v === "prev" ? { month: "prev" } : {}, { replace: true })}
        options={[{ v: "this", label: t("This month", "Bulan ini") }, { v: "prev", label: t("Last month", "Bulan lalu") }]} />}>
      {rows.length === 0 ? <Empty>{t("No payments recorded.", "Belum ada pembayaran.")}</Empty>
        : <SpecTable rows={rows} cols={cols} noun={["payments", "pembayaran"]} sum={{ col: 4, value: rp(sum) }} />}
    </Panel>
  );
}

function Payables({ d }: { d: Detail }) {
  const t = useT();
  const cols: Col<PayableRow>[] = [
    { h: t("Supplier PO", "PO supplier"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Supplier", "Supplier"), cell: (r) => <span className="text-ink-900">{r.supplier ?? "—"}</span> },
    { h: t("Last received", "Terakhir diterima"), cell: (r) => <span className="whitespace-nowrap">{day(r.received_at)}</span> },
    { h: t("Supplier invoice", "Invoice supplier"), cell: (r) => r.supplier_invoices ? <Pill tone="emerald">{t("on file", "ada")}</Pill> : <Pill tone="amber">{t("not yet", "belum")}</Pill> },
    { h: t("Status", "Status"), cell: (r) => <Pill tone={r.status === "partial" ? "amber" : "ink"}>{r.status === "partial" ? t("part paid", "sebagian") : t("unpaid", "belum bayar")}</Pill> },
    { h: t("Still owed", "Sisa utang"), right: true, cell: (r) => rp(r.outstanding) },
  ];
  return (
    <Panel title={t("Owed to suppliers", "Utang ke supplier")} sub={t("Goods received and not fully paid (utang usaha). Biggest first.", "Barang sudah diterima dan belum lunas (utang usaha). Terbesar di atas.")}
      right={<Link to="/finance" className="text-xs text-brand-700 hover:underline whitespace-nowrap">{t("Finance page", "Halaman keuangan")} →</Link>}>
      {d.payables.length === 0 ? <Empty>{t("Nothing owed to suppliers.", "Tidak ada utang ke supplier.")}</Empty>
        : <SpecTable rows={d.payables} cols={cols} noun={["POs", "PO"]} sum={{ col: 5, value: rp(d.kpis.payables) }} />}
    </Panel>
  );
}
