from django import forms
from django.contrib import admin
from django.utils.html import format_html

from rush.models import SpreadsheetDatabase


class SpreadsheetDatabaseForm(forms.ModelForm):
    primary_columns = forms.MultipleChoiceField(
        label="Columns",
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=(
            "Tick the columns to show in the database table. Unticked columns are only shown when a row is "
            "clicked. The first 5 columns are ticked when a file is first uploaded."
        ),
    )

    class Meta:
        model = SpreadsheetDatabase
        fields = ["title", "slug", "file", "primary_columns"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        columns = self.instance.interpreted_columns if self.instance else []
        field = self.fields["primary_columns"]
        field.choices = [(name, name) for name in columns]
        if not columns:
            field.help_text = "Columns are read from the file's first row when you save. Save, then pick them here."


@admin.register(SpreadsheetDatabase)
class SpreadsheetDatabaseAdmin(admin.ModelAdmin):
    form = SpreadsheetDatabaseForm
    list_display = ["title", "download_link", "last_updated_by", "last_updated_at", "created_at"]
    list_select_related = ["last_updated_by"]
    search_fields = ["file", "title", "slug"]
    ordering = ["-created_at"]
    readonly_fields = ["last_updated_by", "last_updated_at", "created_at"]
    prepopulated_fields = {"slug": ("title",)}
    fields = ["title", "slug", "file", "primary_columns", "last_updated_by", "last_updated_at", "created_at"]

    @admin.display(description="File")
    def download_link(self, obj: SpreadsheetDatabase):
        if obj.file:
            return format_html('<a href="{}" download>Download</a>', obj.file.url)
        return "-"

    def save_model(self, request, obj, form, change):
        obj.last_updated_by = request.user
        super().save_model(request, obj, form, change)
