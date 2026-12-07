import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgePercent, Check, Loader2, Pencil, RotateCcw, Search, X } from "lucide-react";
import clsx from "clsx";
import { api } from "@/api/client";
import { money } from "@/lib/money";
import { CommissionClaimsPanel } from "@/components/CommissionClaimsPanel";
import { useAuthStore } from "@/store/auth";
import { useT } from "@/store/lang";

type State = "not_invoiced" | "awaiting_payment" | "claimable" | "pending" | "approved" | "rejected" | "paid";
interface Job {
  project_id: string; project_code: string; project_status: string; customer_name: string;
  rep_id: string; rep_name: string;
  invoiced: number; collected: number; basis: number; paid_in_full: boolean;
  computed: number; amount: number; amount_set: boolean; amount_note: string | null;
  amount_set_by: string | null; amount_set_at: string | null;
  state: State;
  claim: { id: string; status: string; amount: number; decision_notes?: string | null } | null;
}

const STATE_CHIP: Record<State, string> = {
  not_invoiced: "bg-ink-100 text-ink-600",
  awaiting_payment: "bg-ink-100 text-ink-700",
  claimable: "bg-teal-50 text-teal-800",
  pending: "bg-amber-50 text-amber-800",
  approved: "bg-blue-50 text-blue-700",
  rejected: "bg-red-50 text-red-700",
  paid: "bg-emerald-50 text-emerald-700",
};

const errText = (e: any, fb: string) =>
  e?.response?.data?.errors?.[0]?.message ?? e?.response?.data?.detail ?? fb;
const num = (raw: string) => {
  let s = String(raw).trim().replace(/\s|Rp/gi, "");
  if (s.includes(",") && s.includes(".")) {
    s = s.lastIndexOf(",") > s.lastIndexOf(".") ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
  } else if (/^\d{1,3}([.,]\d{3})+$/.test(s)) {
    s = s.replace(/[.,]/g, "");
  } else {
    s = s.replace(",", ".");
  }
  return Number(s);
};

/**
 * Finance's commission page.
 *
 * The claims queue (approve, reject, mark paid), and below it every rep's
 * jobs: what each has collected, the commission it works out to, and where
 * its claim stands. Finance sets the amount on a job — after refusing a
 * claim on the wrong figure, or before anybody claims — with the reason the
 * rep sees; the next claim is filed at it, and a pending one takes it at once.
 */
