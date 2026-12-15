// The lists behind "My day". Every figure on the salesperson's home opens here
// and the list adds up to it (one endpoint serves both, from the same lists).
//
//   /my/:list   followups · won · with-customer · going-cold · requests · drafts · awaiting · jobs · replacements
import clsx from "clsx";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import { api } from "@/api/client";
import { useT } from "@/store/lang";
import { Empty, Kpi, Panel, Pill, ago, rp } from "@/components/dash/DashKit";
import { Row, StageText, Table, day, num, td, th, useCap } from "@/components/dash/ListKit";
import { FollowupRow, shortDate, type SalesHome } from "@/pages/dashboards/salesHome";

const TABS = ["followups", "won", "with-customer", "going-cold", "requests", "drafts", "awaiting", "jobs", "replacements"] as const;
type Tab = typeof TABS[number];
const code = "font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap";

export default function MyDetail() {
  const t = useT();
  const { list } = useParams();
  const active: Tab = (TABS as readonly string[]).includes(list ?? "") ? list as Tab : "followups";
  const q = useQuery({ queryKey: ["sales-home"], queryFn: () => api.get("/dashboard/sales").then((r) => r.data as SalesHome) });
  const d = q.data;
  if (q.isLoading) return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  if (!d) return <div className="card p-6 text-sm text-red-700">{t("Couldn't load these lists.", "Gagal memuat daftar ini.")}</div>;
  const s = d.stages;
  const tile = (x: Tab, label: string, value: string, foot: string) =>
    <Kpi key={x} to={`/my/${x}`} active={active === x} label={label} value={value} foot={foot} />;

  return (
    <div className="space-y-5">
      <div>
        <Link to="/" className="inline-flex items-center gap-1 text-sm text-brand-700 hover:underline"><ArrowLeft size={14} /> {t("My day", "Hari ini")}</Link>
        <h1 className="text-2xl font-semibold tracking-tight mt-1">{t("Behind my figures", "Di balik angka saya")}</h1>
        <p className="text-sm muted">{t("Each figure from My day, with the rows it counts. They match your line on the director’s page.",
          "Setiap angka dari Hari ini, dengan baris-baris yang dihitungnya. Sama dengan baris Anda di halaman direktur.")}</p>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
        {tile("followups", t("Follow-ups today", "Tindak lanjut hari ini"), String(d.followups.length), t(`${d.done_today} done today`, `${d.done_today} selesai hari ini`))}
        {tile("won", t("Won this month", "Menang bulan ini"), rp(s.won.value),
          d.target.pct != null ? t(`${d.target.pct}% of target · ${s.won.n} jobs`, `${d.target.pct}% target · ${s.won.n} job`) : t(`${s.won.n} jobs`, `${s.won.n} job`))}
        {tile("with-customer", t("With customer", "Di pelanggan"), rp(s.with_customer.value), t(`${s.with_customer.n} quotes`, `${s.with_customer.n} penawaran`))}
        {tile("going-cold", t("Going cold", "Mendingin"), rp(d.going_cold_value), t(`${d.going_cold.length} quotes · ${d.cold} cold`, `${d.going_cold.length} penawaran · ${d.cold} dingin`))}
        {tile("requests", t("Price requests", "Permintaan harga"), String(s.requests.n), t(`${s.requests.ready} ready to quote`, `${s.requests.ready} siap ditawarkan`))}
        {tile("drafts", t("Drafts", "Draf"), String(s.drafts.n), rp(s.drafts.value))}
        {tile("awaiting", t("Awaiting approval", "Menunggu persetujuan"), String(s.awaiting.n), rp(s.awaiting.value))}
        {tile("jobs", t("Jobs in progress", "Job berjalan"), String(d.jobs.length),
          t(`${d.jobs.filter((j) => j.late_days != null).length} late`, `${d.jobs.filter((j) => j.late_days != null).length} terlambat`))}
        {tile("replacements", t("Replacements due", "Waktunya diganti"), String(d.replacements.length), t("next 3 weeks or overdue", "3 minggu ke depan atau lewat"))}
      </div>

      {active === "followups" && (
        <Panel title={t("Today’s follow-ups", "Tindak lanjut hari ini")}
          sub={t("Quotes going cold, your reminders due, priced requests to quote, invoices due within 7 days. A customer you’ve logged contact with today leaves the list until tomorrow.",
            "Penawaran mendingin, pengingat Anda, permintaan yang sudah ada harga, faktur jatuh tempo dalam 7 hari. Pelanggan yang sudah Anda catat kontaknya hari ini keluar dari daftar sampai besok.")}>
          {d.followups.length === 0 ? <Empty>{t("Nobody needs you right now.", "Tidak ada yang perlu dihubungi sekarang.")}</Empty>
            : <div className="divide-y divide-ink-100">{d.followups.map((f) => <FollowupRow key={f.customer_id} f={f} />)}</div>}
        </Panel>
      )}
      {active === "won" && <WonList d={d} />}
      {active === "with-customer" && <QuoteList rows={d.with_customer} title={t("Quotes with the customer", "Penawaran di pelanggan")}
        sub={t("Approved or sent. Longest without contact first. This is your open pipeline.", "Disetujui atau terkirim. Paling lama tanpa kontak di atas. Inilah pipeline terbuka Anda.")} contact />}
      {active === "going-cold" && <QuoteList rows={d.going_cold} title={t("Quotes going cold", "Penawaran mendingin")}
        sub={t("No logged contact for 14+ days (red: 30+). Log a call or message on the customer to reset the clock.", "Tanpa kontak tercatat 14+ hari (merah: 30+). Catat telepon atau pesan di pelanggan untuk mengulang hitungan.")} contact />}
      {active === "drafts" && <QuoteList rows={d.drafts} title={t("Draft quotations", "Draf penawaran")}
        sub={t("Started, not yet sent for approval.", "Sudah dibuat, belum diajukan untuk persetujuan.")} />}
      {active === "awaiting" && <QuoteList rows={d.awaiting} title={t("Waiting for the director", "Menunggu direktur")}
        sub={t("Sent for approval. Days since the last change.", "Sudah diajukan. Hari sejak perubahan terakhir.")} />}
      {active === "requests" && <Requests d={d} />}
      {active === "jobs" && <Jobs d={d} />}
      {active === "replacements" && <Replacements d={d} />}
    </div>
  );
}

