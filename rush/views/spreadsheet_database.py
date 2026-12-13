from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse

from rush.models import SearchTermSynonyms, SpreadsheetDatabase
from rush.models.utils import (
    SummernoteTextCleaner,
    infer_spreadsheet_columns,
    linkify_urls,
    read_spreadsheet_rows,
)


def _clean_cell(value):
    """
    Keep numbers as-is; sanitize strings so they are safe to render as HTML,
    then turn bare http(s):// URLs into links.
    """
    if isinstance(value, (int, float)):
        return value
    return linkify_urls(SummernoteTextCleaner.clean(str(value)))


def render_spreadsheet_database_html(request, db: SpreadsheetDatabase) -> str:
    """
    Render the full HTML page for a SpreadsheetDatabase. Asset URLs are absolute,
    so the HTML also works when served from somewhere else (e.g. through GraphQL).
    """
    rows = read_spreadsheet_rows(db.file)
    body = rows[1:]

    titles = infer_spreadsheet_columns(rows)
    primary = set(db.primary_columns)
    columns = [{"title": title, "field": f"c{i}", "primary": title in primary} for i, title in enumerate(titles)]
    data = [{f"c{i}": _clean_cell(v) for i, v in enumerate(row)} for row in body]

    return render_to_string(
        "rush/spreadsheet_database.html",
        {
            "db": db,
            "table": {
                "columns": columns,
                "data": data,
                # Groups of terms the search box treats as meaning the same thing.
                "synonyms": [group.term_list for group in SearchTermSynonyms.objects.all()],
                # For the "Something looks wrong?" form on each row.
                "report": {
                    "graphqlUrl": request.build_absolute_uri(reverse("graphql")),
                    "slug": db.slug,
                    "consentText": "By entering in your email or phone number, you give consent to the RUSH Initiative " + 
                        "to store your contact information and use it for the sole purpose of contacting you to discuss " + 
                        "the quality or accuracy of information presented on this website.",
                },
            },
            "stylesheets": [
                request.build_absolute_uri(static("css/fonts.css")),
                request.build_absolute_uri(static("css/spreadsheet_database.css")),
            ],
        },
        request=request,
    )


def spreadsheet_database_view(request, slug: str):
    """
    Public page that renders a SpreadsheetDatabase as an interactive Tabulator table.
    """
    db = get_object_or_404(SpreadsheetDatabase, slug=slug)
    return HttpResponse(render_spreadsheet_database_html(request, db))