export default function FinanceCommissionsPage() {
  const t = useT();
  const qc = useQueryClient();
  const role = useAuthStore((s) => s.user?.role) ?? "";
  const mayDecide = role === "finance" || role === "director";
  const board = useQuery({
    queryKey: ["commission-board"],
    queryFn: () => api.get("/commissions/board").then((r) => r.data as { rate_pct: number; jobs: Job[] }),
  });
  const [rep, setRep] = useState("");
  const [state, setState] = useState<"all" | "claimed" | State>("all");
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["commission-board"] });
    qc.invalidateQueries({ queryKey: ["commission-claims-finance"] });
  };
  const save = useMutation({
    mutationFn: (j: Job) => api.put(`/commissions/amounts/${j.project_id}`, { amount: num(amount), note }).then((r) => r.data),
    onSuccess: (d: any, j) => {
      setEditing(null); refresh();
      setMsg({ kind: "ok", text: d?.pending_claim_updated
        ? t(`${j.project_code}: the pending claim is now ${money(d.amount, "IDR")}.`, `${j.project_code}: klaim yang menunggu kini ${money(d.amount, "IDR")}.`)
        : t(`${j.project_code}: commission to claim set at ${money(d.amount, "IDR")}.`, `${j.project_code}: komisi yang bisa diklaim ditetapkan ${money(d.amount, "IDR")}.`) });
    },
    onError: (e) => setMsg({ kind: "err", text: errText(e, t("Couldn't set it.", "Gagal menetapkan.")) }),
  });
  const clear = useMutation({
    mutationFn: (j: Job) => api.delete(`/commissions/amounts/${j.project_id}`),
    onSuccess: (_d, j) => { refresh(); setMsg({ kind: "ok", text: t(`${j.project_code}: back to the worked-out amount.`, `${j.project_code}: kembali ke jumlah hitungan.`) }); },
    onError: (e) => setMsg({ kind: "err", text: errText(e, t("Couldn't clear it.", "Gagal menghapus.")) }),
  });

  const jobs = board.data?.jobs ?? [];
  const reps = useMemo(() => {
    const m = new Map<string, string>();
    jobs.forEach((j) => m.set(j.rep_id, j.rep_name));
    return [...m.entries()].sort((a, b) => a[1].localeCompare(b[1]));
  }, [jobs]);
  const mine = jobs.filter((j) => !rep || j.rep_id === rep);
  const sum = (s: State[]) => mine.filter((j) => s.includes(j.state));
  const shown = mine.filter((j) =>
    (state === "all" || (state === "claimed" ? ["pending", "approved"].includes(j.state) : j.state === state))
    && (!q.trim() || `${j.project_code} ${j.customer_name} ${j.rep_name}`.toLowerCase().includes(q.trim().toLowerCase())));
  const label: Record<string, [string, string]> = {
    all: ["All", "Semua"], claimable: ["Claimable", "Bisa diklaim"], rejected: ["Rejected", "Ditolak"],
    claimed: ["Claimed", "Diklaim"], paid: ["Paid", "Dibayar"], awaiting_payment: ["Customer still paying", "Pelanggan belum lunas"],
    not_invoiced: ["Not invoiced", "Belum difakturkan"], pending: ["To approve", "Perlu disetujui"], approved: ["To pay", "Perlu dibayar"],
  };
  const tiles: { key: "claimable" | "rejected" | "claimed" | "paid" | "awaiting_payment"; states: State[] }[] = [
    { key: "claimable", states: ["claimable"] }, { key: "rejected", states: ["rejected"] },
    { key: "claimed", states: ["pending", "approved"] }, { key: "paid", states: ["paid"] },
    { key: "awaiting_payment", states: ["awaiting_payment"] },
  ];

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight flex items-center gap-2">
          <BadgePercent size={22} className="text-brand-600" /> {t("Commissions", "Komisi")}</h1>
        <p className="text-sm muted max-w-3xl">
          {t("Every salesperson's jobs and their commission. Approve, reject and pay claims; set the amount to be claimed on a job — after refusing a claim on the wrong figure, or before anyone claims. The rep sees the amount and your reason.",
             "Semua pekerjaan setiap sales beserta komisinya. Setujui, tolak, dan bayar klaim; tetapkan jumlah yang bisa diklaim untuk sebuah pekerjaan — setelah menolak klaim dengan angka yang salah, atau sebelum ada yang mengklaim. Sales melihat jumlah dan alasannya.")}
        </p>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
        {tiles.map((x) => {
          const rows = sum(x.states);
          return (
            <button key={x.key} type="button" onClick={() => setState(state === x.key ? "all" : x.key)}
              className={clsx("card p-3 text-left hover:shadow-card transition-shadow", state === x.key && "ring-2 ring-brand-300")}>
              <div className="text-[11px] uppercase tracking-wider muted">{t(label[x.key][0], label[x.key][1])}</div>
              <div className="text-lg font-semibold tabular-nums">{money(rows.reduce((s, j) => s + (j.claim && x.key !== "rejected" ? j.claim.amount : j.amount), 0), "IDR")}</div>
              <div className="text-[11px] muted">{rows.length} {t("job(s)", "pekerjaan")}</div>
            </button>
          );
        })}
      </div>

      {mayDecide && <CommissionClaimsPanel />}

      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-ink-100 flex items-center gap-3 flex-wrap">
          <div className="font-semibold">{t("Every job", "Semua pekerjaan")}</div>
          <select className="input w-auto py-1 text-sm" value={rep} onChange={(e) => setRep(e.target.value)}
            aria-label={t("Salesperson", "Sales")}>
            <option value="">{t("All salespeople", "Semua sales")}</option>
            {reps.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
          <div className="flex flex-wrap gap-1">
            {(["all", "claimable", "rejected", "claimed", "paid", "awaiting_payment", "not_invoiced"] as const).map((k) => (
              <button key={k} type="button" onClick={() => setState(k)}
                className={clsx("chip text-[11px]", state === k ? "bg-brand-600 text-white" : "bg-ink-100 text-ink-700 hover:bg-ink-200")}>
                {t(label[k][0], label[k][1])}</button>
            ))}
          </div>
          <div className="relative ml-auto">
            <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 muted" />
            <input className="input pl-8 py-1 text-sm w-56" value={q} onChange={(e) => setQ(e.target.value)}
              placeholder={t("Job, customer or salesperson", "Proyek, pelanggan, atau sales")} />
          </div>
        </div>
        {msg && (
          <div className={clsx("mx-5 mt-3 rounded-lg border px-3 py-2 text-sm",
            msg.kind === "ok" ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-red-200 bg-red-50 text-red-800")}>
            {msg.text}</div>
        )}
        {board.isLoading ? (
          <div className="p-5 text-sm muted flex items-center gap-2"><Loader2 size={14} className="animate-spin" /> {t("Loading…", "Memuat…")}</div>
        ) : shown.length === 0 ? (
          <div className="p-5 text-sm muted">{t("No jobs here.", "Tidak ada pekerjaan.")}</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-ink-50/60">
                <tr>
                  <th className="th">{t("Job", "Proyek")}</th>
                  <th className="th">{t("Sales", "Sales")}</th>
                  <th className="th text-right">{t("Invoiced (before PPN)", "Faktur (sebelum PPN)")}</th>
                  <th className="th text-right">{t(`Worked out (${board.data?.rate_pct ?? 2}%)`, `Hitungan (${board.data?.rate_pct ?? 2}%)`)}</th>
                  <th className="th text-right">{t("Commission to claim", "Komisi yang diklaim")}</th>
                  <th className="th">{t("State", "Status")}</th>
                  <th className="th text-right" />
                </tr>
              </thead>
              <tbody>
                {shown.map((j) => {
                  const locked = j.state === "approved" || j.state === "paid";
                  const shownAmount = j.claim && ["pending", "approved", "paid"].includes(j.state) ? j.claim.amount : j.amount;
                  return (
                    <tr key={j.project_id} className="border-t border-ink-100 align-top">
                      <td className="td">
                        <Link to={`/projects/${j.project_id}`} className="font-mono text-xs text-brand-700 hover:underline">{j.project_code}</Link>
                        <div className="text-xs muted">{j.customer_name}</div>
                      </td>
                      <td className="td">{j.rep_name}</td>
                      <td className="td text-right tabular-nums">{j.basis ? money(j.basis, "IDR") : "—"}
                        {j.invoiced > 0 && !j.paid_in_full && (
                          <div className="text-[11px] muted">{t("paid", "dibayar")} {money(j.collected, "IDR")}</div>)}
                      </td>
                      <td className="td text-right tabular-nums muted">{j.basis ? money(j.computed, "IDR") : "—"}</td>
                      <td className="td text-right tabular-nums">
                        {editing === j.project_id ? (
                          <div className="flex flex-col items-end gap-1">
                            <input className="input w-36 text-right py-1 text-xs tabular-nums" inputMode="decimal" autoFocus
                              aria-label={t("Commission amount", "Jumlah komisi")} value={amount}
                              onChange={(e) => setAmount(e.target.value)} placeholder="150.000" />
                            <input className="input w-64 py-1 text-xs" aria-label={t("Why this amount", "Alasan jumlah ini")}
                              value={note} onChange={(e) => setNote(e.target.value)}
                              placeholder={t("Why this amount (the rep sees this)", "Alasan jumlah ini (sales melihatnya)")} />
                            <div className="flex gap-1">
                              <button className="btn-primary text-xs px-2 py-1" disabled={save.isPending} onClick={() => save.mutate(j)}>
                                <Check size={12} /> {t("Save", "Simpan")}</button>
                              <button className="btn-ghost text-xs px-2 py-1" onClick={() => setEditing(null)}><X size={12} /></button>
                            </div>
                          </div>
                        ) : (
                          <div>
                            <span className={clsx("font-medium", j.amount_set && "text-teal-800")}>{j.basis || j.amount_set ? money(shownAmount, "IDR") : "—"}</span>
                            {j.amount_set && j.amount_note && (
                              <div className="text-[11px] text-teal-800 max-w-[16rem] ml-auto">
                                {t("set", "ditetapkan")}{j.amount_set_by ? ` · ${j.amount_set_by}` : ""}: {j.amount_note}</div>
                            )}
                          </div>
                        )}
                      </td>
                      <td className="td">
                        <span className={clsx("chip text-[11px]", STATE_CHIP[j.state])}>{t(label[j.state][0], label[j.state][1])}</span>
                        {j.state === "rejected" && j.claim?.decision_notes && (
                          <div className="text-[11px] text-red-700 max-w-[14rem] mt-0.5">{j.claim.decision_notes}</div>
                        )}
                      </td>
                      <td className="td text-right whitespace-nowrap">
                        {mayDecide && !locked && editing !== j.project_id && (j.invoiced > 0 || j.amount_set) && (
                          <div className="inline-flex gap-1">
                            <button className={clsx("text-xs px-2 py-1", j.state === "rejected" && !j.amount_set ? "btn-primary" : "btn-ghost")}
                              onClick={() => {
                                setEditing(j.project_id); setMsg(null);
                                setAmount(j.amount_set ? new Intl.NumberFormat("id-ID").format(j.amount) : "");
                                setNote(j.amount_note ?? "");
                              }}>
                              <Pencil size={12} /> {j.amount_set ? t("Change", "Ubah") : t("Set amount", "Tetapkan jumlah")}</button>
                            {j.amount_set && (
                              <button className="btn-ghost text-xs px-2 py-1" disabled={clear.isPending}
                                title={t("Back to the worked-out amount", "Kembali ke jumlah hitungan")}
                                onClick={() => clear.mutate(j)}><RotateCcw size={12} /></button>
                            )}
                          </div>
                        )}
                      </td>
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
