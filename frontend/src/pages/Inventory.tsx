import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Package, Plus, Search, AlertTriangle, CheckCircle2, ShoppingCart, Loader2,
  Pencil, ArrowDownUp, Boxes, Wrench, Trash2, RefreshCw, Filter, Combine, Hash,
} from "lucide-react";
import clsx from "clsx";
import { Link, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { money } from "@/lib/money";
import { UnitSelect } from "@/components/UnitSelect";
import { Modal } from "@/components/Modal";
import { InventoryItemForm } from "@/components/forms/InventoryItemForm";
import { AdjustStockForm } from "@/components/forms/AdjustStockForm";
import { InventoryMergePanel } from "@/components/InventoryMergePanel";
import { SkuRecodePanel } from "@/components/SkuRecodePanel";
import { CURRENCIES, money as fmtMoney } from "@/lib/currency";
import { useAuthStore } from "@/store/auth";
import { T, useT, t as tt } from "@/store/lang";

interface Item {
  id: string;
  sku: string;
  name: string;
  category: string | null;
  uom: string;
  unit_cost: number | null;
  cost_currency?: string | null;
  cost_fx_rate?: number | null;
  unit_cost_idr?: number | null;
  current_stock: number;
  /** Held for jobs until their delivery order, and what is left free. */
  held?: number;
  free?: number;
  reorder_point: number;
  reorder_qty: number;
  location: string | null;
  supplier_hint: string | null;
  link: string | null;
  is_active: boolean;
  stock_status: "ok" | "low" | "out";
  // Ordered and not yet on the shelf: still coming, and short (a PO
  // received or closed under what it ordered).
  on_order?: number;
  short?: number;
}

// How many rows to fetch at a time. Comfortably more than this company's
// catalogue today, so nobody meets the pager until it earns its keep.
const PAGE = 200;

const idr = (n: number) => new Intl.NumberFormat("id-ID").format(Math.round(n || 0));

const STATUS_META: Record<Item["stock_status"], { label: string; tone: string; Icon: any }> = {
  ok:  { label: "In stock",  tone: "bg-emerald-50 text-emerald-700 ring-emerald-200", Icon: CheckCircle2 },
  low: { label: "Low",       tone: "bg-amber-50 text-amber-700 ring-amber-200",       Icon: AlertTriangle },
  out: { label: "Out",       tone: "bg-red-50 text-red-700 ring-red-200",             Icon: AlertTriangle },
};

export default function InventoryPage() {
  const qc = useQueryClient();
  const nav = useNavigate();
  const user = useAuthStore((s) => s.user);
  const canEdit = user && (user.role === "admin" || user.role === "director");
  const canAdd = user && ["purchasing", "admin", "manager", "director"].includes(user.role);
  const isDirector = user?.role === "director";
  const [openReconcile, setOpenReconcile] = useState(false);
  const [openMerge, setOpenMerge] = useState(false);
  const [openRecode, setOpenRecode] = useState(false);
  // What stock cost us is procurement's figure. Admin run the customer side
  // and sales quote the sell price — neither is shown the buy price
  // anywhere else in the app, and the server sends them null for it, so the
  // column comes out rather than rendering "Rp 0" over a hidden number.
  const showCost = !!user && !["admin", "sales"].includes(user.role);
  // Purchasing places the order, so their request names the supplier: the
  // row's Order button asks for one first instead of filing straight away.
  const mustPickSupplier = user?.role === "purchasing";
  const [orderFor, setOrderFor] = useState<Item | null>(null);

  const [q, setQ] = useState("");
  // One status at a time, the way the other lists filter: "needs
  // attention" is the old low-stock checkbox (low or out together).
  const [statusFilter, setStatusFilter] = useState<"" | "attention" | "ok" | "low" | "out">("");
  const [category, setCategory] = useState("");
  const t = useT();
  const [openNew, setOpenNew] = useState(false);
  const [openBulk, setOpenBulk] = useState(false);
  const [openRequest, setOpenRequest] = useState(false);
  const [editing, setEditing] = useState<Item | null>(null);
  const [adjusting, setAdjusting] = useState<Item | null>(null);

  // A page at a time. The catalogue gains a SKU for every purchase-order
  // line, so "load them all and filter in the browser" stops being free.
  const [shown, setShown] = useState(PAGE);
  useEffect(() => { setShown(PAGE); }, [q, statusFilter, category]);
  const items = useQuery({
    queryKey: ["inventory", q, statusFilter, category, shown],
    queryFn: () => api.get("/inventory", {
      params: {
        q: q || undefined,
        only_low: statusFilter === "attention" || undefined,
        stock_status: ["ok", "low", "out"].includes(statusFilter) ? statusFilter : undefined,
        category: category || undefined,
        limit: shown,
      },
    }).then((r) => r.data as { items: Item[]; total: number; dropped?: string[] }),
    // Keep the rows on screen while the next page loads.
    placeholderData: (prev, prevQuery) =>
      prevQuery?.queryKey[1] === q && prevQuery?.queryKey[2] === statusFilter
        && prevQuery?.queryKey[3] === category ? prev : undefined,
  });
  const categories = useQuery({
    queryKey: ["inventory-categories"],
    queryFn: () => api.get("/inventory/categories").then((r) => r.data as string[]),
    staleTime: 5 * 60_000,
  });
  const filtering = !!(q.trim() || statusFilter || category);
  const rows = items.data?.items ?? [];
  const total = items.data?.total ?? 0;

  // The three figures at the top describe the whole catalogue, so they come
  // from the database rather than from whatever is on screen.
  const stats = useQuery({
    queryKey: ["inventory-summary"],
    queryFn: () => api.get("/inventory/summary").then((r) => r.data as {
      tracked: number; low: number; out: number;
      needs_attention: number; stock_value: number | null;
    }),
  });

  const order = useMutation({
    mutationFn: ({ id, qty, supplierId }: { id: string; qty?: number; supplierId?: string }) =>
      api.post(`/inventory/${id}/request-order`, { qty: qty ?? null, supplier_id: supplierId || null })
        .then((r) => r.data),
    onSuccess: (data: any) => {
      qc.invalidateQueries({ queryKey: ["inventory"] });
      setOrderFor(null);
      announceRequest(data, user?.role, nav);
    },
    onError: (e: any) => {
      alert(e?.response?.data?.errors?.[0]?.message ?? "Could not create order");
    },
  });

  const lowCount = stats.data?.needs_attention ?? 0;
  const totalValue = stats.data?.stock_value ?? 0;

  return (
    <div className="space-y-5">
      <div className="flex items-end justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight flex items-center gap-2">
            <Package size={22} className="text-brand-600" /> {T("Inventory")}</h1>
          <p className="text-sm muted">
            {T("Check what's in stock before promising delivery. Need more? Click \"Request order\" to raise a purchase request.")}</p>
        </div>
        <div className="flex gap-2">
          <button className="btn-primary" onClick={() => setOpenRequest(true)}>
            <ShoppingCart size={14} /> {T("Request order")}</button>
          {canAdd && (
            <button className="btn-ghost" onClick={() => setOpenBulk(true)}>
              <Plus size={14} /> {T("New item")}</button>
          )}
          {canAdd && (
            <button className="btn-ghost" onClick={() => setOpenReconcile(true)}>
              <RefreshCw size={14} /> {T("Check against the paperwork")}</button>
          )}
          {/* Director only, like deleting records — the server holds the rule. */}
          {isDirector && (
            <button className="btn-ghost" onClick={() => setOpenMerge(true)}>
              <Combine size={14} /> {t("Merge duplicates", "Gabungkan duplikat")}</button>
          )}
          {isDirector && (
            <button className="btn-ghost" onClick={() => setOpenRecode(true)}>
              <Hash size={14} /> {t("Reorganize codes", "Rapikan kode")}</button>
          )}
        </div>
      </div>

      {openReconcile && (
        <ReconcilePanel isDirector={!!isDirector} onClose={() => setOpenReconcile(false)} />
      )}
      {openMerge && <InventoryMergePanel onClose={() => setOpenMerge(false)} />}
      {openRecode && <SkuRecodePanel onClose={() => setOpenRecode(false)} />}

      {/* Stat strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
        <Card label={T("Items tracked")} value={String(stats.data?.tracked ?? 0)} Icon={Boxes} tone="brand" />
        <Card label={T("Low / out of stock")} value={String(lowCount)} Icon={AlertTriangle}
              tone={lowCount > 0 ? "amber" : "emerald"} />
        {showCost && (
          <Card label={T("Total stock value")} value={`Rp ${idr(totalValue)}`} Icon={Wrench} tone="violet" />
        )}
      </div>

      {/* Toolbar */}
      <div className="card p-3 flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[220px]">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-400" />
          <input value={q} onChange={(e) => setQ(e.target.value)}
            aria-label={t("Search inventory", "Cari inventaris")}
            placeholder={T("Search by SKU or name…")} className="input pl-9" />
        </div>
        <select value={statusFilter} aria-label={T("Status")}
          onChange={(e) => setStatusFilter(e.target.value as typeof statusFilter)}
          className="input max-w-[200px]">
          <option value="">{t("All statuses", "Semua status")}</option>
          <option value="attention">{t("Low or out of stock", "Menipis atau habis")}</option>
          <option value="ok">{t("In stock", "Tersedia")}</option>
          <option value="low">{t("Low", "Menipis")}</option>
          <option value="out">{t("Out of stock", "Habis")}</option>
        </select>
        {(categories.data ?? []).length > 0 && (
          <select value={category} aria-label={T("Category")}
            onChange={(e) => setCategory(e.target.value)}
            className="input max-w-[200px]">
            <option value="">{t("All categories", "Semua kategori")}</option>
            {(categories.data ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        )}
        <div className="text-xs muted tabular-nums">
          <Filter size={12} className="inline mr-1" />
          {items.data ? total : "…"} {t("of", "dari")} {stats.data?.tracked ?? "…"} {t("items", "barang")}
        </div>
        {/* A word no part matches is skipped, not allowed to empty the list —
            and said, so nobody reads the results as matching it. */}
        {!!items.data?.dropped?.length && ((d) => (
          <div className="basis-full text-xs text-amber-800">
            {t(`No part has ${d.map((w) => `“${w}”`).join(", ")} — showing results without ${d.length === 1 ? "it" : "them"}`, `Tidak ada barang dengan ${d.map((w) => `“${w}”`).join(", ")} — hasil tanpa kata itu`)}
          </div>
        ))(items.data.dropped)}
      </div>

      {/* Table */}
      <div className="card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-ink-50/60">
              <tr>
                <th className="th">{T("SKU")}</th>
                <th className="th">{T("Name")}</th>
                <th className="th">{T("Category")}</th>
                <th className="th text-right">{T("Stock")}</th>
                <th className="th text-right">{T("Reorder at")}</th>
                {showCost && <th className="th text-right">{T("Unit cost")}</th>}
                <th className="th">{T("Status")}</th>
                <th className="th text-right">{T("Actions")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((i) => {
                const M = STATUS_META[i.stock_status];
                return (
                  <tr key={i.id} className="tr-hover border-t border-ink-100">
                    <td className="td font-mono text-xs">{i.sku}</td>
                    <td className="td">
                      <div className="font-medium">
                        {/* Each item has its own page: what moved its count, and why. */}
                        <Link to={`/inventory/${i.id}`} className="hover:underline text-brand-800">
                          {i.name}
                        </Link>
                        {i.link && (
                          <a href={i.link} target="_blank" rel="noreferrer noopener"
                            className="ml-1.5 text-brand-700 hover:underline text-xs font-normal">
                            {T("link")}
                          </a>
                        )}
                      </div>
                      {i.location && <div className="text-[11px] muted">📍 {i.location}</div>}
                    </td>
                    <td className="td muted">{i.category ?? "—"}</td>
                    <td className="td text-right tabular-nums font-semibold">
                      {i.current_stock} <span className="muted text-xs">{i.uom}</span>
                      {!!i.held && (
                        <div className="text-[11px] font-normal">
                          <span className="text-teal-700">{i.held} {t("held", "ditahan")}</span>
                          <span className="muted"> · {i.free} {t("free", "bebas")}</span>
                        </div>
                      )}
                      {!!i.on_order && (
                        <div className="text-[11px] font-normal text-brand-700"
                          title={t("Ordered, not received yet", "Sudah dipesan, belum diterima")}>
                          +{i.on_order} {t("on order", "dipesan")}
                        </div>
                      )}
                      {!!i.short && (
                        <div className="text-[11px] font-normal text-amber-700"
                          title={t("Received less than was ordered", "Diterima kurang dari pesanan")}>
                          {i.short} {t("short", "kurang")}
                        </div>
                      )}
                    </td>
                    <td className="td text-right tabular-nums muted">
                      {i.reorder_point} {i.uom}
                    </td>
                    {showCost && (
                      <td className="td text-right tabular-nums">
                        {/* The price in the currency it was bought in, and in
                            rupiah beside it when that is a different one. */}
                        <div>{money(i.unit_cost, i.cost_currency)}</div>
                        {i.cost_currency && i.cost_currency !== "IDR" && (
                          <div className="text-[11px] muted">
                            {i.unit_cost_idr != null ? `≈ ${money(i.unit_cost_idr, "IDR")}` : T("no rate yet")}
                          </div>
                        )}
                      </td>
                    )}
                    <td className="td">
                      <span className={clsx("chip ring-1", M.tone)}>
                        <M.Icon size={11} /> {T(M.label)}
                      </span>
                    </td>
                    <td className="td text-right">
                      <div className="inline-flex gap-1 flex-wrap justify-end">
                        {i.stock_status !== "ok" ? (
                          <button
                            className="btn-primary"
                            disabled={order.isPending}
                            onClick={() => mustPickSupplier ? setOrderFor(i) : order.mutate({ id: i.id })}
                            title={`Create PR for ${i.reorder_qty || "?"} ${i.uom}`}
                          >
                            {order.isPending ? <Loader2 size={13} className="animate-spin" /> : <ShoppingCart size={13} />}
                            {T("Request order")}</button>
                        ) : (
                          <button
                            className="btn-ghost"
                            onClick={() => mustPickSupplier ? setOrderFor(i) : order.mutate({ id: i.id })}
                            title={T("Reorder even though stock is OK")}
                          >
                            <ShoppingCart size={13} /> {T("Order")}</button>
                        )}
                        {canEdit && (
                          <button className="btn-ghost"
                            onClick={() => setAdjusting(i)}
                            title={T("Adjust stock")}>
                            <ArrowDownUp size={13} />
                          </button>
                        )}
                        {/* Purchasing keeps a part's price and code current. */}
                        {(canEdit || user?.role === "purchasing") && (
                          <button className="btn-ghost"
                            onClick={() => { setEditing(i); setOpenNew(true); }}
                            title={T("Edit item")}>
                            <Pencil size={13} />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
              {!rows.length && (
                <tr>
                  <td colSpan={8} className="td text-center muted py-12">
                    {items.isLoading
                      ? T("Loading…")
                      : filtering
                      ? t("No items match your search.", "Tidak ada barang yang cocok dengan pencarian Anda.")
                      : T("No inventory items yet.")}
                    {canEdit && !items.isLoading && !filtering && (
                      <> {T("Click")}{" "}<b>{T("+ New item")}</b> {T("to add one.")}</>
                    )}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {total > rows.length && (
          <div className="px-5 py-3 border-t border-ink-100 flex items-center justify-between gap-3 flex-wrap">
            <span className="text-xs muted">
              {T("Showing")} {rows.length} {T("of")} {total}
            </span>
            <button className="btn-ghost" disabled={items.isFetching}
              onClick={() => setShown((n) => n + PAGE)}>
              {items.isFetching ? T("Loading…") : T("Load more")}
            </button>
          </div>
        )}
      </div>

      <Modal
        open={openNew}
        onClose={() => setOpenNew(false)}
        title={editing ? "Edit item" : "New inventory item"}
        subtitle={editing ? `${editing.sku} · ${editing.name}` : "Add a stockable part, consumable, or material."}
        size="lg"
      >
        <InventoryItemForm initial={editing} onClose={() => setOpenNew(false)} />
      </Modal>

      <Modal
        open={!!adjusting}
        onClose={() => setAdjusting(null)}
        title={T("Adjust stock")}
        subtitle={T("Record stock in / out with a reason.")}
        size="md"
      >
        {adjusting && <AdjustStockForm item={adjusting} onClose={() => setAdjusting(null)} />}
      </Modal>

      <Modal
        open={openBulk}
        onClose={() => setOpenBulk(false)}
        title={T("Add inventory items")}
        subtitle={isDirector
          ? "Add one or more items. They're created immediately."
          : "Add one or more items. Each batch is sent to the director for approval before it becomes stock."}
        size="lg"
      >
        <BulkAddForm isDirector={!!isDirector} onClose={() => setOpenBulk(false)} />
      </Modal>

      <Modal
        open={openRequest}
        onClose={() => setOpenRequest(false)}
        title={T("Request order")}
        subtitle={T("Raise a purchase request for materials — even ones not stocked yet. Purchasing picks it up.")}
        size="lg"
      >
        <RequestOrderForm showCost={showCost} mustPickSupplier={mustPickSupplier}
          onClose={() => setOpenRequest(false)} />
      </Modal>

      <Modal
        open={!!orderFor}
        onClose={() => setOrderFor(null)}
        title={tt("Order from which supplier?", "Pesan dari pemasok mana?")}
        subtitle={orderFor ? `${orderFor.sku} · ${orderFor.name}` : undefined}
      >
        {orderFor && (
          <ItemOrderForm item={orderFor} pending={order.isPending}
            onCancel={() => setOrderFor(null)}
            onSubmit={(qty, supplierId) => order.mutate({ id: orderFor.id, qty, supplierId })} />
        )}
      </Modal>
    </div>
  );
}

function BulkAddForm({ isDirector, onClose }: { isDirector: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  type Row = {
    sku: string; name: string; category: string; uom: string;
    unit_cost: string; current_stock: string; reorder_point: string; reorder_qty: string;
  };
  const blank = (): Row => ({
    sku: "", name: "", category: "", uom: "pcs",
    unit_cost: "", current_stock: "", reorder_point: "", reorder_qty: "",
  });
  const [rows, setRows] = useState<Row[]>([blank()]);
  const [err, setErr] = useState<string | null>(null);
  const [importWarn, setImportWarn] = useState<string[]>([]);

  const update = (i: number, k: keyof Row, v: string) =>
    setRows(rows.map((r, idx) => (idx === i ? { ...r, [k]: v } : r)));

  const importFile = useMutation({
    mutationFn: (f: File) => {
      const fd = new FormData();
      fd.append("file", f);
      return api.post("/inventory/parse-file", fd).then((r) => r.data);
    },
    onSuccess: (data: any) => {
      const parsed: Row[] = (data.items ?? []).map((it: any) => ({
        sku: "", name: it.name ?? "", category: it.category ?? "", uom: it.uom ?? "pcs",
        unit_cost: String(it.unit_cost ?? ""), current_stock: String(it.current_stock ?? ""),
        reorder_point: "", reorder_qty: "",
      }));
      setImportWarn(data.warnings ?? []);
      // Replace empty starter rows; otherwise append the imported lines.
      const hasContent = rows.some((r) => r.sku.trim() || r.name.trim());
      setRows(parsed.length ? (hasContent ? [...rows, ...parsed] : parsed) : rows);
      if (!parsed.length) setErr("No rows could be read from that file — add them manually.");
    },
    onError: (e: any) =>
      setErr(e?.response?.data?.errors?.[0]?.message
        ?? e?.response?.data?.detail ?? "Could not read that file."),
  });

  const save = useMutation({
    mutationFn: () => api.post("/inventory/bulk", {
      items: rows
        .filter((r) => r.sku.trim() && r.name.trim())
        .map((r) => ({
          sku: r.sku.trim(), name: r.name.trim(),
          category: r.category.trim() || null, uom: r.uom.trim() || "pcs",
          unit_cost: parseFloat(r.unit_cost || "0"),
          current_stock: parseFloat(r.current_stock || "0"),
          reorder_point: parseFloat(r.reorder_point || "0"),
          reorder_qty: parseFloat(r.reorder_qty || "0"),
        })),
    }).then((r) => r.data),
    onSuccess: (data: any) => {
      qc.invalidateQueries({ queryKey: ["inventory"] });
      onClose();
      if (data.pending_approval) {
        alert(`Submitted ${data.count} item(s) for director approval.`);
      } else {
        const made = data.created_skus?.length ?? 0;
        const skip = data.skipped_skus?.length ?? 0;
        alert(`Added ${made} item(s).` + (skip ? ` Skipped ${skip} duplicate SKU(s).` : ""));
      }
    },
    onError: (e: any) =>
      setErr(e?.response?.data?.errors?.[0]?.message
        ?? e?.response?.data?.detail ?? "Could not save items."),
  });

  function attempt() {
    setErr(null);
    if (!rows.some((r) => r.sku.trim() && r.name.trim())) {
      setErr("Add at least one item with a SKU and a name.");
      return;
    }
    save.mutate();
  }

  return (
    <form onSubmit={(e) => { e.preventDefault(); attempt(); }} className="space-y-3">
      <div className="overflow-x-auto">
        <table className="w-full text-sm min-w-[680px]">
          <thead>
            <tr className="text-[10px] uppercase text-ink-500 text-left">
              <th className="pb-1 pr-2">{T("SKU *")}</th>
              <th className="pb-1 pr-2">{T("Name *")}</th>
              <th className="pb-1 pr-2">{T("Category")}</th>
              <th className="pb-1 pr-2">{T("UoM")}</th>
              <th className="pb-1 pr-2">{T("Unit cost")}</th>
              <th className="pb-1 pr-2">{T("Stock")}</th>
              <th className="pb-1 pr-2">{T("Reorder pt")}</th>
              <th className="pb-1 pr-2">{T("Reorder qty")}</th>
              <th className="pb-1"></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td className="pr-2 pb-1.5"><input className="input" value={r.sku} onChange={(e) => update(i, "sku", e.target.value)} /></td>
                <td className="pr-2 pb-1.5"><input className="input" value={r.name} onChange={(e) => update(i, "name", e.target.value)} /></td>
                <td className="pr-2 pb-1.5"><input className="input" value={r.category} onChange={(e) => update(i, "category", e.target.value)} /></td>
                <td className="pr-2 pb-1.5">
                  <UnitSelect className="input w-24" label={`Unit, row ${i + 1}`}
                    value={r.uom} onChange={(v) => update(i, "uom", v)}
                    allowBlank={false} />
                </td>
                <td className="pr-2 pb-1.5"><input className="input w-24" type="number" min={0} value={r.unit_cost} onChange={(e) => update(i, "unit_cost", e.target.value)} /></td>
                <td className="pr-2 pb-1.5"><input className="input w-20" type="number" min={0} value={r.current_stock} onChange={(e) => update(i, "current_stock", e.target.value)} /></td>
                <td className="pr-2 pb-1.5"><input className="input w-20" type="number" min={0} value={r.reorder_point} onChange={(e) => update(i, "reorder_point", e.target.value)} /></td>
                <td className="pr-2 pb-1.5"><input className="input w-20" type="number" min={0} value={r.reorder_qty} onChange={(e) => update(i, "reorder_qty", e.target.value)} /></td>
                <td className="pb-1.5">
                  <button type="button" className="btn-ghost text-red-600"
                    onClick={() => setRows(rows.filter((_, idx) => idx !== i))}
                    disabled={rows.length === 1} aria-label={T("Remove row")}>
                    <Trash2 size={14} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex items-center gap-3 flex-wrap">
        <button type="button" className="btn-ghost text-xs" onClick={() => setRows([...rows, blank()])}>
          <Plus size={13} /> {T("Add row")}</button>
        <label className="btn-ghost text-xs cursor-pointer">
          {importFile.isPending ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />}
          {T("Import from file")}<input
            type="file"
            className="hidden"
            accept=".xlsx,.csv,.pdf,.doc,.docx,application/pdf,text/csv"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) { setErr(null); importFile.mutate(f); }
              e.target.value = "";
            }}
          />
        </label>
        <span className="text-[11px] muted">{T("Excel, CSV, PDF or Word — review before submitting.")}</span>
      </div>

      {importWarn.length > 0 && (
        <div className="rounded-lg bg-amber-50 border border-amber-100 px-3 py-2 text-xs text-amber-800 space-y-0.5">
          {importWarn.map((w, i) => <div key={i}>{w}</div>)}
        </div>
      )}

      {err && (
        <div className="rounded-lg bg-red-50 border border-red-100 px-3 py-2 text-sm text-red-700">{err}</div>
      )}

      <div className="flex justify-end gap-2 pt-1">
        <button type="button" className="btn-ghost" onClick={onClose}>{T("Cancel")}</button>
        <button type="submit" className="btn-primary" disabled={save.isPending}>
          {save.isPending ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}
          {isDirector ? T("Add items") : T("Submit for approval")}
        </button>
      </div>
    </form>
  );
}

type OrderLine = { name: string; qty: string; uom: string; price: string };

/** Say where a new purchase request went: Purchasing → Purchase requests —
 *  and, for the desks that can open that tab, offer to go there. */
function announceRequest(data: any, role: string | undefined, nav: (to: string) => void) {
  const what = `${data.number}${data.supplier_name ? ` — ${data.supplier_name}` : ""}`;
  const waiting = data.pending_approval
    ? tt(" It waits for the director's approval first.", " Menunggu persetujuan direktur dahulu.") : "";
  if (["purchasing", "manager", "director"].includes(role ?? "")) {
    if (window.confirm(tt(`Purchase request ${what} created.${waiting}\n\nOpen Purchasing → Purchase requests?`,
                          `Permintaan pembelian ${what} dibuat.${waiting}\n\nBuka Pembelian → Permintaan pembelian?`)))
      nav("/purchasing?tab=requests");
  } else {
    alert(tt(`Purchase request ${what} created.${waiting} Purchasing will see it under Purchasing → Purchase requests.`,
             `Permintaan pembelian ${what} dibuat.${waiting} Pembelian akan melihatnya di Pembelian → Permintaan pembelian.`));
  }
}

/** The supplier list, to pick who an order goes to. */
function useSuppliers() {
  return useQuery({
    queryKey: ["suppliers-min"],
    queryFn: () => api.get("/purchasing/suppliers").then((r) => r.data as { id: string; name: string }[]),
    staleTime: 5 * 60_000,
  });
}

function SupplierSelect({ value, onChange, required }: {
  value: string; onChange: (v: string) => void; required: boolean;
}) {
  const suppliers = useSuppliers();
  return (
    <label className="block">
      <span className="block text-xs font-medium text-ink-600 mb-1">
        {required ? tt("Supplier", "Pemasok") : tt("Supplier (optional)", "Pemasok (opsional)")}
        {required && <span className="text-red-600"> *</span>}
      </span>
      <select className="input" value={value} onChange={(e) => onChange(e.target.value)}
        aria-label={tt("Supplier", "Pemasok")} required={required}>
        <option value="">{required ? tt("Pick the supplier to order from…", "Pilih pemasok…")
                                   : tt("Leave it to purchasing", "Serahkan ke pembelian")}</option>
        {(suppliers.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
      </select>
    </label>
  );
}

/** Purchasing's Order button on a stock row: how many, and from whom. */
function ItemOrderForm({ item, pending, onSubmit, onCancel }: {
  item: Item; pending: boolean;
  onSubmit: (qty: number, supplierId: string) => void; onCancel: () => void;
}) {
  const suppliers = useSuppliers();
  const [qty, setQty] = useState(String(item.reorder_qty || ""));
  const [supplierId, setSupplierId] = useState("");
  const [err, setErr] = useState<string | null>(null);
  // The item's usual supplier, when it names one on the list, is the default.
  useEffect(() => {
    if (supplierId || !item.supplier_hint) return;
    const hit = (suppliers.data ?? []).find(
      (s) => s.name.trim().toLowerCase() === item.supplier_hint!.trim().toLowerCase());
    if (hit) setSupplierId(hit.id);
  }, [suppliers.data, item.supplier_hint, supplierId]);
  return (
    <form className="space-y-4" onSubmit={(e) => {
      e.preventDefault(); setErr(null);
      if (!(Number(qty) > 0)) { setErr(tt("Enter how many to order.", "Isi jumlah yang dipesan.")); return; }
      if (!supplierId) { setErr(tt("Pick the supplier to order from.", "Pilih pemasoknya.")); return; }
      onSubmit(Number(qty), supplierId);
    }}>
      <label className="block">
        <span className="block text-xs font-medium text-ink-600 mb-1">{tt("Quantity", "Jumlah")} ({item.uom})</span>
        <input className="input" type="number" min={0} step="any" value={qty}
          onChange={(e) => setQty(e.target.value)} />
      </label>
      <SupplierSelect value={supplierId} onChange={setSupplierId} required />
      {err && <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{err}</div>}
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-ghost" onClick={onCancel}>{T("Cancel")}</button>
        <button type="submit" className="btn-primary" disabled={pending}>
          {pending ? <Loader2 size={14} className="animate-spin" /> : <ShoppingCart size={14} />}
          {T("Send request")}</button>
      </div>
    </form>
  );
}

function RequestOrderForm({ onClose, showCost, mustPickSupplier }: {
  onClose: () => void; showCost: boolean; mustPickSupplier: boolean;
}) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const role = useAuthStore((s) => s.user?.role);
  const [projectId, setProjectId] = useState("");
  const [supplierId, setSupplierId] = useState("");
  const [notes, setNotes] = useState("");
  // The buying price is optional, and only for the desks that see what stock
  // costs — sales and admin are never shown it, so they don't set it.
  const [currency, setCurrency] = useState("IDR");
  const [lines, setLines] = useState<OrderLine[]>([
    { name: "", qty: "", uom: "pcs", price: "" },
  ]);
  const money = (n: number) => fmtMoney(n, currency);
  const lineTotal = (l: OrderLine) => (Number(l.qty) || 0) * (Number(l.price) || 0);
  const grand = lines.reduce((s, l) => s + lineTotal(l), 0);
  const [err, setErr] = useState<string | null>(null);

  const projects = useQuery({
    queryKey: ["projects-min"],
    queryFn: () => api.get("/operation/projects").then((r) => r.data as any[]),
    retry: false,
  });

  const submit = useMutation({
    mutationFn: () => api.post("/inventory/request-order", {
      project_id: projectId || null,
      supplier_id: supplierId || null,
      notes: notes.trim() || null,
      currency,
      items: lines
        .filter((l) => l.name.trim() && Number(l.qty) > 0)
        .map((l) => ({ name: l.name.trim(), qty: Number(l.qty), uom: l.uom || "pcs",
                       unit_price: showCost && l.price.trim() !== "" ? Number(l.price) : null })),
    }).then((r) => r.data),
    onSuccess: (data: any) => {
      qc.invalidateQueries({ queryKey: ["pr-list"] });
      onClose();
      announceRequest(data, role, nav);
    },
    onError: (e: any) =>
      setErr(e?.response?.data?.errors?.[0]?.message
        ?? e?.response?.data?.detail
        ?? "Could not create the request."),
  });

  const update = (i: number, k: keyof OrderLine, v: string) =>
    setLines(lines.map((l, idx) => (idx === i ? { ...l, [k]: v } : l)));

  function attempt() {
    setErr(null);
    if (!lines.some((l) => l.name.trim() && Number(l.qty) > 0)) {
      setErr("Add at least one item with a name and a quantity.");
      return;
    }
    if (mustPickSupplier && !supplierId) {
      setErr(tt("Pick the supplier to order from.", "Pilih pemasoknya."));
      return;
    }
    submit.mutate();
  }

  return (
    <form onSubmit={(e) => { e.preventDefault(); attempt(); }} className="space-y-4">
      <label className="block">
        <span className="block text-xs font-medium text-ink-600 mb-1">{T("Project (optional)")}</span>
        <select className="input" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
          <option value="">{T("No project")}</option>
          {(projects.data ?? []).map((p: any) => (
            <option key={p.id} value={p.id}>{p.code}{p.status ? ` · ${p.status}` : ""}</option>
          ))}
        </select>
      </label>

      <SupplierSelect value={supplierId} onChange={setSupplierId} required={mustPickSupplier} />

      <div>
        <span className="block text-xs font-medium text-ink-600 mb-1">{T("Items")}</span>
        <div className="space-y-2">
          {lines.map((l, i) => (
            <div key={i} className="flex items-end gap-2">
              <label className="flex-[3] block">
                {i === 0 && <span className="block text-[10px] uppercase text-ink-500 mb-0.5">{T("Item")}</span>}
                <input className="input" placeholder={T("Steel plate 10mm")}
                  value={l.name} onChange={(e) => update(i, "name", e.target.value)} />
              </label>
              <label className="flex-1 min-w-[4.5rem] block">
                {i === 0 && <span className="block text-[10px] uppercase text-ink-500 mb-0.5">{T("Qty")}</span>}
                <input className="input" type="number" min={0} placeholder="0"
                  value={l.qty} onChange={(e) => update(i, "qty", e.target.value)} />
              </label>
              <label className="flex-1 min-w-[5.5rem] block">
                {i === 0 && <span className="block text-[10px] uppercase text-ink-500 mb-0.5">{T("UoM")}</span>}
                <UnitSelect label={`Unit, line ${i + 1}`} value={l.uom}
                  onChange={(v) => update(i, "uom", v)} allowBlank={false} />
              </label>
              {showCost && (
                <label className="flex-[1.5] block">
                  {i === 0 && <span className="block text-[10px] uppercase text-ink-500 mb-0.5">{T("Unit price")} ({currency})</span>}
                  <input className="input text-right tabular-nums" type="number" min={0} step="any"
                    placeholder={T("Optional")} aria-label={`Unit price, line ${i + 1}`}
                    value={l.price} onChange={(e) => update(i, "price", e.target.value)} />
                </label>
              )}
              {showCost && (
                <div className="w-24 text-right text-xs tabular-nums text-ink-600 pb-2.5 shrink-0">
                  {lineTotal(l) ? money(lineTotal(l)) : "—"}
                </div>
              )}
              <button type="button" className="btn-ghost text-red-600 shrink-0 mb-0.5"
                onClick={() => setLines(lines.filter((_, idx) => idx !== i))}
                aria-label={T("Remove line")} disabled={lines.length === 1}>
                <Trash2 size={14} />
              </button>
            </div>
          ))}
          <button type="button" className="btn-ghost text-xs"
            onClick={() => setLines([...lines, { name: "", qty: "", uom: "pcs", price: "" }])}>
            <Plus size={13} /> {T("Add line")}</button>
        </div>
        {showCost && (
          <div className="mt-3 flex items-center justify-between gap-3 border-t border-ink-100 pt-2">
            <label className="flex items-center gap-2 text-xs text-ink-600">
              {T("Prices in")}
              <select className="input py-1 w-auto text-xs" value={currency}
                aria-label={T("Currency")} onChange={(e) => setCurrency(e.target.value)}>
                {CURRENCIES.map((c) => <option key={c.code} value={c.code}>{c.code} · {c.name}</option>)}
              </select>
            </label>
            <div className="text-sm">
              <span className="muted">{T("Total")} </span>
              <span className="font-semibold tabular-nums">{grand ? money(grand) : "—"}</span>
            </div>
          </div>
        )}
      </div>

      <label className="block">
        <span className="block text-xs font-medium text-ink-600 mb-1">{T("Notes (optional)")}</span>
        <textarea rows={2} className="input" value={notes} onChange={(e) => setNotes(e.target.value)} />
      </label>

      {err && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
          {err}
        </div>
      )}

      <div className="flex justify-end gap-2 pt-1">
        <button type="button" className="btn-ghost" onClick={onClose}>{T("Cancel")}</button>
        <button type="submit" className="btn-primary" disabled={submit.isPending}>
          {submit.isPending ? <Loader2 size={14} className="animate-spin" /> : <ShoppingCart size={14} />}
          {T("Send request")}</button>
      </div>
    </form>
  );
}

function Card({ label, value, Icon, tone }: {
  label: string; value: string; Icon: any;
  tone: "brand" | "amber" | "emerald" | "violet";
}) {
  const cls = {
    brand:   "bg-brand-50 text-brand-700",
    amber:   "bg-amber-50 text-amber-700",
    emerald: "bg-emerald-50 text-emerald-700",
    violet:  "bg-violet-50 text-violet-700",
  }[tone];
  return (
    <div className="card p-4">
      <div className="flex items-start justify-between">
        <div className="text-[11px] uppercase tracking-wider muted">{T(label)}</div>
        <div className={`h-7 w-7 rounded ${cls} grid place-items-center`}>
          <Icon size={13} />
        </div>
      </div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
    </div>
  );
}


/**
 * Why the stock figures no longer follow from the paperwork — and the fix.
 *
 * Stock here is a ledger: every change is a movement naming the document that
 * caused it, and the figure on the item is a running total of those. Things
 * predate that rule. Items were typed in with an opening quantity and nothing
 * behind it, numbers were edited straight onto the row, orders went through
 * mechanisms since replaced. What is left is a count that cannot be traced,
 * which is when people stop trusting it and start keeping their own list.
 *
 * The three faults are shown separately because they have three different
 * answers, and the panel says which is which rather than offering one
 * undifferentiated "fix everything" — the reader should be able to see that a
 * quantity somebody counted by hand is not about to be deleted.
 *
 * Preview first, always. The server computes the report and the fix by the
 * same path, so what is listed here is exactly what running it will do.
 */
function ReconcilePanel({ isDirector, onClose }: {
  isDirector: boolean; onClose: () => void;
}) {
  const t = useT();
  const qc = useQueryClient();
  const [done, setDone] = useState<any | null>(null);

  const preview = useQuery({
    queryKey: ["inventory-reconcile"],
    queryFn: () => api.get("/inventory/reconcile").then((r) => r.data as any),
  });

  const apply = useMutation({
    mutationFn: () => api.post("/inventory/reconcile").then((r) => r.data),
    onSuccess: (res: any) => {
      setDone(res);
      qc.invalidateQueries({ queryKey: ["inventory"] });
      qc.invalidateQueries({ queryKey: ["inventory-stats"] });
      qc.invalidateQueries({ queryKey: ["inventory-reconcile"] });
    },
  });

  const rep = done ?? preview.data;
  const sum = rep?.summary;

  return (
    <div className="card overflow-hidden">
      <div className="px-5 py-3 border-b border-ink-100 flex items-start justify-between gap-3">
        <div>
          <div className="font-semibold flex items-center gap-2">
            <RefreshCw size={15} className="text-brand-600" />
            {t("Stock against the paperwork", "Stok dibanding dokumen")}
          </div>
          <div className="text-[11px] text-ink-500 mt-1 max-w-2xl leading-relaxed">
            {t("Every stock figure should follow from a movement naming the document behind it. This finds the ones that do not — totals that drift from their own history, quantities carried over with nothing explaining them, and orders whose goods were never counted in. A quantity somebody counted by hand is left alone.",
               "Setiap angka stok seharusnya berasal dari pergerakan yang menyebut dokumennya. Ini mencari yang tidak — total yang menyimpang dari riwayatnya, jumlah warisan tanpa penjelasan, dan pesanan yang barangnya belum pernah dihitung masuk. Jumlah hasil hitung fisik tidak disentuh.")}
          </div>
        </div>
        <button className="btn-ghost text-xs" onClick={onClose}>{t("Close", "Tutup")}</button>
      </div>

      {preview.isLoading && !done ? (
        <div className="px-5 py-4 text-xs muted">{t("Checking…", "Memeriksa…")}</div>
      ) : !rep ? (
        <div className="px-5 py-4 text-xs text-red-700">
          {t("Could not read the stock list.", "Gagal membaca daftar stok.")}
        </div>
      ) : (
        <div className="px-5 py-4 space-y-4 text-sm">
          {done && (
            <div className="rounded-lg bg-emerald-50 text-emerald-800 px-3 py-2 text-xs">
              {t("Done. Everything below has been applied.",
                 "Selesai. Semua di bawah ini sudah diterapkan.")}
            </div>
          )}

          {sum?.nothing_to_do ? (
            <div className="text-xs muted">
              {t("Every stock figure already follows from its movements. Nothing to do.",
                 "Semua angka stok sudah sesuai riwayatnya. Tidak ada yang perlu diperbaiki.")}
            </div>
          ) : (
            <div className="space-y-4">
              <Finding
                title={t("Totals that drifted from their own history",
                         "Total yang menyimpang dari riwayatnya")}
                note={t("The movements are the record, so the total is set to what they add up to. No stock is invented.",
                        "Pergerakan adalah catatannya, jadi total disetel sesuai jumlahnya. Tidak ada stok yang dibuat-buat.")}
                rows={(rep.drift ?? []).map((x: any) => ({
                  key: x.id,
                  left: `${x.sku} · ${x.name}`,
                  right: `${x.was} → ${x.now}`,
                }))}
              />
              <Finding
                title={t("Quantities with nothing explaining them",
                         "Jumlah tanpa penjelasan")}
                note={t("Treated as an opening balance: the figure stays and a movement is written to explain it. Deleting these would throw away real stock.",
                        "Dianggap saldo awal: angkanya tetap dan dibuatkan pergerakan sebagai penjelasan. Menghapusnya berarti membuang stok yang nyata.")}
                rows={(rep.opening_balances ?? []).map((x: any) => ({
                  key: x.id,
                  left: `${x.sku} · ${x.name}`,
                  right: `${x.qty}`,
                }))}
              />
              <Finding
                title={t("Orders whose goods were never counted in",
                         "Pesanan yang barangnya belum dihitung masuk")}
                note={t("Replayed through the ordinary path, so they land exactly as an order that worked first time. Where goods receipts exist the shelf ends at what actually arrived, not at what was ordered. Orders still waiting on the director are left alone.",
                        "Diproses ulang lewat jalur biasa, sehingga sama persis dengan pesanan yang berhasil sejak awal. Bila ada bukti penerimaan, stok berakhir pada yang benar-benar datang, bukan yang dipesan. Pesanan yang masih menunggu direktur tidak disentuh.")}
                rows={(rep.replayed_orders ?? []).map((x: any) => ({
                  key: x.po_id,
                  left: `${x.number} · ${x.status}`,
                  // The two figures differ exactly when the order was partly
                  // delivered, and that is the case worth seeing before
                  // pressing anything.
                  right: x.ordered !== undefined && x.ordered !== x.qty
                    ? `${x.qty} ${t("of", "dari")} ${x.ordered}`
                    : `${x.lines} ${t("line(s)", "baris")}, ${x.qty}`,
                }))}
              />
            </div>
          )}

          {!done && !sum?.nothing_to_do && (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-ink-100">
              <span className="text-[11px] muted">
                {isDirector
                  ? t("Nothing above is written until you run it.",
                      "Tidak ada yang ditulis sampai Anda menjalankannya.")
                  : t("Only the director can apply this — it rewrites figures across the whole list.",
                      "Hanya direktur yang dapat menerapkannya — ini mengubah angka di seluruh daftar.")}
              </span>
              {isDirector && (
                <button className="btn-primary text-xs" disabled={apply.isPending}
                        onClick={() => apply.mutate()}>
                  {apply.isPending
                    ? t("Applying…", "Menerapkan…")
                    : t("Apply these fixes", "Terapkan perbaikan")}
                </button>
              )}
            </div>
          )}
          {apply.isError && (
            <div className="rounded-lg bg-red-50 text-red-800 px-3 py-2 text-xs">
              {(apply.error as any)?.response?.data?.errors?.[0]?.message
                ?? t("Could not apply it", "Gagal menerapkan")}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Finding({ title, note, rows }: {
  title: string; note: string;
  rows: { key: string; left: string; right: string }[];
}) {
  const t = useT();
  return (
    <div>
      <div className="flex items-baseline gap-2">
        <span className="font-medium text-xs">{title}</span>
        <span className="chip bg-ink-100 text-ink-700 text-[10px]">{rows.length}</span>
      </div>
      <div className="text-[11px] muted mt-0.5 max-w-2xl leading-relaxed">{note}</div>
      {rows.length === 0 ? (
        <div className="text-[11px] muted mt-1">{t("None.", "Tidak ada.")}</div>
      ) : (
        <ul className="mt-1.5 divide-y divide-ink-100 rounded-lg border border-ink-200 overflow-hidden">
          {rows.slice(0, 25).map((r) => (
            <li key={r.key} className="flex items-center justify-between gap-3 px-3 py-1.5 text-xs">
              <span className="truncate">{r.left}</span>
              <span className="tabular-nums font-mono shrink-0">{r.right}</span>
            </li>
          ))}
          {rows.length > 25 && (
            <li className="px-3 py-1.5 text-[11px] muted">
              {t(`…and ${rows.length - 25} more`, `…dan ${rows.length - 25} lainnya`)}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
