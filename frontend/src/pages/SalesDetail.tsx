/**
 * Rincian Penjualan Bersih Barang per Pelanggan — finance's report from
 * Accurate, on this system's own invoices.
 *
 * Per customer, per item, invoice line by invoice line: quantity, net sales
 * (before PPN, after the invoice's discount), HPP and gross profit, with
 * "Total dari …" under every item and customer — the layout finance already
 * reads in Accurate, so the two can be laid side by side while both are in
 * use. The server works the figures out (services/sales_detail); this page
 * only lays them out, and the PDF/Excel exports print the same thing.
 */
import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, FileSpreadsheet, FileText, Loader2, Search } from "lucide-react";
import clsx from "clsx";
import { api } from "@/api/client";
import { downloadFile } from "@/lib/download";
import { useT } from "@/store/lang";

interface Row {
  invoice_id: string; number: string; date: string; note: string | null; type: string;
  qty: number; uom: string | null; sales: number; cost: number; profit: number;
  cost_source: "po" | "item" | "pr" | null; unit_cost: number | null;
  /** The supplier POs the cost came from. */
  cost_ref?: string[];
}
interface Item { code: string | null; name: string; rows: Row[]; qty: number; sales: number; cost: number; profit: number }
interface Cust { customer_id: string; code: string | null; name: string; items: Item[]; qty: number; sales: number; cost: number; profit: number }
interface Report {
  from: string; to: string; customers: Cust[];
  totals: { qty: number; sales: number; cost: number; profit: number };
  margin_pct: number | null; uncosted_lines: number; invoices: number;
}

const BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"];
const tgl = (s: string) => { const d = new Date(s + "T00:00:00"); return `${String(d.getDate()).padStart(2, "0")} ${BULAN[d.getMonth()]} ${d.getFullYear()}`; };
const n2 = (v: number) => new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v || 0);
const idr = (v: number) => "Rp " + new Intl.NumberFormat("id-ID").format(Math.round(v || 0));
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

const SOURCE: Record<string, [string, string]> = {
  po: ["HPP from the job's supplier PO", "HPP dari PO pemasok proyek"],
  item: ["HPP from the item's stock card (no supplier PO on the job)", "HPP dari kartu stok (tidak ada PO pemasok di proyek)"],
  pr: ["HPP from purchasing's costing on the price request", "HPP dari kalkulasi purchasing di permintaan harga"],
};

