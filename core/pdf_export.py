"""Turn markdown-style study notes into a clean PDF (reportlab, pure Python)."""
import io
import os
import re
from datetime import datetime
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (HRFlowable, ListFlowable, ListItem, Paragraph,
                                Preformatted, SimpleDocTemplate, Spacer)

GREEN = colors.HexColor("#0b6e4f")


def _now() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Africa/Addis_Ababa"))
    except Exception:
        return datetime.now()
_FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu",
              "C:/Windows/Fonts", "/Library/Fonts"]


def _register_fonts() -> tuple[str, str, str, str]:
    """Prefer DejaVu (supports math symbols). Fall back to built-in Helvetica."""
    for d in _FONT_DIRS:
        reg = os.path.join(d, "DejaVuSans.ttf")
        if os.path.exists(reg):
            try:
                pdfmetrics.registerFont(TTFont("DV", reg))
                bold = os.path.join(d, "DejaVuSans-Bold.ttf")
                ital = os.path.join(d, "DejaVuSans-Oblique.ttf")
                mono = os.path.join(d, "DejaVuSansMono.ttf")
                pdfmetrics.registerFont(TTFont("DV-B", bold if os.path.exists(bold) else reg))
                pdfmetrics.registerFont(TTFont("DV-I", ital if os.path.exists(ital) else reg))
                pdfmetrics.registerFont(TTFont("DV-M", mono if os.path.exists(mono) else reg))
                pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-B", italic="DV-I", boldItalic="DV-B")
                return "DV", "DV-B", "DV-I", "DV-M"
            except Exception:
                pass
    return "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Courier"


def _inline(txt: str) -> str:
    """Escape XML, then apply **bold**, *italic* and `code`."""
    t = escape(txt)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", t)
    t = re.sub(r"`(.+?)`", r"<font face='Courier'>\1</font>", t)
    return t


def build_pdf(title: str, markdown: str, author: str = "") -> bytes:
    base, bold, ital, mono = _register_fonts()
    st = {
        "title": ParagraphStyle("t", fontName=bold, fontSize=20, leading=25, textColor=GREEN, spaceAfter=4),
        "meta": ParagraphStyle("m", fontName=base, fontSize=9, textColor=colors.grey, spaceAfter=10),
        "h1": ParagraphStyle("h1", fontName=bold, fontSize=15, leading=19, textColor=GREEN, spaceBefore=12, spaceAfter=4),
        "h2": ParagraphStyle("h2", fontName=bold, fontSize=12.5, leading=16, spaceBefore=9, spaceAfter=3),
        "h3": ParagraphStyle("h3", fontName=bold, fontSize=11, leading=14, spaceBefore=6, spaceAfter=2),
        "p": ParagraphStyle("p", fontName=base, fontSize=10.5, leading=15, alignment=TA_LEFT, spaceAfter=5),
        "code": ParagraphStyle("c", fontName=mono, fontSize=8.5, leading=11, backColor=colors.HexColor("#f3f4f6"),
                               borderPadding=5, spaceBefore=4, spaceAfter=8),
    }

    story = [Paragraph(escape(title), st["title"]),
             Paragraph(escape(f"ASTU Study Companion · {author + ' · ' if author else ''}"
                              f"{_now():%d %b %Y}"), st["meta"]),
             HRFlowable(width="100%", thickness=1, color=GREEN, spaceAfter=8)]

    lines, i = markdown.replace("\r\n", "\n").split("\n"), 0
    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("```"):                      # code block
            i += 1
            block = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            story.append(Preformatted("\n".join(block)[:6000], st["code"]))
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", stripped)
        if m:
            level = min(len(m.group(1)), 3)
            story.append(Paragraph(_inline(m.group(2)), st[f"h{level}"]))
            i += 1
            continue
        if re.match(r"^([-*•])\s+", stripped) or re.match(r"^\d+[.)]\s+", stripped):
            ordered = bool(re.match(r"^\d+[.)]\s+", stripped))
            items = []
            while i < len(lines):
                s2 = lines[i].strip()
                mm = re.match(r"^(?:[-*•]|\d+[.)])\s+(.*)", s2)
                if not mm or bool(re.match(r"^\d+[.)]\s+", s2)) != ordered:
                    break
                items.append(ListItem(Paragraph(_inline(mm.group(1)), st["p"]), leftIndent=14))
                i += 1
            story.append(ListFlowable(items, bulletType="1" if ordered else "bullet",
                                      bulletFontName=base, bulletFontSize=10.5,
                                      bulletFormat="%s." if ordered else None, leftIndent=14))
            continue
        if re.match(r"^[-_*]{3,}$", stripped):
            story.append(HRFlowable(width="100%", thickness=0.5, color=colors.lightgrey, spaceBefore=4, spaceAfter=4))
            i += 1
            continue
        para = [stripped]                                    # paragraph: join wrapped lines
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(
                r"^(#{1,6}\s|[-*•]\s|\d+[.)]\s|```|[-_*]{3,}$)", lines[i].strip()):
            para.append(lines[i].strip())
            i += 1
        story.append(Paragraph(_inline(" ".join(para)), st["p"]))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(base, 8)
        canvas.setFillColor(colors.grey)
        canvas.drawString(2 * cm, 1.2 * cm, "ASTU Study Companion")
        canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                      topMargin=2 * cm, bottomMargin=2 * cm, title=title,
                      author=author or "ASTU Study Companion").build(
        story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
