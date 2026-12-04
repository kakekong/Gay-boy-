"""Rincian Penjualan Bersih Barang per Pelanggan, printed the way Accurate
prints it: customer, then item, then each invoice line, with "Total dari …"
under every item and every customer, and a grand total at the end."""
from __future__ import annotations

import io
from datetime import date

TITLE = "Rincian Penjualan Bersih Barang per Pelanggan"
HEAD = ["No. Detil", "Tanggal detil", "Keterangan Detil", "Tipe Faktur",
        "Kuantitas", "Nilai Penjualan", "Harga Pokok Penj.", "Laba kotor"]

_BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def tgl(d) -> str:
    if not d:
        return ""
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return f"{d.day:02d} {_BULAN[d.month - 1]} {d.year}"


def num(v, dec: int = 2) -> str:
    return f"{float(v or 0):,.{dec}f}"


def period(data: dict) -> str:
    return f"Dari {tgl(data['from'])} s/d {tgl(data['to'])}"


def render_xlsx(data: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    wb = Workbook()
    ws = wb.active
    ws.title = "Penjualan per Pelanggan"
    bold = Font(bold=True)
    thin = Side(style="thin")
    right = Alignment(horizontal="right")
    ws.append([TITLE]); ws["A1"].font = Font(bold=True, size=14)
    ws.append([period(data)])
    ws.append([])
    ws.append(["No. Pelanggan", "Nama Pelanggan"])
    ws.append(["  No. Barang", "Desk Barang"])
    ws.append(HEAD)
    for r in range(4, 7):
        for c in ws[r]:
            c.font = bold
    for c in ws[6]:
        c.border = Border(bottom=thin)
    money = "#,##0.00"

    def total_row(label, x, level):
        ws.append([("  " * level) + label, None, None, None, x["qty"], x["sales"], x["cost"], x["profit"]])
        for i, c in enumerate(ws[ws.max_row], 1):
            c.font = bold
            if i >= 5:
                c.border = Border(top=thin)
                c.number_format = money

    for cu in data["customers"]:
        ws.append([cu["code"] or "—", cu["name"]])
        for c in ws[ws.max_row]:
            c.font = bold
        for it in cu["items"]:
            ws.append(["  " + (it["code"] or "—"), it["name"]])
            for row in it["rows"]:
                ws.append(["    " + row["number"], tgl(row["date"]), row["note"] or "", row["type"],
                           row["qty"], row["sales"], row["cost"], row["profit"]])
                for i in (5, 6, 7, 8):
                    ws.cell(ws.max_row, i).number_format = money
            total_row(f"Total dari {it['code'] or it['name']}", it, 1)
        total_row(f"Total dari {cu['code'] or cu['name']}", cu, 0)
    ws.append([])
    total_row("Total", data["totals"], 0)
    for col, w in zip("ABCDEFGH", (22, 34, 30, 16, 12, 18, 18, 18)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=6):
        for c in row[4:8]:
            c.alignment = right
    ws.freeze_panes = "A7"
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def render_pdf(data: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title=TITLE)
    title = ParagraphStyle("t", fontName="Times-Bold", fontSize=17, alignment=1, leading=21)
    sub = ParagraphStyle("s", fontName="Helvetica-Bold", fontSize=10, alignment=1, leading=13)
    cell = ParagraphStyle("c", fontName="Helvetica", fontSize=8, leading=10)
    cellb = ParagraphStyle("cb", parent=cell, fontName="Helvetica-Bold")
    cellbr = ParagraphStyle("cbr", parent=cellb, alignment=2)

    def P(t, st=cell):
        from xml.sax.saxutils import escape
        return Paragraph(escape(str(t or "")), st)

    flow = [Paragraph(TITLE, title), Spacer(1, 2 * mm), Paragraph(period(data), sub), Spacer(1, 4 * mm)]
    rows = [[P("No. Pelanggan", cellb), P("Nama Pelanggan", cellb), "", "", "", "", "", ""],
            [P("   No. Barang", cellb), P("Desk Barang", cellb), "", "", "", "", "", ""],
            [P(h, cellbr if i >= 4 else cellb) for i, h in enumerate(HEAD)]]
    style = [("LINEBELOW", (0, 2), (-1, 2), 0.8, colors.black),
             ("LINEABOVE", (0, 0), (-1, 0), 0.8, colors.black),
             ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("ALIGN", (4, 2), (-1, -1), "RIGHT"),
             ("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 8),
             ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]

    def total(label, x, indent):
        rows.append([P((" " * indent) + label, cellb), "", "", "",
                     num(x["qty"]), num(x["sales"]), num(x["cost"]), num(x["profit"])])
        r = len(rows) - 1
        style.extend([("LINEABOVE", (4, r), (-1, r), 0.6, colors.black),
                      ("FONTNAME", (4, r), (-1, r), "Helvetica-Bold"),
                      ("SPAN", (0, r), (3, r))])

    for cu in data["customers"]:
        rows.append([P(cu["code"] or "—", cellb), P(cu["name"], cellb), "", "", "", "", "", ""])
        r = len(rows) - 1
        style.extend([("SPAN", (1, r), (3, r)), ("LINEABOVE", (0, r), (-1, r), 0.6, colors.black)])
        for it in cu["items"]:
            rows.append([P("   " + (it["code"] or "—")), P(it["name"]), "", "", "", "", "", ""])
            style.append(("SPAN", (1, len(rows) - 1), (3, len(rows) - 1)))
            for row in it["rows"]:
                rows.append([P(" " * 6 + row["number"]), P(tgl(row["date"])), P(row["note"] or ""),
                             P(row["type"]), num(row["qty"]), num(row["sales"]), num(row["cost"]),
                             num(row["profit"])])
            total(f"Total dari {it['code'] or it['name']}", it, 3)
        total(f"Total dari {cu['code'] or cu['name']}", cu, 0)
    total("Total", data["totals"], 0)
    style.append(("LINEABOVE", (0, len(rows) - 1), (-1, len(rows) - 1), 1.2, colors.black))
    w = doc.width
    t = Table(rows, colWidths=[w * x for x in (0.13, 0.11, 0.2, 0.1, 0.08, 0.13, 0.13, 0.12)],
              repeatRows=3)
    t.setStyle(TableStyle(style))
    flow.append(t)
    doc.build(flow)
    return buf.getvalue()
