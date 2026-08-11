from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .csv_exporter import COLUMNS, _display


def write_ranked_xlsx(
    path: Path,
    jobs: Iterable[dict[str, Any]],
    *,
    rules: dict[str, Any],
    profile: dict[str, Any],
) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.formatting.rule import CellIsRule
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.worksheet.table import Table, TableStyleInfo
    except ImportError as exc:
        raise RuntimeError(
            "缺少 openpyxl，请先运行 pip install -r requirements.txt"
        ) from exc

    rows = list(jobs)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "岗位排名"
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A2"
    headers = [label for _, label in COLUMNS]
    sheet.append(headers)
    for job in rows:
        sheet.append([_display(job.get(key, "")) for key, _ in COLUMNS])

    header_fill = PatternFill("solid", fgColor="38306B")
    header_font = Font(color="FFFFFF", bold=True)
    light_line = Side(style="thin", color="E7E5EE")
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center")
        cell.border = Border(bottom=light_line)
    sheet.row_dimensions[1].height = 28

    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.border = Border(bottom=light_line)
        sheet.row_dimensions[row[0].row].height = 42

    if rows:
        table = Table(displayName="JobRankingTable", ref=f"A1:Q{len(rows) + 1}")
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium4",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        sheet.add_table(table)
        score_column = "E"
        sheet.conditional_formatting.add(
            f"{score_column}2:{score_column}{len(rows) + 1}",
            CellIsRule(
                operator="greaterThanOrEqual",
                formula=["80"],
                fill=PatternFill("solid", fgColor="DDF4E8"),
            ),
        )
        sheet.conditional_formatting.add(
            f"{score_column}2:{score_column}{len(rows) + 1}",
            CellIsRule(
                operator="lessThan",
                formula=["60"],
                fill=PatternFill("solid", fgColor="FCE8E6"),
            ),
        )
        for index in range(2, len(rows) + 2):
            id_cell = sheet.cell(index, 16)
            id_cell.value = f"ID {id_cell.value}"
            id_cell.number_format = "@"
            id_cell.quotePrefix = True
            link_cell = sheet.cell(index, 17)
            if link_cell.value:
                target = str(link_cell.value)
                link_cell.hyperlink = target
                link_cell.value = "打开岗位"
                link_cell.style = "Hyperlink"

    widths = {
        "A": 8,
        "B": 34,
        "C": 18,
        "D": 20,
        "E": 10,
        "F": 16,
        "G": 12,
        "H": 14,
        "I": 14,
        "J": 14,
        "K": 14,
        "L": 12,
        "M": 44,
        "N": 44,
        "O": 40,
        "P": 23,
        "Q": 48,
    }
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width
    sheet.auto_filter.ref = f"A1:Q{max(len(rows) + 1, 1)}"

    info = workbook.create_sheet("评分说明")
    info.sheet_view.showGridLines = False
    info.append(["评分规则版本", rules.get("version", "")])
    education = profile.get("education", "")
    if isinstance(education, dict):
        education = "，".join(
            str(value)
            for value in (
                education.get("graduation_year"),
                education.get("highest_degree"),
                education.get("graduate_major"),
            )
            if value
        )
    info.append(["画像", education])
    info.append([])
    info.append(["维度", "满分"])
    labels = {
        "direction": "方向匹配",
        "skill": "技术能力匹配",
        "experience": "实际经历匹配",
        "education": "学历专业匹配",
        "career_value": "职业发展价值",
        "hard_requirement": "硬性门槛",
    }
    for key, score in rules.get("weights", {}).items():
        info.append([labels.get(key, key), score])
    info.append([])
    info.append(["分数下限", "推荐等级"])
    for threshold, label in rules.get("recommendation_thresholds", []):
        info.append([threshold, label])
    info.column_dimensions["A"].width = 24
    info.column_dimensions["B"].width = 52
    for cell in info[4]:
        cell.fill = header_fill
        cell.font = header_font
    for row in info.iter_rows():
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
