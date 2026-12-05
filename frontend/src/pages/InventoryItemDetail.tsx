/**
 * One stock item, and every movement that made its count.
 *
 * The inventory list says how many; this says why. Each line names the
 * document that moved the count — the purchase order it was received on, the
 * delivery order that took it out, a hand adjustment — with the balance the
 * shelf held after it, so a surprising figure can be traced to the paper.
 */
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Boxes, Loader2, AlertCircle } from "lucide-react";
import clsx from "clsx";
import { api } from "@/api/client";
import { useT, locale } from "@/store/lang";
import { money } from "@/lib/money";
import { ItemAccounts } from "@/components/ItemAccounts";

interface Movement {
  id: string; at: string; delta: number; balance: number; reason: string;
  reference: string | null; reference_kind: string | null; link: string | null;
  by: string | null; notes: string | null;
}
interface History {
  item: {
    id: string; sku: string; name: string; category: string | null; uom: string;
    unit_cost: number | null; cost_currency: string | null;
    cost_fx_rate: number | null; unit_cost_idr: number | null;
    current_stock: number; reorder_point: number; location: string | null;
    held?: number; free?: number;
    supplier_hint: string | null; notes: string | null; stock_status: string;
    aliases?: { sku?: string; name?: string }[];
  };
  movements: Movement[];
  ledger_total: number;
  in_step: boolean;
  on_order?: OnOrder[];
  /** Held on the shelf for jobs until their delivery order. */
  holds?: { project_id: string | null; project_code: string | null;
            price_request_id?: string | null; price_request_number?: string | null;
            line_no: number | null;
            qty: number; delivered: number; outstanding: number; since: string }[];
}
interface OnOrder {
  po_id: string; po_number: string; po_status: string; supplier: string | null;
  eta: string | null; ordered: number; received: number; outstanding: number;
  state: "on_order" | "short";
}

const REASON: Record<string, [string, string]> = {
  gr_sync: ["Received", "Diterima"],
  po_in: ["Ordered (old rule)", "Dipesan (aturan lama)"],
  po_in_reversed: ["Order withdrawn", "Pesanan ditarik"],
  do_out: ["Delivered out", "Dikirim keluar"],
  do_out_reversed: ["Delivery withdrawn", "Pengiriman ditarik"],
  adjust: ["Adjustment", "Penyesuaian"],
  opening: ["Opening balance", "Saldo awal"],
  merge: ["Duplicate merged in", "Duplikat digabung"],
};