export default function SalesDetailPage() {
  const t = useT();
  const today = new Date();
  const [from, setFrom] = useState(iso(new Date(today.getFullYear(), today.getMonth(), 1)));
  const [to, setTo] = useState(iso(today));
  const [customer, setCustomer] = useState("");
  const [q, setQ] = useState("");
  const [detail, setDetail] = useState(true);
  const params = { from, to, ...(customer ? { customer_id: customer } : {}), ...(q.trim() ? { q: q.trim() } : {}) };

  const rep = useQuery({
    queryKey: ["sales-detail", params],
    queryFn: () => api.get("/finance/reports/sales-detail", { params }).then((r) => r.data as Report),
  });
  // Who bought in the window, for the customer picker — the same window
  // without the customer filter, so picking one doesn't empty the list.
  const all = useQuery({
    queryKey: ["sales-detail", { from, to }],
    queryFn: () => api.get("/finance/reports/sales-detail", { params: { from, to } }).then((r) => r.data as Report),
  });
  const buyers = useMemo(() => (all.data?.customers ?? []).map((c) => ({ id: c.customer_id, label: `${c.code ?? "—"} · ${c.name}` })), [all.data]);
  const d = rep.data;
  const file = `penjualan-per-pelanggan-${from}-${to}`;

  return (
    <div className="space-y-4">
      <header className="space-y-1">
        <div className="overline">{t("Finance · sales", "Keuangan · penjualan")}</div>
        <h1 className="section-title">Rincian Penjualan Bersih Barang per Pelanggan</h1>
        <p className="text-sm muted">
          {t("Per customer, per item, invoice by invoice: quantity, net sales before PPN, HPP and gross profit.",
             "Per pelanggan, per barang, per faktur: kuantitas, penjualan bersih sebelum PPN, HPP, dan laba kotor.")}
        </p>
      </header>

      <div className="card p-4 flex flex-wrap items-end gap-3">
        <label className="block">
          <span className="label">{t("From", "Dari tanggal")}</span>
          <input type="date" className="input" value={from} max={to} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <label className="block">
          <span className="label">{t("To", "s/d tanggal")}</span>
          <input type="date" className="input" value={to} min={from} onChange={(e) => setTo(e.target.value)} />
        </label>
        <label className="block min-w-[14rem]">
          <span className="label">{t("Customer", "Pelanggan")}</span>
          <select className="input" value={customer} onChange={(e) => setCustomer(e.target.value)}>
            <option value="">{t("All customers", "Semua pelanggan")}</option>
            {buyers.map((b) => <option key={b.id} value={b.id}>{b.label}</option>)}
          </select>
        </label>
        <label className="block flex-1 min-w-[12rem]">
          <span className="label">{t("Item", "Barang")}</span>
          <span className="relative block">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-400" />
            <input className="input pl-8" value={q} onChange={(e) => setQ(e.target.value)}
              placeholder={t("Code or name", "Kode atau nama barang")} />
          </span>
        </label>
        <label className="flex items-center gap-2 text-sm pb-2">
          <input type="checkbox" checked={detail} onChange={(e) => setDetail(e.target.checked)} />
          {t("Show invoice lines", "Tampilkan rincian faktur")}
        </label>
        <div className="flex gap-2 ml-auto">
          <button className="btn-ghost" onClick={() => downloadFile("/finance/reports/sales-detail/export.pdf", `${file}.pdf`, params)}>
            <FileText size={14} /> PDF</button>
          <button className="btn-ghost" onClick={() => downloadFile("/finance/reports/sales-detail/export.xlsx", `${file}.xlsx`, params)}>
            <FileSpreadsheet size={14} /> Excel</button>
        </div>
      </div>

      {d && (
        <div className="grid gap-3 grid-cols-2 lg:grid-cols-4">
          <Fig k={t("Net sales", "Penjualan bersih")} v={idr(d.totals.sales)} s={`${d.invoices} ${t("invoices", "faktur")}`} />
          <Fig k={t("HPP", "Harga pokok penjualan")} v={idr(d.totals.cost)} />
          <Fig k={t("Gross profit", "Laba kotor")} v={idr(d.totals.profit)} tone="ok" />
          <Fig k={t("Gross margin", "Margin kotor")} v={d.margin_pct != null ? `${d.margin_pct}%` : "—"} />
        </div>
      )}
      {d && d.uncosted_lines > 0 && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900 flex items-start gap-2">
          <AlertCircle size={15} className="mt-0.5 shrink-0" />
          {t(`${d.uncosted_lines} line${d.uncosted_lines === 1 ? "" : "s"} have no cost on any supplier PO, stock card or price request, so their HPP shows 0 and their profit is overstated. They are marked below.`,
             `${d.uncosted_lines} baris tidak punya harga pokok di PO pemasok, kartu stok, maupun permintaan harga, sehingga HPP-nya 0 dan labanya terlalu tinggi. Ditandai di bawah.`)}
        </div>
      )}

      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100 text-center">
          <div className="font-serif text-lg font-bold">Rincian Penjualan Bersih Barang per Pelanggan</div>
          <div className="text-sm font-semibold">Dari {tgl(from)} s/d {tgl(to)}</div>
        </div>
        {rep.isLoading ? (
          <div className="p-10 flex justify-center"><Loader2 className="animate-spin" /></div>
        ) : rep.isError ? (
          <div className="p-6 text-sm text-red-700">{(rep.error as any)?.response?.data?.errors?.[0]?.message ?? t("The report could not be built.", "Laporan gagal dibuat.")}</div>
        ) : !d?.customers.length ? (
          <div className="p-10 text-center text-sm muted">
            {t("No approved invoices in this period.", "Tidak ada faktur yang disetujui pada periode ini.")}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm min-w-[980px]">
              <thead className="bg-ink-50/60 text-[11px] uppercase tracking-wider text-ink-600">
                <tr>
                  <th className="px-3 py-2 text-left">No. Detil</th>
                  <th className="px-3 py-2 text-left">Tanggal detil</th>
                  <th className="px-3 py-2 text-left">Keterangan Detil</th>
                  <th className="px-3 py-2 text-left">Tipe Faktur</th>
                  <th className="px-3 py-2 text-right">Kuantitas</th>
                  <th className="px-3 py-2 text-right">Nilai Penjualan</th>
                  <th className="px-3 py-2 text-right">Harga Pokok Penj.</th>
                  <th className="px-3 py-2 text-right">Laba kotor</th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {d.customers.map((c) => (
                  <Fragment key={c.customer_id}>
                    <tr className="border-t-2 border-ink-200 bg-brand-50/50">
                      <td className="px-3 py-1.5 font-semibold font-mono">{c.code ?? "—"}</td>
                      <td className="px-3 py-1.5 font-semibold" colSpan={7}>{c.name}</td>
                    </tr>
                    {c.items.map((it) => (
                      <Fragment key={(it.code ?? "") + it.name}>
                        <tr className="border-t border-ink-100">
                          <td className="pl-6 pr-3 py-1.5 font-mono text-xs">{it.code ?? "—"}</td>
                          <td className="px-3 py-1.5" colSpan={7}>{it.name}</td>
                        </tr>
                        {detail && it.rows.map((r, i) => (
                          <tr key={r.invoice_id + i} className="text-ink-700">
                            <td className="pl-10 pr-3 py-1">
                              <Link to={`/invoices/${r.invoice_id}`} className="font-mono text-xs text-brand-700 hover:underline">{r.number}</Link>
                            </td>
                            <td className="px-3 py-1 whitespace-nowrap">{tgl(r.date)}</td>
                            <td className="px-3 py-1 text-xs muted">{r.note ?? ""}</td>
                            <td className="px-3 py-1 text-xs">{r.type}</td>
                            <td className="px-3 py-1 text-right whitespace-nowrap">{n2(r.qty)}{r.uom ? <span className="muted text-xs"> {r.uom}</span> : null}</td>
                            <td className="px-3 py-1 text-right">{n2(r.sales)}</td>
                            <td className="px-3 py-1 text-right whitespace-nowrap">
                              {r.cost_source == null && r.qty > 0 ? (
                                <span className="chip text-[10px] bg-amber-50 text-amber-800 mr-1" title={t("No cost found", "Harga pokok tidak ditemukan")}>{t("no cost", "tanpa HPP")}</span>
                              ) : r.cost_source && r.cost_source !== "po" ? (
                                <span className="text-[10px] muted mr-1" title={t(SOURCE[r.cost_source][0], SOURCE[r.cost_source][1])}>
                                  {r.cost_source === "item" ? t("stock", "stok") : "PR"}</span>
                              ) : null}
                              <span title={r.cost_source === "po" && r.unit_cost != null
                                ? `${n2(r.unit_cost)} / ${r.uom ?? t("unit", "unit")} · ${(r.cost_ref ?? []).join(", ")}`
                                : r.unit_cost != null ? `${n2(r.unit_cost)} / ${r.uom ?? t("unit", "unit")}` : undefined}>
                                {n2(r.cost)}</span>
                            </td>
                            <td className={clsx("px-3 py-1 text-right", r.profit < 0 && "text-red-700")}>{n2(r.profit)}</td>
                          </tr>
                        ))}
                        <Total label={`Total dari ${it.code ?? it.name}`} x={it} indent />
                      </Fragment>
                    ))}
                    <Total label={`Total dari ${c.code ?? c.name}`} x={c} />
                  </Fragment>
                ))}
                <Total label="Total" x={d.totals} grand />
              </tbody>
            </table>
          </div>
        )}
      </div>
      <p className="text-xs muted max-w-3xl">
        {t("Counts invoices finance has approved, by issue date. Net sales are before PPN and after the invoice's discount. Down-payment invoices aren't item sales; the goods count when the final invoice is issued. HPP is what the job's supplier PO paid for the item, else its stock-card cost, else the price request's costing.",
           "Menghitung faktur yang sudah disetujui keuangan, menurut tanggal faktur. Penjualan bersih sebelum PPN dan setelah diskon faktur. Faktur uang muka bukan penjualan barang; barang dihitung saat faktur pelunasan terbit. HPP adalah harga yang dibayar di PO pemasok proyek untuk barang itu, jika tidak ada dari kartu stok, jika tidak ada dari kalkulasi permintaan harga.")}
      </p>
    </div>
  );
}

function Total({ label, x, indent, grand }: { label: string; x: { qty: number; sales: number; cost: number; profit: number }; indent?: boolean; grand?: boolean }) {
  return (
    <tr className={clsx("font-semibold", grand ? "border-t-4 border-double border-ink-300 bg-ink-50/60" : indent ? "" : "bg-ink-50/40")}>
      <td className={clsx("py-1.5 pr-3", indent ? "pl-6" : "pl-3")} colSpan={4}>{label}</td>
      {[x.qty, x.sales, x.cost, x.profit].map((v, i) => (
        <td key={i} className={clsx("px-3 py-1.5 text-right border-t border-ink-300", i === 3 && v < 0 && "text-red-700")}>{n2(v)}</td>
      ))}
    </tr>
  );
}

function Fig({ k, v, s, tone }: { k: string; v: string; s?: string; tone?: "ok" }) {
  return (
    <div className="card p-4">
      <div className="text-[11px] uppercase tracking-wider muted">{k}</div>
      <div className={clsx("text-xl font-semibold tabular-nums mt-0.5", tone === "ok" && "text-emerald-700")}>{v}</div>
      {s && <div className="text-xs muted">{s}</div>}
    </div>
  );
}