function WonList({ d }: { d: SalesHome }) {
  const t = useT();
  const rows = d.won;
  return (
    <Panel title={t("Jobs won this month", "Job menang bulan ini")}
      sub={t("By the date on the customer’s PO, for your customers.", "Menurut tanggal PO pelanggan, untuk pelanggan Anda.")}
      right={<Pill tone="brand">{rp(d.stages.won.value)}</Pill>}>
      {rows.length === 0 ? <Empty>{t("No jobs won yet this month.", "Belum ada job menang bulan ini.")}</Empty> : (
        <Table head={<><th className={th}>{t("PO date", "Tgl PO")}</th><th className={th}>Job</th><th className={th}>{t("Customer", "Pelanggan")}</th>
          <th className={th}>{t("Stage", "Tahap")}</th><th className={clsx(th, "text-right")}>{t("Value", "Nilai")}</th></>}
          foot={<><td className={td} colSpan={4}>{t(`${rows.length} jobs`, `${rows.length} job`)}</td><td className={clsx(td, num)}>{rp(d.stages.won.value)}</td></>}>
          {rows.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={clsx(td, "whitespace-nowrap")}>{day(r.date)}</td>
              <td className={td}><Link to={r.link} className={code}>{r.code}</Link></td>
              <td className={td}>{r.customer ?? "—"}</td>
              <td className={td}><StageText s={r.status} /></td>
              <td className={clsx(td, num)}>{rp(r.value)}</td>
            </Row>
          ))}
        </Table>
      )}
    </Panel>
  );
}

