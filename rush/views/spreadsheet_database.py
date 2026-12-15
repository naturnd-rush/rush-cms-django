import os
from dataclasses import asdict, dataclass

from django.contrib.staticfiles import finders
from urllib.parse import urlencode

from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse

from rush.models import Channel, SpreadsheetDatabase, SpreadsheetDatabaseProblemReport
from rush.spreadsheet_search import Synonyms, load_table, parse_query, search_databases
from rush.views.channels import (
    get_channel_query_parameter,
    get_database_in_channel_or_raise,
    get_request_channel_or_raise,
)


@dataclass(frozen=True)
class PageContext:
    """Context every page on the subdomain needs: the channel query, stylesheets and scripts."""

    # '?channel=<name>' to carry a non-default channel into links, or ''.
    channel_query: str
    stylesheets: list[str]
    scripts: list[str]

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
            scripts=[cls._versioned_static_url("js/database_table.js")],
        )


def _with_query(url: str, query: str) -> str:
    """The URL with ?q=<query> (or &q=) added."""
    return f"{url}{'&' if '?' in url else '?'}{urlencode({'q': query})}"


def spreadsheet_database_index_view(request):
    """
    The subdomain's root: every database on the requested channel, or with ?q= the
    entries that match across all of them. With ?fragment=1 only the list/results
    part of the page is returned, for the search box to swap in as you type.
    """
    channel = get_request_channel_or_raise(request)
    page = PageContext.from_channel(channel)
    databases = list(SpreadsheetDatabase.objects.filter(channels=channel).order_by("title"))
    query = request.GET.get("q", "").strip()
    results = (
        search_databases(databases, query, lambda db: _with_query(db.get_absolute_url(channel=channel.name), query))
        if query
        else []
    )
    context = {
        **asdict(page),
        # Kept in the search form, for a non-default channel.
        "channel_name": channel.name if page.channel_query else "",
        "canonical_url": request.build_absolute_uri(reverse("spreadsheet_database_index")),
        "databases": [(db, db.get_absolute_url(channel=channel.name)) for db in databases],
        "query": query,
        "results": results,
        "match_count": sum(r.count for r in results),
    }
    if request.GET.get("fragment"):
        return render(request, "rush/_spreadsheet_database_index_results.html", context)
    return render(request, "rush/spreadsheet_database_index.html", context)


def _search_rows(request, db: SpreadsheetDatabase) -> tuple[str, list[dict], int]:
    """The ?q= query, the rows it matches (highlighted, best first; every row without one) and the row total."""
    table = load_table(db)
    query = request.GET.get("q", "").strip()
    terms = parse_query(query, Synonyms.load()) if query else []
    return query, [hit.highlighted_row(terms) for hit in table.search(terms)], len(table.data)


def spreadsheet_database_view(request, slug: str):
    """A database rendered as an interactive Tabulator table. Takes ?q= to start with a search."""
    channel = get_request_channel_or_raise(request)
    db = get_database_in_channel_or_raise(slug, channel)
    page = PageContext.from_channel(channel)
    query, rows, total = _search_rows(request, db)

    return render(
        request,
        "rush/spreadsheet_database.html",
        {
            **asdict(page),
            "db": db,
            "table": {
                "columns": load_table(db).columns,
                "data": rows,
                "total": total,
                "query": query,
                # The search box asks this for the matching rows as you type.
                "searchUrl": reverse("spreadsheet_database_search", kwargs={"slug": db.slug}) + page.channel_query,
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


def spreadsheet_database_search_view(request, slug: str):
    """
    The rows of a database that match ?q=, best first, with the matches marked.
    Answers JSON: {"rows": [row, ...], "total": rows in the database}.
    """
    channel = get_request_channel_or_raise(request)
    db = get_database_in_channel_or_raise(slug, channel)
    _, rows, total = _search_rows(request, db)
    return JsonResponse({"rows": rows, "total": total})
