import uuid

from django.db import models
from django.contrib.auth.models import User
from rush.models.utils import databases_subdomain_url, infer_spreadsheet_columns, read_spreadsheet_rows
from rush.models.validators import FiletypeValidator


class SpreadsheetDatabase(models.Model):
    """
    A model for storing uploaded spreadsheet-like files from the admin site.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, null=False)
    title = models.CharField(max_length=255)
    slug = models.CharField(max_length=255, unique=True)
    description = models.TextField(blank=True, help_text="Shown beneath the title on the database page.")
    file = models.FileField(
        upload_to="spreadsheet_database_files/",
        null=False,
        blank=False,
        validators=[FiletypeValidator(valid_names=["CSV", "XLSX"])],
        help_text="The spreadsheet file containing the database rows. Accepts CSV and XLSX files.",
    )
    interpreted_columns = models.JSONField(
        default=list,
        blank=True,
        editable=False,
        help_text="What the RUSH admin site sees as the column names you uploaded. These are updated automatically when the file changes.",
    )
    primary_columns = models.JSONField(
        default=list,
        blank=True,
        editable=True,
        help_text="Which columns to display in the database table. All columns not selected here shall only be visible when a database row is clicked.",
    )
    channels = models.ManyToManyField(
        to="Channel",
        related_name="spreadsheet_databases",
        blank=True,
        help_text=(
            "WARNING: Tagging this database onto the 'published' channel will make it available to the live website "
            "immediately. Leave this empty and the database will be tagged onto the default channel on save."
        ),
    )
    last_updated_by = models.ForeignKey(
        to=User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    last_updated_at = models.DateField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        new_file = not self.file._committed
        super().save(*args, **kwargs)
        # Read the header once the file is in storage. Only when a new file was
        # uploaded (or columns were never set), so plain edits don't re-read it.
        if new_file or not self.interpreted_columns:
            first_upload = not self.interpreted_columns
            self.interpreted_columns = infer_spreadsheet_columns(read_spreadsheet_rows(self.file))
            if first_upload:
                # Default to showing the first 5 columns in the table.
                self.primary_columns = self.interpreted_columns[:5]
            else:
                # Drop primary columns that no longer exist in the new file.
                self.primary_columns = [c for c in self.primary_columns if c in self.interpreted_columns]
            SpreadsheetDatabase.objects.filter(pk=self.pk).update(
                interpreted_columns=self.interpreted_columns,
                primary_columns=self.primary_columns,
            )

    def get_absolute_url(self, channel: str | None = None):
        """
        The database's public page on the databases subdomain. Pass a channel name to
        link to that channel (published, the default, needs no ?channel=).
        """
        return databases_subdomain_url("spreadsheet_database", kwargs={"slug": self.slug}, channel=channel)

    def __str__(self):
        return self.slug
