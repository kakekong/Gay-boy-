import clsx from "clsx";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  ArrowUpRight, Sparkles, Target,
  ListTodo, Send, Clock, BellRing, Trophy, Check, Loader2,
} from "lucide-react";
import { api } from "@/api/client";
import { StageBadge } from "@/components/StageBadge";
import { useAuthStore } from "@/store/auth";
import { useT, T } from "@/store/lang";
import { poll } from "@/lib/activity";
import DirectorDashboard from "@/pages/dashboards/DirectorDashboard";
import PurchasingDashboard from "@/pages/dashboards/PurchasingDashboard";
import SalesDashboard from "@/pages/dashboards/SalesDashboard";
import FinanceDashboard from "@/pages/dashboards/FinanceDashboard";
import AdminDashboard from "@/pages/dashboards/AdminDashboard";

export default function DashboardPage() {
  const user = useAuthStore((s) => s.user);
  // Each role gets its own home. Roles without one yet keep the general view.
  const first = user?.full_name?.split(" ")[0] ?? "";
  if (user?.role === "director") return <DirectorDashboard name={first} />;
  if (user?.role === "purchasing") return <PurchasingDashboard name={first} />;
  if (user?.role === "sales") return <SalesDashboard name={first} />;
  if (user?.role === "finance") return <FinanceDashboard name={first} />;
  if (user?.role === "admin") return <AdminDashboard name={first} />;
  return <GeneralDashboard />;
}

