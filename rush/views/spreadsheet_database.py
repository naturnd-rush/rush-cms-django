import csv
import io

from django.shortcuts import get_object_or_404, render

from rush.models import SpreadsheetDatabase
from rush.models.utils import SummernoteTextCleaner


def _clean_cell(value):
    """
    Keep numbers as-is; sanitize strings so they are safe to render as HTML.
    """
    if isinstance(value, (int, float)):
        return value
    return SummernoteTextCleaner.clean(str(value))


def _read_rows(db: SpreadsheetDatabase) -> list[list]:
    """
    Read the uploaded spreadsheet into a list of rows (the first row is the header).
    """
    with db.file.open("rb") as f:
        raw = f.read()
    if db.file.name.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        sheet = load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active
        return [["" if v is None else v for v in row] for row in sheet.iter_rows(values_only=True)]
    text = raw.decode("utf-8-sig", errors="replace")
    return list(csv.reader(io.StringIO(text)))


def spreadsheet_database_view(request, slug: str):
    """
    Public page that renders a SpreadsheetDatabase as an interactive Tabulator table.
    """
    db = get_object_or_404(SpreadsheetDatabase, slug=slug)
    rows = _read_rows(db)
    header, body = (rows[0], rows[1:]) if rows else ([], [])

    columns = [{"title": str(title) or f"Column {i + 1}", "field": f"c{i}"} for i, title in enumerate(header)]
    data = [{f"c{i}": _clean_cell(v) for i, v in enumerate(row)} for row in body]

    return render(
        request,
        "rush/spreadsheet_database.html",
        {"db": db, "table": {"columns": columns, "data": data}},
    )
