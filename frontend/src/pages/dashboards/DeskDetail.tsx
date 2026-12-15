// The rows behind the buying desk. Every door and figure on purchasing's home
// opens here, and the rows add up to the figure that was clicked (the backend
// works both out from the same lists). Purchasing stays customer-blind: the
// backend leaves customer names out for them, so the column only shows for
// the director and managers.
//
//   /desk/:metric   to-cost · awaited · to-order · no-wo · picks · turnaround · open-pos · arriving
import clsx from "clsx";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import { api } from "@/api/client";
import { useT } from "@/store/lang";
import { Empty, Kpi, Panel, Pill, ago, rp } from "@/components/dash/DashKit";
import { Chips, Row, StageText, Table, day, num, td, th, useCap } from "@/components/dash/ListKit";

interface Detail {
  show_customer: boolean;
  doors: {
    to_cost: { n: number; oldest_days: number | null };
    quotes_awaited: { n: number; overdue: number };
    jobs_to_order: { n: number };
    missing_wo: { n: number; red: number; ready: number };
    picks: { n: number };
  };
  kpis: {
    turnaround_days: number | null; turnaround_prev: number | null; turnaround_n: number;
    open_pos: number; open_pos_value: number; arriving_week: number; arriving_week_late: number;
  };
  to_cost: { id: string; number: string; rep: string | null; lines: number; days: number | null; hours: number; link: string }[];
  awaited: { id: string; number: string; supplier: string | null; days: number | null; link: string }[];
  jobs_to_order: { id: string; code: string; customer: string | null; status: string; days: number | null; why: string; link: string }[];
  missing_wo: { id: string; code: string; customer: string | null; status: string; level: "red" | "amber" | "grey"; why: string; action: string; link: string }[];
  picks: { id: string; code: string; project: string | null; customer: string | null; days: number | null; link: string }[];
  turnaround: { id: string; number: string; rep: string | null; lines: number; requested: string; costed: string; days_taken: number; link: string }[];
  open_pos: { id: string; number: string; supplier: string | null; status: string; projects: string[]; eta: string | null; currency: string; total: number; value_idr: number; days: number | null; link: string }[];
  shipments: Ship[];
  arriving_week: Ship[];
}
type Ship = { id: string; number: string; supplier: string | null; projects: string[]; eta: string | null; level: "red" | "grey" | "green"; note: string; link: string };

const TABS = ["to-cost", "awaited", "to-order", "no-wo", "picks", "turnaround", "open-pos", "arriving"] as const;
type Tab = typeof TABS[number];

const ACTION: Record<string, string> = { "Create WO": "Buat WO", "Confirm delivery": "Konfirmasi kirim", Open: "Buka" };

/** Under a day reads better in hours ("5 hours", not "0,2 days"). */
function useDur() {
  const t = useT();
  return (days: number) => days < 1
    ? ((h) => `${h} ${t(h === 1 ? "hour" : "hours", "jam")}`)(Math.max(1, Math.round(days * 24)))
    : `${(Math.round(days * 10) / 10).toLocaleString("id-ID")} ${t("days", "hari")}`;
}

