from django.contrib import admin
from django.utils.html import format_html

from rush.models import SpreadsheetDatabase


@admin.register(SpreadsheetDatabase)
class SpreadsheetDatabaseAdmin(admin.ModelAdmin):
    list_display = ["title", "download_link", "last_updated_by", "last_updated_at", "created_at"]
    list_select_related = ["last_updated_by"]
    search_fields = ["file", "title", "slug"]
    ordering = ["-created_at"]
    readonly_fields = ["last_updated_by", "last_updated_at", "created_at"]
    prepopulated_fields = {"slug": ("title",)}
    fields = ["title", "slug", "file", "last_updated_by", "last_updated_at", "created_at"]

    @admin.display(description="File")
    def download_link(self, obj: SpreadsheetDatabase):
        if obj.file:
            return format_html('<a href="{}" download>Download</a>', obj.file.url)
        return "-"

    def save_model(self, request, obj, form, change):
        obj.last_updated_by = request.user
        super().save_model(request, obj, form, change)
