import os
from dataclasses import asdict, dataclass

from django.contrib.staticfiles import finders
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse

from rush.models import Channel, SearchTermSynonyms, SpreadsheetDatabase, SpreadsheetDatabaseProblemReport
from rush.models.utils import (
    SummernoteTextCleaner,
    infer_spreadsheet_columns,
    linkify_urls,
    read_spreadsheet_rows,
)
from rush.views.channels import (
    get_channel_query_parameter,
    get_database_in_channel_or_raise,
    get_request_channel_or_raise,
)


@dataclass(frozen=True)
class PageContext:
    """Context every page on the subdomain needs: the channel query and stylesheets."""

    # '?channel=<name>' to carry a non-default channel into links, or ''.
    channel_query: str
    stylesheets: list[str]

    @staticmethod
    def _versioned_static_url(path: str) -> str:
        """
        URL of a static file, with its last-modified time as ?v= so browsers fetch the
        new version after it changes instead of reusing a cached copy.
        """
        url = static(path)
        found = finders.find(path)
        return f"{url}?v={int(os.path.getmtime(found))}" if found else url

    @classmethod
    def from_channel(cls, channel: Channel) -> "PageContext":
        query = get_channel_query_parameter(channel)
        return cls(
            channel_query="" if query.is_default_channel else query.param,
            stylesheets=[
                cls._versioned_static_url("css/fonts.css"),
                cls._versioned_static_url("css/spreadsheet_database.css"),
            ],
        )


def spreadsheet_database_index_view(request):
    """The subdomain's root: every database on the requested channel."""
    channel = get_request_channel_or_raise(request)
    databases = SpreadsheetDatabase.objects.filter(channels=channel).order_by("title")
    return render(
        request,
        "rush/spreadsheet_database_index.html",
        {
            **asdict(PageContext.from_channel(channel)),
            "databases": [(db, db.get_absolute_url(channel=channel.name)) for db in databases],
        },
    )


def spreadsheet_database_view(request, slug: str):
    """A database rendered as an interactive Tabulator table."""
    channel = get_request_channel_or_raise(request)
    db = get_database_in_channel_or_raise(slug, channel)
    page = PageContext.from_channel(channel)

    rows = read_spreadsheet_rows(db.file)
    titles = infer_spreadsheet_columns(rows)
    primary = set(db.primary_columns)
    columns = [{"title": title, "field": f"c{i}", "primary": title in primary} for i, title in enumerate(titles)]

    def _clean_cell(value):
        """
        Keep numbers as-is; sanitize strings so they are safe to render as HTML,
        then turn bare http(s):// URLs into links.
        """
        if isinstance(value, (int, float)):
            return value
        return linkify_urls(SummernoteTextCleaner.clean(str(value)))
    
    data = [{f"c{i}": _clean_cell(v) for i, v in enumerate(row)} for row in rows[1:]]

    return render(
        request,
        "rush/spreadsheet_database.html",
        {
            **asdict(page),
            "db": db,
            "table": {
                "columns": columns,
                "data": data,
                # Groups of terms the search box treats as meaning the same thing.
                "synonyms": [group.term_list for group in SearchTermSynonyms.objects.all()],
                # For the "Something looks wrong?" form on each row.
                "report": {
                    "url": reverse("spreadsheet_database_report", kwargs={"slug": db.slug})
                    + page.channel_query,
                    "csrfToken": get_token(request),
                    "consentText": SpreadsheetDatabaseProblemReport.CONSENT_TEXT,
                },
            },
        },
    )