export default function DeskDetail() {
  const t = useT();
  const dur = useDur();
  const { metric } = useParams();
  const active: Tab = (TABS as readonly string[]).includes(metric ?? "") ? metric as Tab : "to-cost";
  const q = useQuery({
    queryKey: ["desk-detail"],
    queryFn: () => api.get("/dashboard/purchasing/detail").then((r) => r.data as Detail),
  });
  const d = q.data;
  if (q.isLoading) return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  if (!d) return <div className="card p-6 text-sm text-red-700">{t("Couldn't load these figures.", "Gagal memuat angka ini.")}</div>;
  const k = d.kpis, dr = d.doors;
  const turnDelta = k.turnaround_days != null && k.turnaround_prev != null ? k.turnaround_prev - k.turnaround_days : null;
  const tile = (x: Tab, label: string, value: string, foot: string, extra?: { delta?: string | null; good?: boolean }) => (
    <Kpi key={x} to={`/desk/${x}`} active={active === x} label={label} value={value} foot={foot}
      delta={extra?.delta} deltaGood={extra?.good} />
  );

  return (
    <div className="space-y-5">
      <div>
        <Link to="/" className="inline-flex items-center gap-1 text-sm text-brand-700 hover:underline">
          <ArrowLeft size={14} /> {t("Buying desk", "Meja pembelian")}
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight mt-1">{t("Behind the figures", "Di balik angka")}</h1>
        <p className="text-sm muted">{t("Each figure from the buying desk, with the rows it counts.",
          "Setiap angka dari meja pembelian, dengan baris-baris yang dihitungnya.")}</p>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {tile("to-cost", t("Requests to cost", "Harga untuk dihitung"), String(dr.to_cost.n),
          dr.to_cost.n ? t(`Oldest: ${ago(dr.to_cost.oldest_days, t)}`, `Terlama: ${ago(dr.to_cost.oldest_days, t)}`) : t("All costed", "Semua sudah"))}
        {tile("awaited", t("Quotes awaited", "Menunggu supplier"), String(dr.quotes_awaited.n),
          t(`${dr.quotes_awaited.overdue} waiting 5+ days`, `${dr.quotes_awaited.overdue} menunggu 5+ hari`))}
        {tile("to-order", t("Jobs to order", "Job untuk dipesan"), String(dr.jobs_to_order.n), t("No supplier PO yet", "Belum ada PO supplier"))}
        {tile("no-wo", t("No work order", "Tanpa work order"), String(dr.missing_wo.n),
          t(`${dr.missing_wo.red} already in production`, `${dr.missing_wo.red} sudah produksi`))}
        {tile("picks", t("Pick from stock", "Ambil dari stok"), String(dr.picks.n), t("Open pick lists", "Pick list terbuka"))}
        {tile("turnaround", t("Avg cost turnaround", "Rata-rata waktu hitung"), k.turnaround_days != null ? dur(k.turnaround_days) : "—",
          t(`${k.turnaround_n} costed · 30 days`, `${k.turnaround_n} dihitung · 30 hari`),
          { delta: turnDelta && Math.abs(turnDelta) * 24 >= 1 ? `${dur(Math.abs(turnDelta))} ${t(turnDelta > 0 ? "faster" : "slower", turnDelta > 0 ? "lebih cepat" : "lebih lambat")}` : null, good: (turnDelta ?? 0) > 0 })}
        {tile("open-pos", t("Supplier POs open", "PO supplier terbuka"), String(k.open_pos),
          t(`${rp(k.open_pos_value)} not yet received`, `${rp(k.open_pos_value)} belum diterima`))}
        {tile("arriving", t("Arriving this week", "Tiba minggu ini"), String(k.arriving_week),
          t(`${k.arriving_week_late} late vs the customer's date`, `${k.arriving_week_late} terlambat vs tanggal pelanggan`))}
      </div>

      {active === "to-cost" && <ToCost d={d} />}
      {active === "awaited" && <Awaited d={d} />}
      {active === "to-order" && <ToOrder d={d} />}
      {active === "no-wo" && <NoWo d={d} />}
      {active === "picks" && <Picks d={d} />}
      {active === "turnaround" && <Turnaround d={d} />}
      {active === "open-pos" && <OpenPos d={d} />}
      {active === "arriving" && <Arriving d={d} />}
    </div>
  );
}

const code = "font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap";

function Count({ n, en, id, span }: { n: number; en: string; id: string; span: number }) {
  const t = useT();
  return <td className={td} colSpan={span}>{t(`${n} ${en}`, `${n} ${id}`)}</td>;
}

// ─── Requests to cost ────────────────────────────────────────────────────────