function QuoteList({ rows, title, sub, contact }: { rows: SalesHome["drafts"]; title: string; sub: string; contact?: boolean }) {
  const t = useT();
  const total = rows.reduce((a, r) => a + r.total, 0);
  const [shown, more] = useCap(rows);
  return (
    <Panel title={title} sub={sub} right={<Pill tone="brand">{rp(total)}</Pill>}>
      {rows.length === 0 ? <Empty>{t("Nothing here.", "Kosong.")}</Empty> : (
        <Table head={<><th className={th}>{t("Quotation", "Penawaran")}</th><th className={th}>{t("Customer", "Pelanggan")}</th>
          <th className={clsx(th, "text-right")}>{contact ? t("Since contact", "Sejak kontak") : t("Waiting", "Menunggu")}</th>
          <th className={clsx(th, "text-right")}>{t("Value", "Nilai")}</th></>}
          foot={<><td className={td} colSpan={3}>{t(`${rows.length} quotations`, `${rows.length} penawaran`)}</td><td className={clsx(td, num)}>{rp(total)}</td></>}>
          {shown.map((r) => (
            <Row key={r.id} to={r.link}>
              <td className={td}><Link to={r.link} className={code}>{r.number}</Link></td>
              <td className={td}>{r.customer}</td>
              <td className={clsx(td, "text-right")}><Pill tone={contact ? (r.days >= 30 ? "red" : r.days >= 14 ? "amber" : "ink") : "ink"}>{ago(r.days, t)}</Pill></td>
              <td className={clsx(td, num)}>{rp(r.total)}</td>
            </Row>
          ))}
        </Table>
      )}
      {more}
    </Panel>
  );
}

function Requests({ d }: { d: SalesHome }) {
  const t = useT();
  const rows = d.requests;
  const state: Record<string, [string, string, "brand" | "ink" | "amber"]> = {
    approved: ["Ready to quote", "Siap ditawarkan", "brand"],
    pending_director: ["Sell price with director", "Harga jual di direktur", "amber"],
    pending_purchasing: ["With purchasing", "Di purchasing", "ink"],
  };
  return (
    <Panel title={t("Price requests not yet quoted", "Permintaan harga yang belum jadi penawaran")}
      sub={t("Sent to purchasing and not turned into a quotation yet. Ready to quote: the sell price is set.", "Sudah dikirim ke purchasing dan belum jadi penawaran. Siap ditawarkan: harga jual sudah ditetapkan.")}
      right={<Pill tone="brand">{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("No open price requests.", "Tidak ada permintaan harga terbuka.")}</Empty> : (
        <Table head={<><th className={th}>{t("Request", "Permintaan")}</th><th className={th}>{t("Customer", "Pelanggan")}</th>
          <th className={th}>{t("Where it is", "Posisi")}</th><th className={clsx(th, "text-right")}>{t("Lines", "Baris")}</th>
          <th className={clsx(th, "text-right")}>{t("Waiting", "Menunggu")}</th></>}
          foot={<td className={td} colSpan={5}>{t(`${rows.length} requests`, `${rows.length} permintaan`)}</td>}>
          {rows.map((r) => {
            const s = state[r.status] ?? [r.state, r.state, "ink"];
            return (
              <Row key={r.id} to={r.link}>
                <td className={td}><Link to={r.link} className={code}>{r.number}</Link></td>
                <td className={td}>{r.customer}</td>
                <td className={td}><Pill tone={s[2]}>{t(s[0], s[1])}</Pill></td>
                <td className={clsx(td, num)}>{r.lines}</td>
                <td className={clsx(td, "text-right")}>{ago(r.days, t)}</td>
              </Row>
            );
          })}
        </Table>
      )}
    </Panel>
  );
}

