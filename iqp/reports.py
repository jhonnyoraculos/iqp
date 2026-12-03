from __future__ import annotations

import io
import zipfile
from datetime import date, datetime

import matplotlib.pyplot as plt
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from iqp.services import metrics, punch_inconsistencies, ranking


GREEN = "#08783e"
BLUE = "#4c8df6"
RED = "#ff4b4b"
GRAY = "#667085"


def _fmt(value, suffix=""):
    if value is None:
        return "—"
    if isinstance(value, float):
        text = f"{value:.2f}".rstrip("0").rstrip(".")
        return f"{text}{suffix}".replace(".", ",")
    return f"{value}{suffix}"


def automatic_analysis(frame: pd.DataFrame, ranges: dict) -> str:
    m = metrics(frame)
    if not m["employees"]:
        return "Não há dados válidos no período selecionado."
    rank = ranking(frame, ranges)
    text = [
        f"Foram avaliados {m['employees']} colaboradores, com regularidade de {_fmt(m['punch_regularity'], '%')} e média diária de {_fmt(m['avg_score'])} pontos."
    ]
    if m["punch_regularity"] is not None:
        if m["punch_regularity"] >= 95:
            text.append("O resultado geral está na faixa Excelente.")
        elif m["punch_regularity"] < 70:
            text.append("O resultado geral está em faixa crítica e recomenda acompanhamento imediato das ocorrências recorrentes.")
        else:
            text.append("Há oportunidade de elevar a regularidade com foco nos tipos de batida mais ausentes.")
    if not rank.empty:
        text.append(f"A maior regularidade do período é de {rank.iloc[0]['Colaborador']} ({_fmt(rank.iloc[0]['Regularidade'], '%')}).")
    if m["short_lunches"]:
        text.append(f"Foram identificados {m['short_lunches']} intervalos abaixo do previsto, somando {m['minutes_below']} minutos.")
    return " ".join(text)


