// The rows behind the paperwork desk. Every door, figure and stage column on
// admin's home opens here, and the rows add up to the figure that was clicked:
// the backend works both out from the same lists (desk_home._admin_facts).
//
//   /paperwork/:metric   to-ship · to-invoice · proof · with-finance (?kind=)
//                        work-orders (?stage=) · delivered · invoiced
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import { api } from "@/api/client";
import { locale, useT } from "@/store/lang";
import { Empty, Kpi, Panel, Pill, ago, rp } from "@/components/dash/DashKit";
import { Chips, SpecTable, StageText, code, day, type Col } from "@/components/dash/ListKit";
import { WO_STAGES, type JobRow, type PDoRow, type PaperDoors, type PaperKpis, type WoRow } from "./AdminDashboard";

type Inv = { id: string; number: string; link: string; customer: string | null; project: string | null; type: string; status: string; date: string; total: number };
interface Detail {
  doors: PaperDoors; kpis: PaperKpis;
  to_ship: JobRow[]; to_invoice: JobRow[]; proof_due: PDoRow[]; with_finance: PDoRow[];
  work_orders: WoRow[]; delivered: (PDoRow & { date: string })[]; invoiced: Inv[];
}

const TABS = ["to-ship", "to-invoice", "proof", "with-finance", "work-orders", "delivered", "invoiced"] as const;
type Tab = typeof TABS[number];

export default function PaperworkDetail() {
  const t = useT();
  const { metric } = useParams();
  const active: Tab = (TABS as readonly string[]).includes(metric ?? "") ? metric as Tab : "to-ship";
  const q = useQuery({
    queryKey: ["paperwork-detail"],
    queryFn: () => api.get("/dashboard/admin/detail").then((r) => r.data as Detail),
  });
  const d = q.data;
  if (q.isLoading) return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  if (!d) return <div className="card p-6 text-sm text-red-700">{t("Couldn't load these figures.", "Gagal memuat angka ini.")}</div>;
  const dr = d.doors, k = d.kpis;
  const month = new Date().toLocaleDateString(locale(), { month: "short" });
  const tile = (x: Tab, label: string, value: string, foot?: string) => (
    <Kpi key={x} to={`/paperwork/${x}`} active={active === x} label={label} value={value} foot={foot} />
  );

  return (
    <div className="space-y-5">
      <div>
        <Link to="/" className="inline-flex items-center gap-1 text-sm text-brand-700 hover:underline">
          <ArrowLeft size={14} /> {t("Paperwork desk", "Meja dokumen")}
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight mt-1">{t("Behind the figures", "Di balik angka")}</h1>
        <p className="text-sm muted">{t("Each figure from the paperwork desk, with the rows it counts.",
          "Setiap angka dari meja dokumen, dengan baris-baris yang dihitungnya.")}</p>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {tile("to-ship", t("Ready to ship", "Siap dikirim"), String(dr.to_ship.n))}
        {tile("to-invoice", t("Invoices to issue", "Invoice dibuat"), String(dr.to_invoice.n), rp(dr.to_invoice.value))}
        {tile("proof", t("Signed DOs not back", "SJ belum kembali"), String(dr.proof_due.n))}
        {tile("with-finance", t("Waiting on finance", "Menunggu keuangan"), String(dr.with_finance.n))}
        {tile("work-orders", t("Open work orders", "WO terbuka"), String(k.work_orders))}
        {tile("delivered", t(`Delivered · ${month}`, `Terkirim · ${month}`), String(k.delivered))}
        {tile("invoiced", t(`Invoiced · ${month}`, `Ditagih · ${month}`), rp(k.invoiced), t(`${k.invoiced_n} invoices`, `${k.invoiced_n} invoice`))}
      </div>

      {active === "to-ship" && <Jobs rows={d.to_ship} kind="ship" />}
      {active === "to-invoice" && <Jobs rows={d.to_invoice} kind="invoice" sum={dr.to_invoice.value} />}
      {active === "proof" && <Proof d={d} />}
      {active === "with-finance" && <WithFinance d={d} />}
      {active === "work-orders" && <WorkOrders d={d} />}
      {active === "delivered" && <Delivered d={d} />}
      {active === "invoiced" && <Invoiced d={d} />}
    </div>
  );
}

