from django.contrib import admin
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.text import Truncator

from rush.models import SpreadsheetDatabaseProblemReport
from rush.models.utils import infer_spreadsheet_columns, read_spreadsheet_rows


def _is_staff(request) -> bool:
    return request.user.is_active and request.user.is_staff


@admin.register(SpreadsheetDatabaseProblemReport)
class SpreadsheetDatabaseProblemReportAdmin(admin.ModelAdmin):
    list_display = ["short_description", "database", "reported_row", "status", "has_contact", "created_at"]
    list_filter = ["status", "database"]
    list_select_related = ["database"]
    search_fields = ["description", "contact", "staff_notes", "database__title"]
    date_hierarchy = "created_at"
    readonly_fields = [
        "database",
        "reported_row",
        "row_comparison",
        "file_name",
        "description",
        "contact",
        "consent_text",
        "page_url",
        "resolved_by",
        "resolved_at",
        "created_at",
    ]
    fieldsets = [
        (None, {"fields": ["database", "reported_row", "description", "status", "staff_notes"]}),
        ("Row", {"fields": ["row_comparison", "file_name"]}),
        ("Reporter", {"fields": ["contact", "consent_text", "page_url", "created_at"]}),
        ("Resolution", {"fields": ["resolved_by", "resolved_at"]}),
    ]

    # Every staff member can see and work on reports. Reports only come from
    # the public page, so nobody adds them here.
    def has_module_permission(self, request):
        return _is_staff(request)

    def has_view_permission(self, request, obj=None):
        return _is_staff(request)

    def has_change_permission(self, request, obj=None):
        return _is_staff(request)

    def has_delete_permission(self, request, obj=None):
        return _is_staff(request)

    def has_add_permission(self, request):
        return False

    @admin.display(description="Report", ordering="description")
    def short_description(self, obj: SpreadsheetDatabaseProblemReport):
        return Truncator(obj.description).chars(80)

    @admin.display(description="Row", ordering="row_index")
    def reported_row(self, obj: SpreadsheetDatabaseProblemReport):
        title = Truncator(obj.row_title).chars(60)
        return f"#{obj.row_index}: {title}" if title else f"#{obj.row_index}"

    @admin.display(description="Contact given", boolean=True)
    def has_contact(self, obj: SpreadsheetDatabaseProblemReport):
        return bool(obj.contact)

    @admin.display(description="Reported row vs. current file")
    def row_comparison(self, obj: SpreadsheetDatabaseProblemReport):
        """The row as reported next to the same row in the current file, with changes marked."""
        current = {}
        try:
            rows = read_spreadsheet_rows(obj.database.file)
            body = rows[1:]
            if 1 <= obj.row_index <= len(body):
                current = dict(zip(infer_spreadsheet_columns(rows), body[obj.row_index - 1]))
        except Exception:  # A missing or unreadable file shouldn't break the page.
            pass
        reported = dict(obj.row_snapshot)
        columns = list(reported) + [c for c in current if c not in reported]
        rows_html = format_html_join(
            "",
            '<tr{}><th style="text-align:left">{}</th><td>{}</td><td>{}</td></tr>',
            (
                (
                    format_html(' style="background:#fef9c3"')
                    if str(reported.get(c, "")) != str(current.get(c, ""))
                    else "",
                    c,
                    reported.get(c, ""),
                    current.get(c, "—"),
                )
                for c in columns
            ),
        )
        return format_html(
            "<table><thead><tr><th>Column</th><th>When reported</th><th>Current file</th></tr></thead>"
            "<tbody>{}</tbody></table><p class=\"help\">Highlighted rows have changed since the report.</p>",
            rows_html,
        )

    def save_model(self, request, obj, form, change):
        # Record who closed the report, and clear it again if it's reopened.
        closed = obj.status in (obj.Status.FIXED, obj.Status.DISMISSED)
        if closed and not obj.resolved_at:
            obj.resolved_by, obj.resolved_at = request.user, timezone.now()
        elif not closed:
            obj.resolved_by, obj.resolved_at = None, None
        super().save_model(request, obj, form, change)