function GeneralDashboard() {
  const t = useT();
  const user = useAuthStore((s) => s.user);
  const customers = useQuery({
    queryKey: ["customers"],
    queryFn: () => api.get("/customers").then((r) => r.data),
  });
  const myTarget = useQuery({
    queryKey: ["my-target"],
    queryFn: () => api.get("/sales-targets/me/current").then((r) => r.data),
    enabled: user?.role === "sales",
  });

  const idr = (n: number) =>
    "Rp " + new Intl.NumberFormat("id-ID").format(Math.round(n || 0));

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between gap-4 flex-wrap">
        <div>
          <p className="muted text-sm">{t("Welcome back", "Selamat datang kembali")}, {user?.full_name?.split(" ")[0]}</p>
          <h1 className="text-2xl font-semibold tracking-tight">{t("Today's overview", "Ringkasan hari ini")}</h1>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/ai" className="btn-ghost">
            <Sparkles size={15} /> {t("AI Command Center", "Pusat Komando AI")}
          </Link>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="card p-5 lg:col-span-2">
          <div className="flex items-center justify-between mb-4">
            <div>
              <div className="section-title">{t("Active customers", "Pelanggan aktif")}</div>
              <p className="text-sm muted">{t("Latest by stage.", "Terbaru berdasarkan tahap.")}</p>
            </div>
            <Link to="/customers" className="text-sm text-brand-700 hover:underline inline-flex items-center gap-1">
              {t("View all", "Lihat semua")} <ArrowUpRight size={14} />
            </Link>
          </div>
          <div className="overflow-x-auto -mx-5">
            <table className="w-full">
              <thead>
                <tr className="border-y border-ink-100">
                  <th className="th">{t("Company", "Perusahaan")}</th>
                  <th className="th">{t("Industry", "Industri")}</th>
                  <th className="th">{T("PIC")}</th>
                  <th className="th">{t("Stage", "Tahap")}</th>
                </tr>
              </thead>
              <tbody>
                {(customers.data?.data ?? []).slice(0, 6).map((c: any) => (
                  <tr key={c.id} className="tr-hover border-b border-ink-100">
                    <td className="td font-medium">
                      <Link to={`/customers/${c.id}`} className="hover:text-brand-700">
                        {c.company_name}
                      </Link>
                    </td>
                    <td className="td capitalize muted">{c.industry}</td>
                    <td className="td muted">{c.pic_name ?? "—"}</td>
                    <td className="td"><StageBadge stage={c.stage} /></td>
                  </tr>
                ))}
                {!customers.data?.data?.length && (
                  <tr>
                    <td colSpan={4} className="td text-center muted py-12">
                      {t("No customers yet — start by adding one.", "Belum ada pelanggan — mulai dengan menambahkan satu.")}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="space-y-4">
        {user?.role === "sales" && <MyQueueCard />}
        {user?.role === "sales" && myTarget.data && (
          <div className="card p-5">
            <div className="flex items-start gap-3 mb-2">
              <div className="h-10 w-10 rounded-lg bg-gradient-to-br from-emerald-500 to-emerald-700 flex items-center justify-center text-white">
                <Target size={18} />
              </div>
              <div>
                <div className="section-title">{t("Your monthly target", "Target bulanan Anda")}</div>
                <p className="text-sm muted">{myTarget.data.period}</p>
              </div>
            </div>
            {myTarget.data.no_target ? (
              <div className="text-sm muted">
                {t("No target set this month yet. Achieved so far:", "Belum ada target untuk bulan ini. Tercapai sejauh ini:")}{" "}
                <b className="tabular-nums">{idr(myTarget.data.achieved_amount)}</b>
              </div>
            ) : (
              <>
                <div className="text-2xl font-semibold tabular-nums">
                  {idr(myTarget.data.achieved_amount)} <span className="text-base muted">/ {idr(myTarget.data.target_amount)}</span>
                </div>
                <div className="mt-2 h-2 rounded-full bg-ink-100 overflow-hidden">
                  <div
                    className={clsx(
                      "h-full transition-all",
                      myTarget.data.progress_pct >= 100 ? "bg-gradient-to-r from-emerald-500 to-emerald-300"
                      : myTarget.data.progress_pct >= 70 ? "bg-emerald-500"
                      : myTarget.data.progress_pct >= 40 ? "bg-amber-500"
                      : "bg-red-500"
                    )}
                    style={{ width: `${Math.min(100, myTarget.data.progress_pct)}%` }}
                  />
                </div>
                <div className="mt-2 text-xs muted">
                  <b>{Math.round(myTarget.data.progress_pct)}%</b> · {idr(myTarget.data.remaining)} {t("to go", "lagi")}
                </div>
              </>
            )}
          </div>
        )}

        <div className="card p-5">
          <div className="flex items-start gap-3 mb-3">
            <div className="h-10 w-10 rounded-lg bg-gradient-to-br from-brand-500 to-brand-700 flex items-center justify-center text-white">
              <Sparkles size={18} />
            </div>
            <div>
              <div className="section-title">{t("AI tip of the day", "Tips AI hari ini")}</div>
              <p className="text-sm muted">{t("From your Command Center.", "Dari Pusat Komando Anda.")}</p>
            </div>
          </div>
          <div className="rounded-xl bg-gradient-to-br from-brand-50 to-violet-50 p-4 text-sm text-ink-700">
            {t(
              "Three deals haven't been touched in the last 7 days. Open the AI Command Center to see who needs a follow-up — and a suggested WhatsApp message.",
              "Tiga deal belum disentuh dalam 7 hari terakhir. Buka Pusat Komando AI untuk melihat siapa yang perlu ditindaklanjuti — beserta saran pesan WhatsApp."
            )}
          </div>
          <Link
            to="/ai"
            className="btn-primary w-full mt-4"
          >
            {t("Open AI Command Center", "Buka Pusat Komando AI")} <ArrowUpRight size={14} />
          </Link>
        </div>
        </div>
      </div>
    </div>
  );
}

interface QueueItem {
  id: string;
  number: string;
  customer_name: string | null;
  total: number;
  status: string;
}
interface ReminderDue {
  id: string;
  kind: string;
  label: string;
  is_stage_task: boolean;
  due_at: string;
  message: string | null;
  customer_id: string | null;
  customer_name: string | null;
}
interface MyQueue {
  drafts: QueueItem[];
  pending_approval: QueueItem[];
  approved: QueueItem[];
  reminders_due: ReminderDue[];
  counts: {
    drafts: number;
    pending_approval: number;
    approved: number;
    reminders_due: number;
  };
}

const KIND_ID: Record<string, string> = {
  follow_up: "Tindak lanjut",
  after_sales: "Purna jual",
  delivery: "Pengiriman",
  payment_due: "Jatuh tempo pembayaran",
};

function MyQueueCard() {
  const t = useT();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["my-queue"],
    queryFn: () => api.get("/dashboard/my-queue").then((r) => r.data as MyQueue),
    refetchInterval: poll(60_000),
  });
  // Tick a follow-up off right here. Before, the only way out of the queue was
  // a quotation's follow-up panel, so done work piled up.
  const done = useMutation({
    mutationFn: (id: string) => api.patch(`/calendar/reminders/${id}/done`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["my-queue"] });
      qc.invalidateQueries({ queryKey: ["calendar-events"] });
    },
  });
  const idr = (n: number) =>
    "Rp " + new Intl.NumberFormat("id-ID").format(Math.round(n || 0));

  const c = q.data?.counts;
  const totalOpen =
    (c?.drafts ?? 0) + (c?.approved ?? 0) + (c?.reminders_due ?? 0);

  return (
    <div className="card p-5">
      <div className="flex items-start gap-3 mb-3">
        <div className="h-10 w-10 rounded-lg bg-gradient-to-br from-brand-500 to-brand-700 flex items-center justify-center text-white">
          <ListTodo size={18} />
        </div>
        <div className="flex-1">
          <div className="section-title">{t("My queue", "Antrian saya")}</div>
          <p className="text-sm muted">
            {q.isLoading
              ? t("Loading…", "Memuat…")
              : totalOpen === 0
                ? t("All caught up 🎉", "Semua sudah beres 🎉")
                : t(
                    `${totalOpen} item${totalOpen === 1 ? "" : "s"} need your attention`,
                    `${totalOpen} item butuh perhatian Anda`
                  )}
          </p>
        </div>
      </div>

      <div className="space-y-3">
        <QueueBucket
          icon={<BellRing size={14} className="text-red-600" />}
          label={t("Follow-ups due", "Tindak lanjut jatuh tempo")}
          count={c?.reminders_due ?? 0}
          tone="red"
        >
          {(q.data?.reminders_due ?? []).map((r) => {
            const busy = done.isPending && done.variables === r.id;
            return (
              <div key={r.id} className="flex items-center gap-2 text-sm py-1">
                <Link
                  to={r.customer_id ? `/customers/${r.customer_id}` : "/calendar"}
                  className="flex-1 min-w-0 truncate hover:text-brand-700"
                  title={[r.customer_name, r.message].filter(Boolean).join(" · ")}
                >
                  {/* The note says what to do; the kind only stands in when there's no note. */}
                  {r.customer_name
                    ? <>{r.customer_name}{r.message ? <span className="muted"> · {r.message.split("\n")[0]}</span> : null}</>
                    : (r.message?.split("\n")[0] || t(r.label, KIND_ID[r.kind] ?? r.label))}
                </Link>
                <span className="text-[11px] text-red-600 shrink-0 inline-flex items-center gap-1">
                  <Clock size={11} />
                  {new Date(r.due_at).toLocaleDateString(t("en-US", "id-ID"), { day: "numeric", month: "short" })}
                </span>
                <button
                  type="button"
                  className="shrink-0 h-6 px-1.5 rounded-md border border-ink-200 text-[11px] font-medium text-ink-600 inline-flex items-center gap-1 hover:border-emerald-400 hover:text-emerald-700 hover:bg-emerald-50 disabled:opacity-50"
                  title={t("Mark as done", "Tandai selesai")}
                  disabled={busy}
                  onClick={() => done.mutate(r.id)}
                >
                  {busy ? <Loader2 size={11} className="animate-spin" /> : <Check size={11} />}
                  {t("Done", "Selesai")}
                </button>
              </div>
            );
          })}
          {(c?.reminders_due ?? 0) > (q.data?.reminders_due.length ?? 0) && (
            <Link to="/calendar" className="block text-xs text-brand-700 hover:underline pt-1.5">
              {t(
                `+${(c?.reminders_due ?? 0) - (q.data?.reminders_due.length ?? 0)} more — see them on the calendar`,
                `+${(c?.reminders_due ?? 0) - (q.data?.reminders_due.length ?? 0)} lagi — lihat di kalender`,
              )}
            </Link>
          )}
        </QueueBucket>

        <QueueBucket
          icon={<Send size={14} className="text-amber-600" />}
          label={t("Drafts to submit", "Draf untuk diajukan")}
          count={c?.drafts ?? 0}
          tone="amber"
        >
          {(q.data?.drafts ?? []).map((d) => (
            <QuoteLine key={d.id} item={d} idr={idr} />
          ))}
        </QueueBucket>

        <QueueBucket
          icon={<Trophy size={14} className="text-emerald-600" />}
          label={t("Approved · chase to Won", "Disetujui · kejar sampai Menang")}
          count={c?.approved ?? 0}
          tone="emerald"
        >
          {(q.data?.approved ?? []).map((d) => (
            <QuoteLine key={d.id} item={d} idr={idr} />
          ))}
        </QueueBucket>

        {(c?.pending_approval ?? 0) > 0 && (
          <div className="text-xs muted flex items-center gap-1.5 pt-1">
            <Clock size={12} />
            {c?.pending_approval} {t("awaiting approval", "menunggu persetujuan")}
          </div>
        )}
      </div>

      <Link to="/quotations" className="btn-ghost w-full mt-4">
        {t("Open quotations", "Buka penawaran")} <ArrowUpRight size={14} />
      </Link>
    </div>
  );
}

