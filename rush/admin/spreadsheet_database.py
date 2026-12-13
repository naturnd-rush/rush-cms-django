from django.contrib import admin
from django.utils.html import format_html, format_html_join

from rush.models import SpreadsheetDatabase


@admin.register(SpreadsheetDatabase)
class SpreadsheetDatabaseAdmin(admin.ModelAdmin):
    list_display = ["title", "download_link", "last_updated_by", "last_updated_at", "created_at"]
    list_select_related = ["last_updated_by"]
    search_fields = ["file", "title", "slug"]
    ordering = ["-created_at"]
    readonly_fields = ["columns_display", "last_updated_by", "last_updated_at", "created_at"]
    prepopulated_fields = {"slug": ("title",)}
    fields = ["title", "slug", "file", "columns_display", "last_updated_by", "last_updated_at", "created_at"]

    @admin.display(description="File")
    def download_link(self, obj: SpreadsheetDatabase):
        if obj.file:
            return format_html('<a href="{}" download>Download</a>', obj.file.url)
        return "-"

    @admin.display(description="Interpreted columns")
    def columns_display(self, obj: SpreadsheetDatabase):
        if not obj.interpreted_columns:
            return "Columns are read from the file's first row when you save."
        return format_html(
            '<ol style="margin: 0; padding-left: 1.5em;">{}</ol>',
            format_html_join("", "<li>{}</li>", ((name,) for name in obj.interpreted_columns)),
        )

    def save_model(self, request, obj, form, change):
        obj.last_updated_by = request.user
        super().save_model(request, obj, form, change)
