// The salesperson's home, "My day": who to contact today, how the month is
// going, everything in flight, and what happens after the sale. Figures come
// from the same code as the director's cockpit, so they match the
// salesperson's line there; every figure opens the list behind it (/my/…).
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Loader2, Plus, Wrench } from "lucide-react";
import { Cell, Pie, PieChart, ResponsiveContainer } from "recharts";
import { api } from "@/api/client";
import { poll } from "@/lib/activity";
import { locale, useT } from "@/store/lang";
import { Empty, Note, Panel, Pill, ago, rp, type Tone } from "@/components/dash/DashKit";
import { STAGES } from "@/components/dash/ListKit";
import { FollowupRow, shortDate, useNoteText, type SalesHome } from "@/pages/dashboards/salesHome";

const SHOW = 8;

function AllLink({ n, to }: { n: number; to: string }) {
  const t = useT();
  if (n <= SHOW) return null;
  return <Link to={to} className="text-xs text-brand-700 hover:underline whitespace-nowrap">{t(`All ${n}`, `Semua ${n}`)} →</Link>;
}

export default function SalesDashboard({ name }: { name: string }) {
  const t = useT();
  const noteText = useNoteText();
  const q = useQuery({
    queryKey: ["sales-home"],
    queryFn: () => api.get("/dashboard/sales").then((r) => r.data as SalesHome),
    refetchInterval: poll(120_000),
  });
  const d = q.data;
  const hour = new Date().getHours();
  const hello = hour < 11 ? t("Good morning", "Selamat pagi") : hour < 15 ? t("Good afternoon", "Selamat siang")
    : hour < 18 ? t("Good afternoon", "Selamat sore") : t("Good evening", "Selamat malam");
  const today = new Date().toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short" });

  if (q.isLoading) return <div className="py-24 grid place-items-center text-ink-500"><Loader2 className="animate-spin" /></div>;
  if (!d) return <div className="card p-6 text-sm text-red-700">{t("Couldn't load your day.", "Gagal memuat halaman Anda.")}</div>;
  const s = d.stages;

  return (
    <div className="space-y-4">
      <div className="flex items-end justify-between gap-4 flex-wrap">
        <div>
          <p className="muted text-sm">{hello}, {name} · {today}</p>
          <h1 className="text-2xl font-semibold tracking-tight">{t("My day", "Hari ini")}</h1>
          <p className="text-sm muted">{t("Who to contact, what to send, and what’s close to closing.",
            "Siapa yang dihubungi, apa yang dikirim, dan apa yang hampir closing.")}</p>
        </div>
        <Link to="/price-requests?new=1" className="btn bg-accent-500 text-white hover:bg-accent-600 inline-flex items-center gap-1.5">
          <Plus size={16} /> {t("New price request", "Permintaan harga baru")}
        </Link>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Panel className="xl:col-span-2" title={t("Today’s follow-ups", "Tindak lanjut hari ini")}
          sub={t("Due today or overdue · tick off as you go", "Jatuh tempo hari ini atau terlambat · centang setelah selesai")}
          right={<div className="flex items-center gap-2">
            {d.done_today > 0 && <Pill tone="emerald">{t(`${d.done_today} done today`, `${d.done_today} selesai hari ini`)}</Pill>}
            <Link to="/my/followups"><Pill tone={d.followups.length ? "red" : "ink"}>{t(`${d.followups.length} due`, `${d.followups.length} jatuh tempo`)}</Pill></Link>
          </div>}>
          {d.followups.length === 0 ? <Empty>{t("Nobody needs you right now. Nice.", "Tidak ada yang perlu dihubungi sekarang.")}</Empty> : (
            <div className="divide-y divide-ink-100">
              {d.followups.slice(0, SHOW).map((f) => <FollowupRow key={f.customer_id} f={f} />)}
            </div>
          )}
          <div className="text-right mt-1"><AllLink n={d.followups.length} to="/my/followups" /></div>
        </Panel>
        <TargetCard d={d} />
      </div>

      <Panel title={t("My pipeline", "Pipeline saya")}
        sub={t("Every deal, by where it stands · click a stage to open the list", "Semua deal menurut posisinya · klik tahap untuk membuka daftarnya")}>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
          <Stage to="/my/requests" label={t("Price requests", "Permintaan harga")} n={s.requests.n}
            pill={s.requests.ready ? t(`${s.requests.ready} ready to quote`, `${s.requests.ready} siap ditawarkan`) : t("with purchasing", "di purchasing")}
            tone={s.requests.ready ? "brand" : "ink"} />
          <Stage to="/my/drafts" label={t("Drafts", "Draf")} n={s.drafts.n} value={s.drafts.value}
            pill={t("not sent yet", "belum dikirim")} tone={s.drafts.n ? "amber" : "ink"} />
          <Stage to="/my/awaiting" label={t("Awaiting approval", "Menunggu persetujuan")} n={s.awaiting.n} value={s.awaiting.value}
            pill={t("director", "direktur")} tone="ink" />
          <Stage to="/my/with-customer" label={t("With customer", "Di pelanggan")} n={s.with_customer.n} value={s.with_customer.value}
            pill={s.with_customer.going_cold ? t(`${s.with_customer.going_cold} going cold`, `${s.with_customer.going_cold} mendingin`) : t("all warm", "semua hangat")}
            tone={s.with_customer.going_cold ? "red" : "emerald"} />
          <Stage to="/my/won" label={t("Won → jobs", "Menang → job")} n={s.won.n} value={s.won.value}
            pill={t("this month", "bulan ini")} tone="emerald" />
        </div>
      </Panel>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <Panel title={t("Going cold", "Mendingin")} sub={t("Quotes with the customer, no contact in 14+ days", "Penawaran di pelanggan, tanpa kontak 14+ hari")}
          right={<Link to="/my/going-cold"><Pill tone={d.cold ? "red" : d.going_cold.length ? "amber" : "ink"}>{d.going_cold.length} · {rp(d.going_cold_value)}</Pill></Link>}>
          {d.going_cold.length === 0 ? <Empty>{t("Nothing is going cold.", "Tidak ada yang mendingin.")}</Empty> : (
            <div className="space-y-2.5">
              {d.going_cold.slice(0, 5).map((g) => (
                <Link key={g.id} to={g.link} className="block hover:bg-ink-50 rounded -mx-1 px-1">
                  <div className="flex justify-between text-sm gap-2"><span className="font-mono text-xs text-ink-900">{g.number}</span><span className="tabular-nums text-ink-700">{rp(g.total)}</span></div>
                  <div className="flex justify-between text-xs text-ink-500 gap-2"><span className="truncate">{g.customer}</span>
                    <span className={g.days >= 30 ? "text-red-700" : "text-amber-700"}>{ago(g.days, t)}</span></div>
                </Link>
              ))}
              <p className="text-[11px] text-ink-500 pt-1">{t("Log a call or message on the customer to reset the clock.", "Catat telepon atau pesan di pelanggan untuk mengulang hitungan.")}</p>
              {d.going_cold.length > 5 && <div className="text-right"><Link to="/my/going-cold" className="text-xs text-brand-700 hover:underline">{t(`All ${d.going_cold.length}`, `Semua ${d.going_cold.length}`)} →</Link></div>}
            </div>
          )}
        </Panel>

        <Panel title={t("My jobs in progress", "Job saya yang berjalan")} sub={t("Where each won deal is", "Posisi setiap deal yang sudah menang")}
          right={d.jobs.length ? <Link to="/my/jobs"><Pill tone={d.jobs.some((j) => j.late_days != null) ? "red" : "brand"}>{d.jobs.length}</Pill></Link> : undefined}>
          {d.jobs.length === 0 ? <Empty>{t("No jobs in progress.", "Tidak ada job yang berjalan.")}</Empty> : (
            <div className="space-y-3">
              {d.jobs.slice(0, 5).map((j) => {
                const st = STAGES[j.status];
                return (
                  <Link key={j.id} to={j.link} className="block hover:bg-ink-50 rounded -mx-1 px-1">
                    <div className="flex justify-between gap-2 text-sm"><span className="text-ink-900 truncate">{j.code} · {j.customer}</span>
                      <span className="flex gap-1 shrink-0">{j.late_days != null && <Pill tone="red">{t(`${j.late_days} d late`, `telat ${j.late_days} hari`)}</Pill>}
                        <Pill tone="brand">{st ? t(st[0], st[1]) : j.status}</Pill></span></div>
                    <div className="mt-1.5 h-1.5 rounded-full bg-ink-100 overflow-hidden">
                      <div className={`h-full rounded-full ${j.late_days != null ? "bg-red-500" : "bg-brand-500"}`} style={{ width: `${j.progress}%` }} />
                    </div>
                  </Link>
                );
              })}
              <div className="text-right">{d.jobs.length > 5 && <Link to="/my/jobs" className="text-xs text-brand-700 hover:underline">{t(`All ${d.jobs.length}`, `Semua ${d.jobs.length}`)} →</Link>}</div>
            </div>
          )}
        </Panel>

        <Panel title={t("Commission & replacements", "Komisi & penggantian")} sub={t("Money for you · reasons to call", "Uang untuk Anda · alasan untuk menelepon")}>
          <Link to="/my-commission" className="grid grid-cols-3 gap-2 text-center mb-3">
            {([[t("Ready to claim", "Siap diklaim"), d.commission.claimable, "text-emerald-700"],
              [t("With finance", "Di keuangan"), d.commission.pending, "text-brand-700"],
              [t("Agreed, in payroll", "Disetujui, di penggajian"), d.commission.approved, "text-ink-600"]] as [string, number, string][]).map(([k, v, c]) => (
              <div key={k} className="rounded-md bg-ink-50 border border-ink-200 p-2 hover:border-ink-400">
                <div className={`text-sm font-semibold tabular-nums ${c}`}>{rp(v)}</div><div className="text-[10px] text-ink-500">{k}</div>
              </div>
            ))}
          </Link>
          {d.replacements.length === 0 ? (
            <p className="text-xs text-ink-500">{t("No installed parts due for replacement in the next 3 weeks.", "Tidak ada part terpasang yang waktunya diganti dalam 3 minggu.")}</p>
          ) : (
            <div className="space-y-2">
              {d.replacements.slice(0, 2).map((r) => (
                <div key={r.id} className="rounded-lg border border-ink-200 p-2.5 text-sm flex gap-2">
                  <Wrench size={15} className="text-accent-600 shrink-0 mt-0.5" />
                  <div>
                    <b>{r.part}</b> {t("at", "di")} {r.station}, {r.customer},{" "}
                    {r.days_to_due >= 0 ? t(`is due for replacement on ${shortDate(r.due)}`, `waktunya diganti ${shortDate(r.due)}`)
                      : t(`was due for replacement on ${shortDate(r.due)}`, `seharusnya diganti ${shortDate(r.due)}`)}{" "}
                    ({t(`life ${r.life}, last changed ${shortDate(r.last_change)}`, `umur ${r.life}, terakhir diganti ${shortDate(r.last_change)}`)}).{" "}
                    <Link to={r.link} className="text-brand-700 hover:underline">{t("Start a price request", "Buat permintaan harga")} →</Link>
                  </div>
                </div>
              ))}
              {d.replacements.length > 2 && <div className="text-right"><Link to="/my/replacements" className="text-xs text-brand-700 hover:underline">{t(`All ${d.replacements.length}`, `Semua ${d.replacements.length}`)} →</Link></div>}
            </div>
          )}
        </Panel>
      </div>

      {d.note && <Link to={d.note.link} className="block hover:opacity-90"><Note>{noteText(d.note)}</Note></Link>}
    </div>
  );
}