def chart_png(frame: pd.DataFrame, dpi: int = 180) -> bytes:
    fig, axes = plt.subplots(1, 2, figsize=(11.4, 4.4), facecolor="white")
    inc = punch_inconsistencies(frame)
    axes[0].barh(inc["Tipo"], inc["Total"], color="#7197c3")
    axes[0].invert_yaxis()
    axes[0].set_title("Inconsistências por tipo")
    axes[0].spines[["top", "right", "left"]].set_visible(False)
    axes[0].grid(axis="x", alpha=.15)
    if not frame.empty:
        evolution = frame[frame["avaliado"] == True].copy()  # noqa: E712
        evolution["data"] = pd.to_datetime(evolution["data"])
        evolution = evolution.groupby("data").agg(corretas=("creditos_regularidade", "sum"), esperadas=("batidas_esperadas", "sum"))
        evolution["regularidade"] = evolution["corretas"] / evolution["esperadas"] * 100
        axes[1].plot(evolution.index, evolution["regularidade"], marker="o", color=BLUE, linewidth=2)
    axes[1].set_ylim(0, 100)
    axes[1].set_title("Evolução da regularidade")
    axes[1].set_ylabel("%")
    axes[1].spines[["top", "right"]].set_visible(False)
    axes[1].grid(alpha=.15)
    fig.autofmt_xdate()
    fig.tight_layout()
    out = io.BytesIO()
    fig.savefig(out, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out.getvalue()


def build_pdf(
    frame: pd.DataFrame,
    ranges: dict,
    company_name: str,
    period_start: date,
    period_end: date,
    logo: bytes | None = None,
) -> bytes:
    out = io.BytesIO()
    doc = SimpleDocTemplate(
        out, pagesize=A4, rightMargin=14 * mm, leftMargin=14 * mm,
        topMargin=14 * mm, bottomMargin=14 * mm,
        title="Relatório IQP",
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="TitleCenter", parent=styles["Title"], alignment=TA_CENTER, textColor=colors.HexColor("#16202a")))
    story = []
    if logo:
        try:
            story.append(Image(io.BytesIO(logo), width=35 * mm, height=18 * mm, kind="proportional"))
        except Exception:
            pass
    story += [
        Paragraph(company_name, styles["TitleCenter"]),
        Paragraph("IQP — Indicador de Qualidade de Ponto", styles["Heading2"]),
        Paragraph(f"Período: {period_start:%d/%m/%Y} a {period_end:%d/%m/%Y} · Emissão: {datetime.now():%d/%m/%Y %H:%M}", styles["Normal"]),
        Spacer(1, 6 * mm),
    ]
    m = metrics(frame)
    cards = [
        ["Colaboradores", "Pontos", "Média diária", "Regularidade"],
        [_fmt(m["employees"]), _fmt(m["score"]), _fmt(m["avg_score"]), _fmt(m["punch_regularity"], "%")],
        ["Inconsistências", "Batidas ausentes", "Almoços reduzidos", "Média almoço"],
        [_fmt(m["inconsistencies"]), _fmt(m["missing_punches"]), _fmt(m["short_lunches"]), _fmt(m["avg_lunch"], " min")],
    ]
    table = Table(cards, colWidths=[45 * mm] * 4, repeatRows=0)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef3f8")),
        ("BACKGROUND", (0, 2), (-1, 2), colors.HexColor("#eef3f8")),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.HexColor(GREEN)),
        ("TEXTCOLOR", (0, 3), (-1, 3), colors.HexColor("#16202a")),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("FONTNAME", (0, 3), (-1, 3), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), .25, colors.HexColor("#d6dbe1")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("TOPPADDING", (0, 0), (-1, -1), 7),
    ]))
    story += [table, Spacer(1, 6 * mm), Paragraph("Análise automática", styles["Heading2"]), Paragraph(automatic_analysis(frame, ranges), styles["BodyText"]), Spacer(1, 5 * mm)]
    chart = chart_png(frame)
    story += [Image(io.BytesIO(chart), width=180 * mm, height=70 * mm, kind="proportional"), PageBreak()]
    story.append(Paragraph("Ranking completo", styles["Heading2"]))
    rank = ranking(frame, ranges)
    if rank.empty:
        story.append(Paragraph("Sem dados válidos.", styles["Normal"]))
    else:
        rank_rows = [["#", "Colaborador", "Dias", "Pontos", "Regularidade", "Classificação"]]
        for i, row in rank.iterrows():
            rank_rows.append([i + 1, str(row["Colaborador"])[:38], int(row["Dias"]), _fmt(float(row["Pontos"])), _fmt(row["Regularidade"], "%"), row["Classificação"]])
        rt = Table(rank_rows, colWidths=[10 * mm, 65 * mm, 18 * mm, 20 * mm, 30 * mm, 35 * mm], repeatRows=1)
        rt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#16202a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f8fa")]),
            ("GRID", (0, 0), (-1, -1), .25, colors.HexColor("#d6dbe1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(rt)
    story += [PageBreak(), Paragraph("Histórico detalhado", styles["Heading2"])]
    details = [["Data", "Colaborador", "Situação", "Ausentes", "Pontos", "Observações"]]
    for _, row in frame.sort_values("data", ascending=False).iterrows():
        details.append([
            pd.to_datetime(row["data"]).strftime("%d/%m/%Y"), str(row["colaborador"])[:28],
            str(row["situacao"]).title(), int(row["batidas_ausentes"]), _fmt(float(row["pontos"])),
            str(row["observacoes"] or "")[:42],
        ])
    dt = Table(details, colWidths=[22 * mm, 50 * mm, 27 * mm, 20 * mm, 18 * mm, 45 * mm], repeatRows=1)
    dt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#16202a")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f8fa")]),
        ("GRID", (0, 0), (-1, -1), .2, colors.HexColor("#d6dbe1")),
    ]))
    story.append(dt)

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor(GRAY))
        canvas.drawCentredString(A4[0] / 2, 7 * mm, f"IQP · Página {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()


def build_excel(frame: pd.DataFrame, ranges: dict) -> bytes:
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="xlsxwriter") as writer:
        pd.DataFrame([metrics(frame)]).to_excel(writer, sheet_name="Indicadores", index=False)
        ranking(frame, ranges).to_excel(writer, sheet_name="Ranking", index=False)
        frame.to_excel(writer, sheet_name="Dados detalhados", index=False)
        workbook = writer.book
        header = workbook.add_format({"bold": True, "font_color": "white", "bg_color": "#16202A"})
        for sheet_name, worksheet in writer.sheets.items():
            worksheet.freeze_panes(1, 0)
            worksheet.autofilter(0, 0, 0, max(0, worksheet.dim_colmax))
            worksheet.set_row(0, 22, header)
            worksheet.set_column(0, max(0, worksheet.dim_colmax), 18)
    return out.getvalue()