function QueueBucket({
  icon, label, count, tone, children,
}: {
  icon: React.ReactNode;
  label: string;
  count: number;
  tone: "red" | "amber" | "emerald";
  children: React.ReactNode;
}) {
  if (count === 0) return null;
  const ring = {
    red: "bg-red-50 text-red-700",
    amber: "bg-amber-50 text-amber-700",
    emerald: "bg-emerald-50 text-emerald-700",
  }[tone];
  return (
    <div>
      <div className="flex items-center gap-2 mb-1">
        {icon}
        <span className="text-sm font-medium">{T(label)}</span>
        <span className={clsx("chip ml-auto", ring)}>{count}</span>
      </div>
      <div className="pl-6 divide-y divide-ink-100">{children}</div>
    </div>
  );
}

function QuoteLine({ item, idr }: { item: QueueItem; idr: (n: number) => string }) {
  return (
    <Link
      to={`/quotations/${item.id}`}
      className="flex items-center justify-between gap-2 text-sm py-1 hover:text-brand-700"
    >
      <span className="truncate">
        <span className="font-mono text-xs">{item.number}</span>
        {item.customer_name ? <span className="muted"> · {item.customer_name}</span> : null}
      </span>
      <span className="tabular-nums text-xs shrink-0">{idr(item.total)}</span>
    </Link>
  );
}
