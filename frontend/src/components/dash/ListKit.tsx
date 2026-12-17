// Lists behind dashboard figures: a table whose rows open their record, a
// total row, filter chips, and a cap of 100 rows with "show all". Used by the
// director's cockpit pages and purchasing's buying-desk pages.
import clsx from "clsx";
import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { locale, useT } from "@/store/lang";

export const STAGES: Record<string, [string, string]> = {
  new: ["New", "Baru"], purchasing: ["Purchasing", "Pembelian"], drawing: ["Drawing", "Gambar"],
  drawing_approved: ["Drawing approved", "Gambar disetujui"], production: ["Production", "Produksi"],
  qc: ["QC", "QC"], packaging: ["Packaging", "Pengemasan"], delivered: ["Delivered", "Terkirim"],
  invoiced: ["Invoiced", "Ditagih"], paid: ["Paid", "Lunas"], closed: ["Closed", "Selesai"],
};

export function day(s: string | null | undefined): string {
  if (!s) return "—";
  return new Date(s).toLocaleDateString(locale(), { day: "numeric", month: "short", year: "numeric" });
}

export function StageText({ s }: { s: string }) {
  const t = useT();
  const v = STAGES[s];
  return <span className="text-ink-700">{v ? t(v[0], v[1]) : s.replace(/_/g, " ")}</span>;
}


export function Table({ head, children, foot }: { head: ReactNode; children: ReactNode; foot?: ReactNode }) {
  return (
    <div className="overflow-x-auto -mx-1">
      <table className="w-full text-sm min-w-[680px]">
        <thead>
          <tr className="text-[11px] uppercase tracking-[0.12em] text-ink-500 border-b border-ink-200 text-left">{head}</tr>
        </thead>
        <tbody className="divide-y divide-ink-100">{children}</tbody>
        {foot && <tfoot><tr className="border-t-2 border-ink-200 font-semibold">{foot}</tr></tfoot>}
      </table>
    </div>
  );
}
export const th = "py-2 px-1.5 font-semibold";
export const td = "py-2.5 px-1.5 align-top";
export const num = "text-right tabular-nums whitespace-nowrap";

/** A row that opens its record; the first cell is also a real link for keyboards. */
export function Row({ to, children }: { to: string; children: ReactNode }) {
  const nav = useNavigate();
  return <tr className="hover:bg-ink-50 cursor-pointer" onClick={(e) => {
    if ((e.target as HTMLElement).closest("a")) return;
    nav(to);
  }}>{children}</tr>;
}

/** Long lists show the first 100 rows; the total in the footer always covers all of them. */
export function useCap<T>(rows: T[], n = 100): [T[], ReactNode] {
  const t = useT();
  const [all, setAll] = useState(false);
  if (all || rows.length <= n) return [rows, null];
  return [rows.slice(0, n), (
    <button type="button" onClick={() => setAll(true)} className="mt-3 text-sm text-brand-700 hover:underline">
      {t(`Showing ${n} of ${rows.length} · show all`, `Menampilkan ${n} dari ${rows.length} · tampilkan semua`)}
    </button>
  )];
}

export function Chips<T extends string>({ value, options, onChange }: {
  value: T; options: { v: T; label: string }[]; onChange: (v: T) => void;
}) {
  return (
    <div className="flex gap-1.5 flex-wrap">
      {options.map((o) => (
        <button key={o.v} type="button" onClick={() => onChange(o.v)}
          className={clsx("chip border", o.v === value ? "bg-brand-600 text-white border-brand-600" : "bg-white text-ink-700 border-ink-200 hover:border-ink-400")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** One column of a SpecTable: a header and how to draw a row's cell. */
export interface Col<R> { h: string; cell: (r: R) => ReactNode; right?: boolean }

/**
 * A list page's table from a column spec: each row opens `r.link`, the first
 * 100 rows show (with "show all"), and the footer carries the count and,
 * with `sum`, the total of that column — which is the figure that was clicked.
 */
export function SpecTable<R extends { id: string; link: string }>({ rows, cols, sum, noun }: {
  rows: R[]; cols: Col<R>[]; sum?: { col: number; value: ReactNode }; noun: [string, string];
}) {
  const t = useT();
  const [shown, more] = useCap(rows);
  const foot = sum
    ? <><td className={td} colSpan={sum.col}>{t(`${rows.length} ${noun[0]}`, `${rows.length} ${noun[1]}`)}</td>
        <td className={clsx(td, num)}>{sum.value}</td>{cols.length - sum.col - 1 > 0 && <td className={td} colSpan={cols.length - sum.col - 1} />}</>
    : <td className={td} colSpan={cols.length}>{t(`${rows.length} ${noun[0]}`, `${rows.length} ${noun[1]}`)}</td>;
  return (
    <>
      <Table head={<>{cols.map((c, i) => <th key={i} className={clsx(th, c.right && "text-right")}>{c.h}</th>)}</>} foot={foot}>
        {shown.map((r) => (
          <Row key={r.id} to={r.link}>
            {cols.map((c, i) => <td key={i} className={clsx(td, c.right && num)}>{c.cell(r)}</td>)}
          </Row>
        ))}
      </Table>
      {more}
    </>
  );
}

/** The record number in a list: a real link, in brand colour. */
export const code = "font-mono text-xs font-semibold text-brand-700 hover:underline whitespace-nowrap";
