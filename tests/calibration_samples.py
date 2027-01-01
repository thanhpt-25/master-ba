"""Synthetic SIer-style sample workbooks for the calibration tests (no real customer data)."""

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font


def brd_sample(path: Path) -> Path:
    """Title rows, a doc-info block, header on row 4, Japanese labels in another order."""
    wb = Workbook()
    cover = wb.active
    assert cover is not None
    cover.title = "表紙"
    cover["A1"] = "業務要件定義書"
    cover["A3"] = "文書ID"
    cover["A4"] = "版数"
    ws = wb.create_sheet("要件一覧")
    ws["A1"] = "要件一覧"
    ws["A2"] = "文書ID"
    ws["A3"] = "版"
    for col, text in enumerate(("No.", "要件ID", "要件名", "要件内容", "対象範囲", "備考"), 1):
        cell = ws.cell(row=4, column=col, value=text)
        cell.font = Font(bold=True)
    ws.column_dimensions["C"].width = 30
    ws.column_dimensions["D"].width = 60
    ws.cell(row=5, column=1, value=1)
    ws.cell(row=5, column=3, value="old sample data")
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def srs_sample(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "システム要求"
    for col, text in enumerate(("No.", "要求ID", "種別", "要求記述", "派生元", "受入観点"), 1):
        ws.cell(row=2, column=col, value=text)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def unreadable_sample(path: Path) -> Path:
    """A sheet with no table-looking header at all."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws["A1"] = "just a memo"
    wb.save(path)
    return path


def placeholder_xlsx_sample(path: Path) -> Path:
    """A Basic Design template asking for more than MasterBA writes (spec 58 section 4)."""
    from openpyxl.styles import Border, PatternFill, Side

    yellow = PatternFill(fill_type="solid", fgColor="FFFFFF00")
    thin = Side(style="thin")
    wb = Workbook()
    cover = wb.active
    assert cover is not None
    cover.title = "表紙"
    cover["A1"] = "基本設計書"
    cover["A3"] = "文書ID"  # bound by calibration: no candidate
    cover["A5"] = "承認印"
    cover["B5"].border = Border(left=thin, right=thin, top=thin, bottom=thin)
    cover["A6"] = "顧客担当者："
    cover["A7"] = "納品先"
    cover["B7"] = "〇〇株式会社"
    cover["A9"] = "レビュー日"
    cover["B9"].fill = yellow
    cover["A11"] = "{{delivery_note}}"
    ws = wb.create_sheet("画面一覧")
    ws["A1"] = "画面一覧"
    ws["A2"] = "作成日"  # bound by calibration: no candidate
    headers = ("No.", "項目ID", "種別", "画面名", "説明", "遷移条件", "備考")
    for col, text in enumerate(headers, 1):
        ws.cell(row=3, column=col, value=text)
    for col, value in enumerate((1, "SCR-01", "画面", "ログイン", "利用者が入る", "成功時"), 1):
        ws.cell(row=4, column=col, value=value)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def placeholder_docx_sample(path: Path) -> Path:
    """A Word Basic Design template (spec 58 section 5): every kind of candidate once."""
    import docx
    from docx.enum.text import WD_COLOR_INDEX
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    document = docx.Document()
    document.add_heading("基本設計書", level=1)
    info = document.add_table(rows=3, cols=2)
    for row, label in zip(info.rows, ("文書番号", "作成者", "承認印"), strict=True):
        row.cells[0].text = label
    document.add_heading("1. 結合テスト観点", level=1)
    document.add_paragraph("本章では結合テストの観点を記載する。")
    document.add_heading("2. 運用上の注意", level=1)
    document.add_paragraph("運用時の注意事項を記載してください。")
    document.add_paragraph("障害時の連絡先も記載してください。")
    document.add_heading("3. 画面一覧", level=1)
    screens = document.add_table(rows=3, cols=3)
    for cell, label in zip(screens.rows[0].cells, ("項目ID", "画面名", "遷移条件"), strict=True):
        cell.text = label
    note = document.add_paragraph()
    note.add_run("※この注記は提出前に削除すること").font.highlight_color = WD_COLOR_INDEX.YELLOW
    split = document.add_paragraph()
    split.add_run("納品日: {{deliv")
    split.add_run("ery_date}}")
    sdt = OxmlElement("w:sdt")
    props = OxmlElement("w:sdtPr")
    alias = OxmlElement("w:alias")
    alias.set(qn("w:val"), "顧客名")
    props.append(alias)
    sdt.append(props)
    content = OxmlElement("w:sdtContent")
    paragraph = OxmlElement("w:p")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "顧客名を入力"
    run.append(text)
    paragraph.append(run)
    content.append(paragraph)
    sdt.append(content)
    document.element.body.insert(len(document.element.body) - 1, sdt)
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))
    return path
