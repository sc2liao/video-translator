"""Read input text files; write .txt and .docx outputs."""
from pathlib import Path

from .languages import KANA

EAST_ASIAN_FONTS = {"ja": "Yu Gothic", "zh-TW": "Microsoft JhengHei"}


def read_text_file(path):
    """Lines of a text file: UTF-8 (with or without BOM), UTF-16, Big5 or Shift-JIS."""
    data = Path(path).read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16").splitlines()
    try:
        return data.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError:
        pass
    decoded = {}
    for enc in ("cp932", "cp950"):
        try:
            decoded[enc] = data.decode(enc)
        except UnicodeDecodeError:
            pass
    if "cp932" in decoded and KANA.search(decoded["cp932"]):
        return decoded["cp932"].splitlines()
    for enc in ("cp950", "cp932"):
        if enc in decoded:
            return decoded[enc].splitlines()
    return data.decode("utf-8", errors="replace").splitlines()


def write_txt(path, lines):
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _east_asian(rpr_owner, font):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    rpr = rpr_owner.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:eastAsia"), font)


def write_docx(path, title, headers, rows, col_langs=(), info_lines=(), col_widths_cm=None):
    """A Word document with a title, info lines and a table (header row repeats on each page)."""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Segoe UI"
    normal.font.size = Pt(10)
    first_cjk = next((l for l in col_langs if l in EAST_ASIAN_FONTS), "zh-TW")
    _east_asian(normal.element, EAST_ASIAN_FONTS[first_cjk])

    doc.add_heading(title, level=1)
    for line in info_lines:
        run = doc.add_paragraph().add_run(line)
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x60, 0x60, 0x60)

    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    widths = [Cm(w) for w in col_widths_cm] if col_widths_cm else None
    for i, (cell, text) in enumerate(zip(table.rows[0].cells, headers)):
        cell.paragraphs[0].add_run(text).bold = True
        if widths:
            cell.width = widths[i]
    header_flag = OxmlElement("w:tblHeader")
    header_flag.set(qn("w:val"), "true")
    table.rows[0]._tr.get_or_add_trPr().append(header_flag)

    for row in rows:
        cells = table.add_row().cells
        for i, (cell, text) in enumerate(zip(cells, row)):
            run = cell.paragraphs[0].add_run(text or "")
            lang = col_langs[i] if i < len(col_langs) else None
            if lang in EAST_ASIAN_FONTS:
                _east_asian(run._element, EAST_ASIAN_FONTS[lang])
            if widths:
                cell.width = widths[i]
    doc.save(str(path))