function ToCost({ d }: { d: Detail }) {
  const t = useT();
  const rows = d.to_cost;
  const [shown, more] = useCap(rows);
  return (
    <Panel title={t("Price requests to cost", "Permintaan harga untuk dihitung")}
      sub={t("Sent by sales, waiting for purchasing’s cost. Oldest first.", "Dikirim sales, menunggu harga dari purchasing. Terlama di atas.")}
      right={<Pill tone="red">{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("Nothing to cost. All caught up.", "Tidak ada yang perlu dihitung.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Request", "Permintaan")}</th><th className={th}>{t("Sales", "Sales")}</th>
          <th className={clsx(th, "text-right")}>{t("Lines", "Baris")}</th><th className={clsx(th, "text-right")}>{t("Waiting", "Menunggu")}</th><th className={th}></th>
        </>} foot={<Count n={rows.length} en="requests" id="permintaan" span={5} />}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.number}</Link></td>
              <td className={td}>{r.rep ?? "—"}</td>
              <td className={clsx(td, num)}>{r.lines}</td>
              <td className={clsx(td, "text-right")}><Pill tone={(r.days ?? 0) >= 2 ? "red" : (r.days ?? 0) >= 1 ? "amber" : "ink"}>
                {(r.days ?? 0) >= 1 ? ago(r.days, t) : `${r.hours} ${t("h", "j")}`}</Pill></td>
              <td className={clsx(td, "text-right")}><Link to={r.link} className="btn-primary px-2.5 py-1 text-xs">{t("Cost it", "Hitung")}</Link></td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Supplier quotes awaited ─────────────────────────────────────────────────

function Awaited({ d }: { d: Detail }) {
  const t = useT();
  const rows = d.awaited;
  const [shown, more] = useCap(rows);
  return (
    <Panel title={t("Supplier quotes awaited", "Menunggu harga supplier")}
      sub={t("Price requests sent to suppliers with no price back yet. Red after 5 days.", "Permintaan harga ke supplier yang belum dijawab. Merah setelah 5 hari.")}
      right={<Pill tone="amber">{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("No open requests to suppliers.", "Tidak ada permintaan terbuka.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Request", "Permintaan")}</th><th className={th}>Supplier</th>
          <th className={clsx(th, "text-right")}>{t("Waiting", "Menunggu")}</th>
        </>} foot={<Count n={rows.length} en="requests" id="permintaan" span={3} />}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.number}</Link></td>
              <td className={td}>{r.supplier ?? "—"}</td>
              <td className={clsx(td, "text-right")}><Pill tone={(r.days ?? 0) >= 5 ? "red" : "ink"}>{ago(r.days, t)}</Pill></td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Jobs to order ───────────────────────────────────────────────────────────

function ToOrder({ d }: { d: Detail }) {
  const t = useT();
  const rows = d.jobs_to_order;
  const [shown, more] = useCap(rows);
  const c = d.show_customer;
  return (
    <Panel title={t("Jobs to order", "Job untuk dipesan")}
      sub={t("Won jobs before production with no supplier PO yet (jobs filled fully from stock are left out).",
        "Job menang sebelum produksi yang belum punya PO supplier (job yang seluruhnya dari stok tidak termasuk).")}
      right={<Pill tone="red">{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("Every job is ordered.", "Semua job sudah dipesan.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Job", "Job")}</th>{c && <th className={th}>{t("Customer", "Pelanggan")}</th>}
          <th className={th}>{t("Stage", "Tahap")}</th><th className={th}>{t("Why", "Alasan")}</th>
          <th className={clsx(th, "text-right")}>{t("Waiting", "Menunggu")}</th>
        </>} foot={<Count n={rows.length} en="jobs" id="job" span={c ? 5 : 4} />}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.code}</Link></td>
              {c && <td className={td}>{r.customer ?? "—"}</td>}
              <td className={td}><StageText s={r.status} /></td>
              <td className={clsx(td, "text-ink-600")}>{r.why}</td>
              <td className={clsx(td, "text-right")}><Pill tone={(r.days ?? 0) >= 3 ? "red" : "ink"}>{ago(r.days, t)}</Pill></td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Projects missing work orders ────────────────────────────────────────────

function NoWo({ d }: { d: Detail }) {
  const t = useT();
  const [sp, setSp] = useSearchParams();
  const show = (sp.get("show") ?? "all") as "all" | "red" | "amber" | "grey";
  const all = d.missing_wo;
  const rows = all.filter((r) => show === "all" || r.level === show);
  const [shown, more] = useCap(rows);
  const n = (lv: string) => all.filter((r) => r.level === lv).length;
  const c = d.show_customer;
  return (
    <Panel title={t("Projects missing work orders", "Proyek tanpa work order")}
      sub={t("Red: already in production, QC or packaging with no work order. Amber: ready to confirm delivery. Grey: blocked, and why.",
        "Merah: sudah produksi, QC, atau pengemasan tanpa work order. Kuning: siap konfirmasi kirim. Abu-abu: tertahan, dan alasannya.")}
      right={<Pill tone="red">{all.length}</Pill>}>
      <div className="mb-3">
        <Chips value={show} onChange={(v) => { const x = new URLSearchParams(sp); x.set("show", v); setSp(x, { replace: true }); }}
          options={[{ v: "all", label: t(`All ${all.length}`, `Semua ${all.length}`) },
            { v: "red", label: t(`In production ${n("red")}`, `Sudah produksi ${n("red")}`) },
            { v: "amber", label: t(`Ready ${n("amber")}`, `Siap ${n("amber")}`) },
            { v: "grey", label: t(`Blocked ${n("grey")}`, `Tertahan ${n("grey")}`) }]} />
      </div>
      {rows.length === 0 ? <Empty>{t("Every job has its work order.", "Semua job punya work order.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Job", "Job")}</th>{c && <th className={th}>{t("Customer", "Pelanggan")}</th>}
          <th className={th}>{t("Stage", "Tahap")}</th><th className={th}>{t("Problem", "Masalah")}</th><th className={th}>{t("Next step", "Langkah")}</th>
        </>} foot={<Count n={rows.length} en="jobs" id="job" span={c ? 5 : 4} />}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.code}</Link></td>
              {c && <td className={td}>{r.customer ?? "—"}</td>}
              <td className={td}><StageText s={r.status} /></td>
              <td className={td}><Pill tone={r.level === "red" ? "red" : r.level === "amber" ? "amber" : "ink"}>{r.why}</Pill></td>
              <td className={clsx(td, "text-brand-700 font-medium whitespace-nowrap")}>{t(r.action, ACTION[r.action] ?? r.action)} →</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Pick from stock ─────────────────────────────────────────────────────────

function Picks({ d }: { d: Detail }) {
  const t = useT();
  const rows = d.picks;
  const [shown, more] = useCap(rows);
  const c = d.show_customer;
  return (
    <Panel title={t("Open pick lists", "Pick list terbuka")}
      sub={t("Work orders to pull parts from our own stock, not yet completed. Longest open first.",
        "Work order untuk mengambil part dari stok sendiri, belum selesai. Paling lama di atas.")}
      right={<Pill tone="emerald">{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("No open pick lists.", "Tidak ada pick list terbuka.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Pick list", "Pick list")}</th><th className={th}>{t("Job", "Job")}</th>
          {c && <th className={th}>{t("Customer", "Pelanggan")}</th>}
          <th className={clsx(th, "text-right")}>{t("Open for", "Terbuka")}</th>
        </>} foot={<Count n={rows.length} en="pick lists" id="pick list" span={c ? 4 : 3} />}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.code}</Link></td>
              <td className={clsx(td, "font-mono text-xs")}>{r.project ?? "—"}</td>
              {c && <td className={td}>{r.customer ?? "—"}</td>}
              <td className={clsx(td, "text-right")}><Pill tone={(r.days ?? 0) >= 3 ? "amber" : "ink"}>{ago(r.days, t)}</Pill></td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Cost turnaround ─────────────────────────────────────────────────────────

function Turnaround({ d }: { d: Detail }) {
  const t = useT();
  const dur = useDur();
  const rows = d.turnaround;
  const [shown, more] = useCap(rows);
  const avg = d.kpis.turnaround_days;
  return (
    <Panel title={t("Price requests costed in the last 30 days", "Permintaan harga yang dihitung 30 hari terakhir")}
      sub={t("Time from the request arriving to purchasing setting the cost. The tile is the average of these rows.",
        "Waktu dari permintaan masuk sampai purchasing menetapkan harga. Angka di kotak adalah rata-rata baris ini.")}
      right={avg != null ? <Pill tone="brand">{t("Average", "Rata-rata")} {dur(avg)}</Pill> : undefined}>
      {rows.length === 0 ? <Empty>{t("Nothing costed in the last 30 days.", "Belum ada yang dihitung 30 hari terakhir.")}</Empty> : (
        <Table head={<>
          <th className={th}>{t("Request", "Permintaan")}</th><th className={th}>{t("Sales", "Sales")}</th>
          <th className={clsx(th, "text-right")}>{t("Lines", "Baris")}</th>
          <th className={th}>{t("Requested", "Diminta")}</th><th className={th}>{t("Costed", "Dihitung")}</th>
          <th className={clsx(th, "text-right")}>{t("Took", "Waktu")}</th>
        </>} foot={<>
          <Count n={rows.length} en="requests · average" id="permintaan · rata-rata" span={5} />
          <td className={clsx(td, num)}>{avg != null ? dur(avg) : "—"}</td>
        </>}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.number}</Link></td>
              <td className={td}>{r.rep ?? "—"}</td>
              <td className={clsx(td, num)}>{r.lines}</td>
              <td className={clsx(td, "whitespace-nowrap")}>{day(r.requested)}</td>
              <td className={clsx(td, "whitespace-nowrap")}>{day(r.costed)}</td>
              <td className={clsx(td, num)}>{dur(r.days_taken)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Open supplier POs ───────────────────────────────────────────────────────

function OpenPos({ d }: { d: Detail }) {
  const t = useT();
  const rows = d.open_pos;
  const [shown, more] = useCap(rows);
  return (
    <Panel title={t("Supplier POs not yet received", "PO supplier yang belum diterima")}
      sub={t("Open or waiting for approval. Foreign-currency POs are converted at the PO’s own rate. Soonest ETA first.",
        "Terbuka atau menunggu persetujuan. PO valuta asing dikonversi dengan kurs di PO-nya. ETA terdekat di atas.")}
      right={<Pill tone="brand">{rp(d.kpis.open_pos_value)}</Pill>}>
      {rows.length === 0 ? <Empty>{t("No open supplier POs.", "Tidak ada PO supplier terbuka.")}</Empty> : (
        <Table head={<>
          <th className={th}>PO</th><th className={th}>Supplier</th><th className={th}>{t("For", "Untuk")}</th>
          <th className={th}>Status</th><th className={th}>ETA</th>
          <th className={clsx(th, "text-right")}>{t("Amount", "Jumlah")}</th><th className={clsx(th, "text-right")}>{t("In rupiah", "Dalam rupiah")}</th>
        </>} foot={<>
          <Count n={rows.length} en="POs" id="PO" span={6} />
          <td className={clsx(td, num)}>{rp(d.kpis.open_pos_value)}</td>
        </>}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.number}</Link></td>
              <td className={td}>{r.supplier ?? "—"}</td>
              <td className={clsx(td, "font-mono text-xs")}>{r.projects.join(", ")}</td>
              <td className={td}><Pill tone={r.status === "pending_approval" ? "amber" : "ink"}>
                {r.status === "pending_approval" ? t("Awaiting approval", "Menunggu persetujuan") : t("Open", "Terbuka")}</Pill></td>
              <td className={clsx(td, "whitespace-nowrap")}>{r.eta ? day(r.eta) : t("No ETA", "Tanpa ETA")}</td>
              <td className={clsx(td, num, "text-ink-500")}>{r.currency} {r.total.toLocaleString("id-ID", { maximumFractionDigits: 2 })}</td>
              <td className={clsx(td, num)}>{rp(r.value_idr)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

// ─── Arriving ────────────────────────────────────────────────────────────────

function Arriving({ d }: { d: Detail }) {
  const t = useT();
  const [sp, setSp] = useSearchParams();
  const span = (sp.get("span") ?? "week") as "week" | "three";
  const rows = span === "week" ? d.arriving_week : d.shipments;
  const [shown, more] = useCap(rows);
  return (
    <Panel title={span === "week" ? t("Arriving in the next 7 days", "Tiba dalam 7 hari") : t("Due in the next 3 weeks, or overdue", "Jatuh tempo 3 minggu ke depan, atau sudah lewat")}
      sub={t("Red: ETA passed, or the supplier arrives after the date promised to the customer. Grey: no ETA yet.",
        "Merah: ETA lewat, atau supplier tiba setelah tanggal yang dijanjikan ke pelanggan. Abu-abu: belum ada ETA.")}
      right={<Pill tone={d.kpis.arriving_week_late ? "red" : "brand"}>{rows.length}</Pill>}>
      <div className="mb-3">
        <Chips value={span} onChange={(v) => { const x = new URLSearchParams(sp); x.set("span", v); setSp(x, { replace: true }); }}
          options={[{ v: "week", label: t(`This week ${d.arriving_week.length}`, `Minggu ini ${d.arriving_week.length}`) },
            { v: "three", label: t(`3 weeks and overdue ${d.shipments.length}`, `3 minggu dan terlambat ${d.shipments.length}`) }]} />
      </div>
      {rows.length === 0 ? <Empty>{t("Nothing arriving in this window.", "Tidak ada yang tiba di rentang ini.")}</Empty> : (
        <Table head={<>
          <th className={th}>PO</th><th className={th}>Supplier</th><th className={th}>{t("For", "Untuk")}</th>
          <th className={th}>ETA</th><th className={th}>{t("Status", "Status")}</th>
        </>} foot={<Count n={rows.length} en="shipments" id="kiriman" span={5} />}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.number}</Link></td>
              <td className={td}>{r.supplier ?? "—"}</td>
              <td className={clsx(td, "font-mono text-xs")}>{r.projects.join(", ")}</td>
              <td className={clsx(td, "whitespace-nowrap")}>{r.eta ? day(r.eta) : "—"}</td>
              <td className={td}><Pill tone={r.level === "red" ? "red" : r.level === "grey" ? "amber" : "emerald"}>{r.note}</Pill></td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}
