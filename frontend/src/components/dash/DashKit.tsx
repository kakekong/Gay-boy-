// Building blocks for the role dashboards (Home). Each dashboard reads top to
// bottom the same way: "needs you" doors → the month's figures → one main work
// list → supporting lists.
import clsx from "clsx";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, Sparkles } from "lucide-react";
import { Area, AreaChart, ResponsiveContainer } from "recharts";

export type Tone = "red" | "amber" | "brand" | "emerald" | "ink";

/** Rupiah, shortened the way people say it: Rp 612 jt, Rp 1,4 M. */
export function rp(n: number | null | undefined): string {
  const v = Number(n || 0);
  const a = Math.abs(v);
  if (a >= 1e9) return `Rp ${(v / 1e9).toLocaleString("id-ID", { maximumFractionDigits: 1 })} M`;
  if (a >= 1e6) return `Rp ${Math.round(v / 1e6).toLocaleString("id-ID")} jt`;
  return `Rp ${Math.round(v).toLocaleString("id-ID")}`;
}

export function ago(days: number | null | undefined, t: (en: string, id: string) => string): string {
  if (days == null) return "—";
  if (days <= 0) return t("today", "hari ini");
  return `${days} ${t(days === 1 ? "day" : "days", "hari")}`;
}

/** A "needs you" counter: the number is a door to the queue behind it. */
export function Door({ n, label, sub, tone, to }: {
  n: number; label: string; sub?: string; tone: Tone; to: string;
}) {
  const quiet = n === 0;
  const edge = quiet ? "border-l-ink-300" : {
    red: "border-l-red-500", amber: "border-l-amber-500", brand: "border-l-brand-500",
    emerald: "border-l-emerald-500", ink: "border-l-ink-400",
  }[tone];
  const num = quiet ? "text-ink-400" : {
    red: "text-red-700", amber: "text-amber-700", brand: "text-brand-700",
    emerald: "text-emerald-700", ink: "text-ink-600",
  }[tone];
  return (
    <Link to={to} className={clsx("card card-hover p-4 border-l-4 flex items-center gap-3 min-w-0", edge)}>
      <div className={clsx("text-3xl font-display tracking-wide leading-none tabular-nums", num)}>{n}</div>
      <div className="min-w-0 flex-1">
        <div className="text-sm font-semibold text-ink-900 leading-tight">{label}</div>
        {sub && <div className="text-xs text-ink-500 truncate">{sub}</div>}
      </div>
      <ArrowUpRight size={15} className="text-ink-400 shrink-0" />
    </Link>
  );
}

/** A headline figure. With `to`, the whole tile opens the list it totals. */
export function Kpi({ label, value, foot, delta, deltaGood, spark, to, active }: {
  label: string; value: string; foot?: ReactNode; delta?: string | null; deltaGood?: boolean; spark?: number[];
  to?: string; active?: boolean;
}) {
  const body = (
    <>
      <div className="flex items-center gap-1 min-w-0">
        <div className="text-[11px] uppercase tracking-[0.14em] font-semibold text-ink-500 truncate flex-1">{label}</div>
        {to && <ArrowUpRight size={14} className="text-ink-400 shrink-0" />}
      </div>
      <div className="flex items-end justify-between gap-2 mt-1">
        <div className="text-[24px] font-semibold tabular-nums text-ink-900 leading-tight whitespace-nowrap">{value}</div>
        {spark && spark.some((v) => v) && (
          <div className="h-8 w-16 shrink-0" aria-hidden>
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={spark.map((v, i) => ({ i, v }))} margin={{ top: 2, bottom: 2, left: 0, right: 0 }}>
                <Area type="monotone" dataKey="v" stroke="#2a5992" strokeWidth={1.5} fill="#cbdbec"
                  fillOpacity={0.5} isAnimationActive={false} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
      <div className="flex items-center gap-2 mt-1 text-xs min-w-0">
        {delta && (
          <span className={clsx("font-semibold whitespace-nowrap", deltaGood ? "text-emerald-700" : "text-red-700")}>
            {deltaGood ? "▲" : "▼"} {delta}
          </span>
        )}
        {foot && <span className="text-ink-500 truncate">{foot}</span>}
      </div>
    </>
  );
  const cls = clsx("card p-4 min-w-0 block", to && "card-hover", active && "ring-2 ring-brand-500");
  return to ? <Link to={to} className={cls} aria-current={active ? "page" : undefined}>{body}</Link>
    : <div className={cls}>{body}</div>;
}

export function Panel({ title, sub, right, children, className }: {
  title: string; sub?: string; right?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <section className={clsx("card p-5 min-w-0", className)}>
      <div className="flex items-start justify-between gap-3 mb-3">
        <div className="min-w-0">
          <div className="font-heading text-[15px] font-bold uppercase text-ink-900 tracking-wide">{title}</div>
          {sub && <div className="text-xs text-ink-500 mt-0.5">{sub}</div>}
        </div>
        {right}
      </div>
      {children}
    </section>
  );
}

export function Pill({ children, tone = "ink" }: { children: ReactNode; tone?: Tone }) {
  const c = {
    red: "bg-red-50 text-red-700", amber: "bg-amber-50 text-amber-800", emerald: "bg-emerald-50 text-emerald-700",
    brand: "bg-brand-50 text-brand-700", ink: "bg-ink-100 text-ink-600",
  }[tone];
  return <span className={clsx("chip whitespace-nowrap", c)}>{children}</span>;
}

export function Meter({ pct }: { pct: number | null }) {
  const v = Math.max(0, Math.min(100, pct ?? 0));
  const c = pct == null ? "bg-ink-300" : v >= 70 ? "bg-emerald-500" : v >= 45 ? "bg-amber-500" : "bg-red-500";
  return (
    <div className="h-1.5 rounded-full bg-ink-100 overflow-hidden">
      <div className={clsx("h-full rounded-full", c)} style={{ width: `${v}%` }} />
    </div>
  );
}

export function Note({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-lg border border-brand-100 bg-brand-50 p-3 text-sm text-ink-700 flex gap-2.5">
      <Sparkles size={16} className="text-brand-600 shrink-0 mt-0.5" />
      <div>{children}</div>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="text-sm text-ink-500 py-6 text-center">{children}</div>;
}