function Jobs({ d }: { d: SalesHome }) {
  const t = useT();
  const rows = d.jobs;
  return (
    <Panel title={t("My jobs in progress", "Job saya yang berjalan")}
      sub={t("Won jobs not yet delivered. Late: the date promised to the customer has passed. Late first.", "Job menang yang belum dikirim. Telat: tanggal janji ke pelanggan sudah lewat. Yang telat di atas.")}
      right={<Pill tone="brand">{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("No jobs in progress.", "Tidak ada job yang berjalan.")}</Empty> : (
        <Table head={<><th className={th}>Job</th><th className={th}>{t("Customer", "Pelanggan")}</th><th className={th}>{t("Stage", "Tahap")}</th>
          <th className={th}>{t("Promised", "Dijanjikan")}</th><th className={th}>{t("Status", "Status")}</th><th className={clsx(th, "text-right")}>{t("Value", "Nilai")}</th></>}
          foot={<td className={td} colSpan={6}>{t(`${rows.length} jobs`, `${rows.length} job`)}</td>}>
          {rows.map((j) => (
            <Row key={j.id} to={j.link}>
              <td className={td}><Link to={j.link} className={code}>{j.code}</Link></td>
              <td className={td}>{j.customer}</td>
              <td className={td}><StageText s={j.status} /></td>
              <td className={clsx(td, "whitespace-nowrap")}>{j.promised ? day(j.promised) : "—"}</td>
              <td className={td}>{j.late_days != null ? <Pill tone="red">{t(`${j.late_days} d late`, `telat ${j.late_days} hari`)}</Pill>
                : j.supplier_late ? <Pill tone="amber">{t("Supplier arrives after the promised date", "Supplier tiba setelah tanggal janji")}</Pill>
                : <Pill tone="emerald">{t("On track", "Sesuai jadwal")}</Pill>}</td>
              <td className={clsx(td, num)}>{rp(j.value)}</td>
            </Row>
          ))}
        </Table>
      )}
    </Panel>
  );
}

function Replacements({ d }: { d: SalesHome }) {
  const t = useT();
  const rows = d.replacements;
  return (
    <Panel title={t("Installed parts due for replacement", "Part terpasang yang waktunya diganti")}
      sub={t("From the installed parts on your customers: last change plus its life. Due in the next 3 weeks, or already past.",
        "Dari part terpasang di pelanggan Anda: tanggal ganti terakhir ditambah umurnya. Jatuh tempo 3 minggu ke depan, atau sudah lewat.")}
      right={<Pill tone="amber">{rows.length}</Pill>}>
      {rows.length === 0 ? <Empty>{t("Nothing due. Parts need a life and a last-change date to show here.", "Tidak ada. Part perlu umur dan tanggal ganti terakhir agar muncul di sini.")}</Empty> : (
        <Table head={<><th className={th}>{t("Part", "Part")}</th><th className={th}>{t("Where", "Di mana")}</th><th className={th}>{t("Customer", "Pelanggan")}</th>
          <th className={th}>{t("Life", "Umur")}</th><th className={th}>{t("Last changed", "Terakhir diganti")}</th><th className={th}>{t("Due", "Jatuh tempo")}</th><th className={th}></th></>}
          foot={<td className={td} colSpan={7}>{t(`${rows.length} parts`, `${rows.length} part`)}</td>}>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className={clsx(td, "font-medium")}>{r.part}</td>
              <td className={td}>{r.station}</td>
              <td className={td}><Link to={`/customers/${r.customer_id}`} className="text-brand-700 hover:underline">{r.customer}</Link></td>
              <td className={td}>{r.life}</td>
              <td className={clsx(td, "whitespace-nowrap")}>{shortDate(r.last_change)}</td>
              <td className={td}><Pill tone={r.days_to_due < 0 ? "red" : "amber"}>{shortDate(r.due)}</Pill></td>
              <td className={clsx(td, "text-right")}><Link to={r.link} className="btn-primary px-2.5 py-1 text-xs whitespace-nowrap">{t("Price request", "Permintaan harga")}</Link></td>
            </tr>
          ))}
        </Table>
      )}
    </Panel>
  );
}