export default function InventoryItemPage() {
  const { id } = useParams<{ id: string }>();
  const t = useT();
  const q = useQuery({
    queryKey: ["inventory-history", id],
    queryFn: () => api.get(`/inventory/${id}/history`).then((r) => r.data as History),
    enabled: !!id,
  });

  if (q.isLoading) {
    return <div className="card p-10 text-center text-sm muted flex items-center justify-center gap-2">
      <Loader2 size={14} className="animate-spin" /> {t("Loading…", "Memuat…")}</div>;
  }
  if (q.error || !q.data) {
    return <div className="card p-10 text-center">
      <AlertCircle size={26} className="mx-auto text-amber-500" />
      <div className="mt-2 font-semibold">{t("Item not found", "Barang tidak ditemukan")}</div>
      <Link to="/inventory" className="btn-ghost mt-3 inline-flex"><ArrowLeft size={14} /> {t("Back to inventory", "Kembali ke inventori")}</Link>
    </div>;
  }
  const { item, movements } = q.data;
  const fmtQty = (n: number) => new Intl.NumberFormat("id-ID", { maximumFractionDigits: 4 }).format(n);

  return (
    <div className="space-y-5">
      <Link to="/inventory" className="inline-flex items-center gap-1 text-sm text-ink-500 hover:text-brand-700">
        <ArrowLeft size={14} /> {t("All inventory", "Semua inventori")}
      </Link>

      <div className="card p-6 space-y-4">
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-xs uppercase tracking-wider muted">
              <Boxes size={13} className="text-brand-600" /> {t("Stock item", "Barang stok")}
              <span className="font-mono normal-case tracking-normal">{item.sku}</span>
            </div>
            <div className="text-xl font-semibold mt-0.5">{item.name}</div>
            <div className="text-xs muted mt-0.5">
              {[item.category, item.location, item.supplier_hint].filter(Boolean).join(" · ") || "—"}
            </div>
            {(item.aliases ?? []).length > 0 && (
              <div className="text-xs muted mt-1">
                {t("Also known as (merged in):", "Juga dikenal sebagai (digabung):")}{" "}
                {(item.aliases ?? []).map((a) =>
                  [a.sku, a.name].filter(Boolean).join(" ")).join(" · ")}
              </div>
            )}
          </div>
          <div className="flex gap-6 text-right">
            <div>
              <div className="text-[10px] uppercase muted tracking-wider">{t("In stock", "Stok")}</div>
              <div className={clsx("text-2xl font-semibold tabular-nums",
                item.current_stock < 0 ? "text-red-700" : "")}>
                {fmtQty(item.current_stock)} <span className="text-sm font-normal muted">{item.uom}</span>
              </div>
              {!!item.held && (
                <div className="text-xs tabular-nums">
                  <span className="text-teal-700">{fmtQty(item.held)} {t("held", "ditahan")}</span>
                  <span className="muted"> · {fmtQty(item.free ?? 0)} {t("free", "bebas")}</span>
                </div>
              )}
            </div>
            {item.unit_cost != null && (
              <div>
                <div className="text-[10px] uppercase muted tracking-wider">{t("Unit cost", "Harga satuan")}</div>
                <div className="text-lg font-semibold tabular-nums">{money(item.unit_cost, item.cost_currency)}</div>
                {item.cost_currency && item.cost_currency !== "IDR" && (
                  <div className="text-xs muted tabular-nums">
                    {item.unit_cost_idr != null
                      ? `≈ ${money(item.unit_cost_idr, "IDR")} @ ${item.cost_fx_rate}`
                      : t("no rate on the order yet", "kurs belum diisi di PO")}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
        {!q.data.in_step && (
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            {t(`The movements below add up to ${fmtQty(q.data.ledger_total)}, not ${fmtQty(item.current_stock)}. Inventory → Reconcile brings the figure back in line with them.`,
               `Pergerakan di bawah berjumlah ${fmtQty(q.data.ledger_total)}, bukan ${fmtQty(item.current_stock)}. Inventori → Rekonsiliasi menyelaraskan angkanya.`)}
          </div>
        )}
      </div>

      {id && <ItemAccounts itemId={id} />}

      {/* Ordered and not on the shelf yet. Not stock: it joins the count when
          it is received. A PO received or closed under what it ordered says
          how much never came. */}
      {/* Held for jobs: on the shelf, but promised until their delivery
          order takes it out. */}
      {(q.data.holds ?? []).length > 0 && (
        <div className="card overflow-hidden">
          <div className="px-5 py-3 border-b border-ink-100 font-semibold">
            {t("Held — for a job until its delivery order, or for a price request until the customer orders", "Ditahan — untuk proyek sampai surat jalannya, atau untuk permintaan harga sampai pelanggan memesan")}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-ink-50/60">
                <tr>
                  <th className="th">{t("For", "Untuk")}</th>
                  <th className="th text-right">{t("Taken", "Diambil")}</th>
                  <th className="th text-right">{t("Delivered", "Terkirim")}</th>
                  <th className="th text-right">{t("Still held", "Masih ditahan")}</th>
                  <th className="th">{t("Since", "Sejak")}</th>
                </tr>
              </thead>
              <tbody>
                {(q.data.holds ?? []).map((h) => (
                  <tr key={(h.project_id ?? h.price_request_id ?? "") + (h.line_no ?? "")} className="border-t border-ink-100">
                    <td className="td font-mono text-xs">
                      {h.project_id ? (
                        <Link to={`/projects/${h.project_id}`} className="text-brand-700 hover:underline">
                          {h.project_code ?? h.project_id.slice(0, 8)}
                        </Link>
                      ) : (
                        <Link to={`/price-requests?open=${h.price_request_id}`} className="text-brand-700 hover:underline"
                              title={t("Held on the price request — moves onto the job when the customer's PO is approved",
                                       "Ditahan di permintaan harga — pindah ke proyek saat PO pelanggan disetujui")}>
                          {h.price_request_number ?? (h.price_request_id ?? "").slice(0, 8)}
                        </Link>
                      )}
                    </td>
                    <td className="td text-right tabular-nums">{fmtQty(h.qty)}</td>
                    <td className="td text-right tabular-nums">{fmtQty(h.delivered)}</td>
                    <td className="td text-right tabular-nums font-semibold text-teal-700">{fmtQty(h.outstanding)}</td>
                    <td className="td muted">{new Date(h.since).toLocaleDateString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {(q.data.on_order ?? []).length > 0 && (
        <div className="card overflow-hidden">
          <div className="px-5 py-3 border-b border-ink-100 font-semibold">
            {t("On order — not received yet", "Dalam pesanan — belum diterima")}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-ink-50/60">
                <tr>
                  <th className="th">{t("Purchase order", "PO pembelian")}</th>
                  <th className="th">{t("Supplier", "Pemasok")}</th>
                  <th className="th text-right">{t("Ordered", "Dipesan")}</th>
                  <th className="th text-right">{t("Received", "Diterima")}</th>
                  <th className="th text-right">{t("Not received", "Belum diterima")}</th>
                  <th className="th">{t("Status", "Status")}</th>
                </tr>
              </thead>
              <tbody>
                {(q.data.on_order ?? []).map((o) => (
                  <tr key={o.po_id} className="border-t border-ink-100">
                    <td className="td font-mono text-xs">
                      <Link to={`/purchase-orders/${o.po_id}`} className="text-brand-700 hover:underline">
                        {o.po_number}
                      </Link>
                    </td>
                    <td className="td">{o.supplier ?? "—"}</td>
                    <td className="td text-right tabular-nums">{fmtQty(o.ordered)}</td>
                    <td className="td text-right tabular-nums">{fmtQty(o.received)}</td>
                    <td className="td text-right tabular-nums font-semibold">{fmtQty(o.outstanding)}</td>
                    <td className="td">
                      {o.state === "on_order" ? (
                        <span className="chip bg-brand-50 text-brand-700">
                          {o.received > 0 ? t("Partly received", "Diterima sebagian")
                                          : t("Not received", "Belum diterima")}
                          {o.eta && <> · {t("ETA", "Perkiraan")} {new Date(o.eta).toLocaleDateString()}</>}
                        </span>
                      ) : (
                        <span className="chip bg-amber-50 text-amber-800">
                          {t(`Short — ${fmtQty(o.outstanding)} never arrived`,
                             `Kurang — ${fmtQty(o.outstanding)} tidak datang`)}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100 font-semibold">
          {t("History", "Riwayat")} <span className="chip bg-ink-100 text-ink-600 ml-1">{movements.length}</span>
        </div>
        {movements.length === 0 ? (
          <div className="p-6 text-sm muted">
            {t("Nothing has moved this item yet — stock enters when a purchase order is received.",
               "Belum ada pergerakan — stok masuk saat PO pembelian diterima.")}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-ink-50/60">
                <tr>
                  <th className="th">{t("When", "Kapan")}</th>
                  <th className="th">{t("What", "Apa")}</th>
                  <th className="th">{t("Document", "Dokumen")}</th>
                  <th className="th text-right">{t("In / out", "Masuk / keluar")}</th>
                  <th className="th text-right">{t("Balance", "Saldo")}</th>
                  <th className="th">{t("By", "Oleh")}</th>
                  <th className="th">{t("Notes", "Catatan")}</th>
                </tr>
              </thead>
              <tbody>
                {movements.map((m) => {
                  const label = REASON[m.reason] ?? [m.reason, m.reason];
                  return (
                    <tr key={m.id} className="border-t border-ink-100 align-top">
                      <td className="td muted whitespace-nowrap">{new Date(m.at).toLocaleString(locale())}</td>
                      <td className="td">{t(label[0], label[1])}</td>
                      <td className="td font-mono text-xs">
                        {m.link
                          ? <Link to={m.link} className="text-brand-700 hover:underline">{m.reference}</Link>
                          : (m.reference ?? "—")}
                      </td>
                      <td className={clsx("td text-right tabular-nums font-semibold",
                        m.delta > 0 ? "text-emerald-700" : m.delta < 0 ? "text-red-700" : "")}>
                        {m.delta > 0 ? "+" : ""}{fmtQty(m.delta)}
                      </td>
                      <td className="td text-right tabular-nums">{fmtQty(m.balance)}</td>
                      <td className="td muted">{m.by ?? "—"}</td>
                      <td className="td text-xs muted">{m.notes ?? ""}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
