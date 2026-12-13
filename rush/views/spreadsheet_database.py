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


def spreadsheet_database_view(request, slug: str):
    """
    Public page that renders a SpreadsheetDatabase as an interactive Tabulator table.
    """
    db = get_object_or_404(SpreadsheetDatabase, slug=slug)
    rows = db.read_rows()
    body = rows[1:]

    columns = [{"title": title, "field": f"c{i}"} for i, title in enumerate(db.infer_columns(rows))]
    data = [{f"c{i}": _clean_cell(v) for i, v in enumerate(row)} for row in body]

    return render(
        request,
        "rush/spreadsheet_database.html",
        {"db": db, "table": {"columns": columns, "data": data}},
    )