function Jobs({ rows, kind, sum }: { rows: JobRow[]; kind: "ship" | "invoice"; sum?: number }) {
  const t = useT();
  const ship = kind === "ship";
  const cols: Col<JobRow>[] = [
    { h: t("Job", "Job"), cell: (r) => <Link to={r.link} className={code}>{r.project}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Stage", "Tahap"), cell: (r) => <StageText s={r.status} /> },
    ship
      ? { h: t("QC passed", "Lolos QC"), cell: (r) => ago(r.days, t) }
      : { h: t("Delivery order", "Surat jalan"), cell: (r) => <span className="whitespace-nowrap"><span className="font-mono text-xs">{r.do_number}</span> {r.delivered ? <Pill tone="emerald">{t("delivered", "terkirim")}</Pill> : <Pill tone="ink">{ago(r.days, t)}</Pill>}</span> },
    { h: t("Order value", "Nilai order"), right: true, cell: (r) => rp(r.value) },
  ];
  return (
    <Panel title={ship ? t("Ready to ship", "Siap dikirim") : t("Invoices to issue", "Invoice untuk dibuat")}
      sub={ship ? t("QC passed and no delivery order yet. Open the job to raise one.", "Lolos QC dan belum ada surat jalan. Buka job untuk membuatnya.")
        : t("Jobs on a delivery order with no final invoice yet. Open the job and press Issue invoice.", "Job dengan surat jalan tanpa invoice akhir. Buka job dan tekan Buat invoice.")}
      right={<Pill tone={ship ? "amber" : "red"}>{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("Nothing here.", "Tidak ada.")}</Empty>
        : <SpecTable rows={rows} cols={cols} noun={["jobs", "job"]} sum={sum != null ? { col: 4, value: rp(sum) } : undefined} />}
    </Panel>
  );
}

function doCols(t: (en: string, id: string) => string, waitLabel: string): Col<PDoRow>[] {
  return [
    { h: t("Document", "Dokumen"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Job", "Job"), cell: (r) => r.project_id ? <Link to={`/projects/${r.project_id}`} className={code}>{r.project}</Link> : "—" },
    { h: waitLabel, cell: (r) => <Pill tone={(r.days ?? 0) > 14 ? "red" : (r.days ?? 0) >= 3 ? "amber" : "ink"}>{ago(r.days, t)}</Pill> },
  ];
}

function Proof({ d }: { d: Detail }) {
  const t = useT();
  const cols: Col<PDoRow>[] = [...doCols(t, t("Sent", "Dikirim")),
    { h: t("Courier", "Kurir"), cell: (r) => r.courier ?? "—" }];
  return (
    <Panel title={t("Signed DOs not back", "SJ bertanda tangan belum kembali")}
      sub={t("Released by finance and sent. Upload the signed copy or courier slip on the delivery order.", "Sudah dirilis keuangan dan dikirim. Unggah salinan bertanda tangan atau resi di surat jalan.")}
      right={<Pill tone="amber">{d.proof_due.length}</Pill>}>
      {d.proof_due.length === 0 ? <Empty>{t("Every signed copy is back.", "Semua salinan sudah kembali.")}</Empty>
        : <SpecTable rows={d.proof_due} cols={cols} noun={["delivery orders", "surat jalan"]} />}
    </Panel>
  );
}

function WithFinance({ d }: { d: Detail }) {
  const t = useT();
  const [sp, setSp] = useSearchParams();
  const kind = sp.get("kind") ?? "all";
  const rows = kind === "all" ? d.with_finance : d.with_finance.filter((r) => r.kind === kind);
  const label = { release: t("DO to release", "SJ untuk dirilis"), verify: t("Proof to verify", "Bukti diverifikasi"), invoice: t("Invoice to approve", "Invoice disetujui") };
  const n = (k: string) => d.with_finance.filter((r) => r.kind === k).length;
  const cols: Col<PDoRow>[] = [
    { h: t("Waiting for", "Menunggu"), cell: (r) => <Pill tone="brand">{label[r.kind ?? "release"]}</Pill> },
    ...doCols(t, t("Waiting", "Menunggu")),
  ];
  return (
    <Panel title={t("Waiting on finance", "Menunggu keuangan")} sub={t("Your documents that finance still has to release, verify or approve.", "Dokumen Anda yang masih harus dirilis, diverifikasi, atau disetujui keuangan.")}
      right={<Chips value={kind} onChange={(v) => setSp(v === "all" ? {} : { kind: v }, { replace: true })}
        options={[{ v: "all", label: t(`All · ${d.with_finance.length}`, `Semua · ${d.with_finance.length}`) },
          ...(["release", "verify", "invoice"] as const).map((k) => ({ v: k, label: `${label[k]} · ${n(k)}` }))]} />}>
      {rows.length === 0 ? <Empty>{t("Nothing waiting on finance.", "Tidak ada yang menunggu keuangan.")}</Empty>
        : <SpecTable rows={rows} cols={cols} noun={["documents", "dokumen"]} />}
    </Panel>
  );
}

function WorkOrders({ d }: { d: Detail }) {
  const t = useT();
  const [sp, setSp] = useSearchParams();
  const stage = sp.get("stage") ?? "all";
  const rows = stage === "all" ? d.work_orders : d.work_orders.filter((w) => w.stage === stage);
  const n = (s: string) => d.work_orders.filter((w) => w.stage === s).length;
  const cols: Col<WoRow>[] = [
    { h: t("Job", "Job"), cell: (r) => <Link to={r.link} className={code}>{r.project}</Link> },
    { h: t("Work order", "Work order"), cell: (r) => <span className="font-mono text-xs">{r.code}</span> },
    { h: t("Stage", "Tahap"), cell: (r) => t(...(WO_STAGES[r.stage] ?? [r.stage, r.stage])) },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("In stage", "Di tahap"), cell: (r) => ago(r.days, t) },
    { h: t("Promised", "Dijanjikan"), cell: (r) => <span className="whitespace-nowrap">{day(r.target)}</span> },
  ];
  return (
    <Panel title={t("Open work orders", "Work order terbuka")} sub={t("Which job is at which stage, from the operation board.", "Job mana di tahap mana, dari papan operasi.")}
      right={<Chips value={stage} onChange={(v) => setSp(v === "all" ? {} : { stage: v }, { replace: true })}
        options={[{ v: "all", label: t(`All · ${d.work_orders.length}`, `Semua · ${d.work_orders.length}`) },
          ...Object.keys(WO_STAGES).map((s) => ({ v: s, label: `${t(...WO_STAGES[s])} · ${n(s)}` }))]} />}>
      {rows.length === 0 ? <Empty>{t("No open work orders here.", "Tidak ada work order terbuka.")}</Empty>
        : <SpecTable rows={rows} cols={cols} noun={["work orders", "work order"]} />}
    </Panel>
  );
}

function Delivered({ d }: { d: Detail }) {
  const t = useT();
  const cols: Col<PDoRow & { date: string }>[] = [
    { h: t("Delivered", "Terkirim"), cell: (r) => <span className="whitespace-nowrap">{day(r.date)}</span> },
    { h: t("Delivery order", "Surat jalan"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Job", "Job"), cell: (r) => r.project_id ? <Link to={`/projects/${r.project_id}`} className={code}>{r.project}</Link> : "—" },
    { h: t("Courier", "Kurir"), cell: (r) => r.courier ?? "—" },
  ];
  return (
    <Panel title={t("Delivered this month", "Terkirim bulan ini")} sub={t("Delivery orders marked delivered this month.", "Surat jalan yang ditandai terkirim bulan ini.")}>
      {d.delivered.length === 0 ? <Empty>{t("Nothing delivered yet this month.", "Belum ada yang terkirim bulan ini.")}</Empty>
        : <SpecTable rows={d.delivered} cols={cols} noun={["delivery orders", "surat jalan"]} />}
    </Panel>
  );
}

function Invoiced({ d }: { d: Detail }) {
  const t = useT();
  const cols: Col<Inv>[] = [
    { h: t("Issued", "Tanggal"), cell: (r) => <span className="whitespace-nowrap">{day(r.date)}</span> },
    { h: t("Invoice", "Invoice"), cell: (r) => <Link to={r.link} className={code}>{r.number}</Link> },
    { h: t("Customer", "Pelanggan"), cell: (r) => <span className="text-ink-900">{r.customer ?? "—"}</span> },
    { h: t("Job", "Job"), cell: (r) => <span className="font-mono text-xs">{r.project ?? "—"}</span> },
    { h: t("Status", "Status"), cell: (r) => <Pill tone={r.status === "pending_finance" ? "amber" : r.status === "paid" ? "emerald" : "ink"}>{r.status === "pending_finance" ? t("with finance", "di keuangan") : r.status}</Pill> },
    { h: t("Total", "Total"), right: true, cell: (r) => rp(r.total) },
  ];
  return (
    <Panel title={t("Invoiced this month", "Ditagih bulan ini")} sub={t("Invoices dated this month, rejected ones left out.", "Invoice bertanggal bulan ini, kecuali yang ditolak.")}>
      {d.invoiced.length === 0 ? <Empty>{t("No invoices this month yet.", "Belum ada invoice bulan ini.")}</Empty>
        : <SpecTable rows={d.invoiced} cols={cols} noun={["invoices", "invoice"]} sum={{ col: 5, value: rp(d.kpis.invoiced) }} />}
    </Panel>
  );
}