def build_png_zip(frame: pd.DataFrame, ranges: dict, company_name: str, period: str) -> bytes:
    """Cria páginas PNG A4 a 300 DPI e empacota quando há mais de uma."""
    pages = []
    m = metrics(frame)
    rank = ranking(frame, ranges)
    fig = plt.figure(figsize=(8.27, 11.69), dpi=300, facecolor="white")
    fig.text(.08, .95, company_name, fontsize=18, fontweight="bold")
    fig.text(.08, .92, "IQP — Indicador de Qualidade de Ponto", fontsize=13)
    fig.text(.08, .895, period, fontsize=9, color=GRAY)
    labels = ["Colaboradores", "Pontos", "Regularidade", "Inconsistências"]
    values = [m["employees"], m["score"], _fmt(m["punch_regularity"], "%"), m["inconsistencies"]]
    for i, (label, value) in enumerate(zip(labels, values)):
        x = .08 + i * .22
        fig.text(x, .84, label, fontsize=8, color=GRAY)
        fig.text(x, .805, str(value), fontsize=18, fontweight="bold", color=GREEN if i == 2 else "#16202a")
    ax = fig.add_axes([.1, .48, .8, .24])
    inc = punch_inconsistencies(frame)
    ax.barh(inc["Tipo"], inc["Total"], color="#7197c3")
    ax.invert_yaxis(); ax.spines[["top", "right", "left"]].set_visible(False); ax.set_title("Inconsistências por tipo", loc="left")
    fig.text(.08, .42, "Análise automática", fontsize=12, fontweight="bold")
    fig.text(.08, .38, automatic_analysis(frame, ranges), fontsize=8, wrap=True)
    out = io.BytesIO(); fig.savefig(out, format="png", dpi=300, bbox_inches="tight", facecolor="white"); plt.close(fig)
    pages.append(("pagina_01.png", out.getvalue()))
    for page_no, start in enumerate(range(0, len(rank), 25), 2):
        chunk = rank.iloc[start : start + 25]
        fig, ax = plt.subplots(figsize=(8.27, 11.69), dpi=300, facecolor="white")
        ax.axis("off"); ax.set_title("Ranking de regularidade", loc="left", fontsize=15, pad=20)
        data = [[i + start + 1, r["Colaborador"], int(r["Dias"]), _fmt(float(r["Pontos"])), _fmt(r["Regularidade"], "%"), r["Classificação"]] for i, (_, r) in enumerate(chunk.iterrows())]
        table = ax.table(cellText=data, colLabels=["#", "Colaborador", "Dias", "Pontos", "Regularidade", "Classificação"], loc="upper center", cellLoc="left", colLoc="left")
        table.auto_set_font_size(False); table.set_fontsize(7); table.scale(1, 1.5)
        out = io.BytesIO(); fig.savefig(out, format="png", dpi=300, bbox_inches="tight", facecolor="white"); plt.close(fig)
        pages.append((f"pagina_{page_no:02d}.png", out.getvalue()))
    if len(pages) == 1:
        return pages[0][1]
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in pages:
            zf.writestr(name, content)
    return archive.getvalue()