function Stage({ to, label, n, value, pill, tone }: { to: string; label: string; n: number; value?: number; pill: string; tone: Tone }) {
  return (
    <Link to={to} className="relative rounded-lg border border-ink-200 bg-white p-3 hover:border-ink-400 block">
      <div className="text-[11px] uppercase tracking-[0.12em] font-semibold text-ink-500 truncate">{label}</div>
      <div className="flex items-baseline gap-2 mt-1">
        <span className="text-3xl font-display tracking-wide text-ink-900 tabular-nums">{n}</span>
        {value != null && value > 0 && <span className="text-sm tabular-nums text-ink-700">{rp(value)}</span>}
      </div>
      <div className="mt-1"><Pill tone={tone}>{pill}</Pill></div>
    </Link>
  );
}

function TargetCard({ d }: { d: SalesHome }) {
  const t = useT();
  const g = d.target;
  const month = new Date(d.as_of + "T00:00:00").toLocaleDateString(locale(), { month: "long" });
  const pct = g.pct ?? 0;
  const color = g.pct == null ? "#c8ccd2" : pct >= 70 ? "#1f9d5c" : pct >= 45 ? "#e19b12" : "#d9493a";
  return (
    <Panel title={t(`My target · ${month}`, `Target saya · ${month}`)}
      sub={t(`${g.days_left} working days left`, `Sisa ${g.days_left} hari kerja`)}>
      <Link to="/my/won" className="flex items-center gap-5 flex-wrap hover:opacity-90">
        <div className="h-36 w-36 relative shrink-0" aria-hidden>
          <ResponsiveContainer width="100%" height="100%">
            <PieChart>
              <Pie data={[{ v: Math.min(pct, 100) }, { v: Math.max(0, 100 - pct) }]} dataKey="v" innerRadius={50} outerRadius={64}
                startAngle={90} endAngle={-270} stroke="none" isAnimationActive={false}>
                <Cell fill={color} /><Cell fill="#e8e8e6" />
              </Pie>
            </PieChart>
          </ResponsiveContainer>
          <div className="absolute inset-0 grid place-items-center text-center">
            <div><div className="text-3xl font-display tracking-wide text-ink-900">{g.pct != null ? `${g.pct}%` : "—"}</div>
              <div className="text-[10px] uppercase tracking-wider text-ink-500">{t("of target", "dari target")}</div></div>
          </div>
        </div>
        <div className="space-y-2 text-sm min-w-0">
          <div><div className="text-ink-500 text-xs">{t("Won", "Menang")}</div><div className="text-xl font-semibold tabular-nums">{rp(g.won)}</div></div>
          <div><div className="text-ink-500 text-xs">Target</div><div className="tabular-nums">{g.target ? rp(g.target) : t("Not set", "Belum diatur")}</div></div>
        </div>
      </Link>
      {g.target != null && g.gap > 0 && (
        <div className="mt-3 rounded-md bg-accent-50 text-accent-700 px-2.5 py-1.5 text-xs font-medium">
          {g.gap_quote ? (
            <Link to={g.gap_quote.link} className="hover:underline">
              {t(`${rp(g.gap)} to go: closing `, `Kurang ${rp(g.gap)}: closing `)}<b>{g.gap_quote.number}</b>
              {t(` (${g.gap_quote.customer}) alone gets you there`, ` (${g.gap_quote.customer}) saja sudah cukup`)}
            </Link>
          ) : t(`${rp(g.gap)} to go this month`, `Kurang ${rp(g.gap)} bulan ini`)}
        </div>
      )}
      {g.target != null && g.gap === 0 && (
        <div className="mt-3 rounded-md bg-emerald-50 text-emerald-700 px-2.5 py-1.5 text-xs font-medium">{t("Target reached this month.", "Target bulan ini tercapai.")}</div>
      )}
    </Panel>
  );
}
