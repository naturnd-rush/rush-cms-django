from django import forms
from django.contrib import admin
from django.utils.html import format_html

from rush.admin.filters import ChannelFilter
from rush.admin.utils import DefaultChannelMixin, channel_links_html
from rush.models import SpreadsheetDatabase


class SpreadsheetDatabaseForm(forms.ModelForm):
    primary_columns = forms.MultipleChoiceField(
        label="Primary columns",
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=(
            "Columns that are selected here will be visible in the database table view. The non-selected columns will be visible as expanded data when a database row is clicked."
        ),
    )

    class Meta:
        model = SpreadsheetDatabase
        fields = ["title", "slug", "description", "file", "primary_columns", "channels"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        columns = self.instance.interpreted_columns if self.instance else []
        field = self.fields["primary_columns"]
        field.choices = [(name, name) for name in columns]
        if not columns:
            field.help_text = "Columns are read from the file's first row when you save. Save, then pick them here."


@admin.register(SpreadsheetDatabase)
class SpreadsheetDatabaseAdmin(DefaultChannelMixin, admin.ModelAdmin):
    form = SpreadsheetDatabaseForm
    list_display = ["title", "page_link", "download_link", "channels_preview", "last_updated_by", "last_updated_at", "created_at"]
    list_filter = [ChannelFilter]
    autocomplete_fields = ["channels"]
    list_select_related = ["last_updated_by"]
    search_fields = ["file", "title", "slug", "description"]
    ordering = ["-created_at"]
    readonly_fields = ["last_updated_by", "last_updated_at", "created_at"]
    prepopulated_fields = {"slug": ("title",)}
    fields = ["title", "slug", "description", "file", "primary_columns", "channels", "last_updated_by", "last_updated_at", "created_at"]

    @admin.display(description="Channels")
    def channels_preview(self, obj: SpreadsheetDatabase):
        return channel_links_html(obj.channels.all())

    def get_queryset(self, request):
        # Prefetch channels to avoid N+1 queries in channels_preview.
        return super().get_queryset(request).prefetch_related("channels")

    @admin.display(description="Page")
    def page_link(self, obj: SpreadsheetDatabase):
        return format_html('<a href="{}" target="_blank" rel="noopener">View page</a>', obj.get_absolute_url())

    @admin.display(description="File")
    def download_link(self, obj: SpreadsheetDatabase):
        if obj.file:
            return format_html('<a href="{}" download>Download</a>', obj.file.url)
        return "-"

    def save_model(self, request, obj, form, change):
        obj.last_updated_by = request.user
        super().save_model(request, obj, form, change)
