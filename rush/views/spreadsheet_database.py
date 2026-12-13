from django.shortcuts import get_object_or_404, render

from rush.models import SpreadsheetDatabase
from rush.models.utils import (
    SummernoteTextCleaner,
    infer_spreadsheet_columns,
    linkify_https,
    read_spreadsheet_rows,
)


def _clean_cell(value):
    """
    Keep numbers as-is; sanitize strings so they are safe to render as HTML,
    then turn bare https:// URLs into links.
    """
    if isinstance(value, (int, float)):
        return value
    return linkify_https(SummernoteTextCleaner.clean(str(value)))


def spreadsheet_database_view(request, slug: str):
    """
    Public page that renders a SpreadsheetDatabase as an interactive Tabulator table.
    """
    db = get_object_or_404(SpreadsheetDatabase, slug=slug)
    rows = read_spreadsheet_rows(db.file)
    body = rows[1:]

    titles = infer_spreadsheet_columns(rows)
    primary = set(db.primary_columns)
    columns = [{"title": title, "field": f"c{i}", "primary": title in primary} for i, title in enumerate(titles)]
    data = [{f"c{i}": _clean_cell(v) for i, v in enumerate(row)} for row in body]

    return render(
        request,
        "rush/spreadsheet_database.html",
        {"db": db, "table": {"columns": columns, "data": data}},
    )
