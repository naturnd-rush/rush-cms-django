import csv
import io
import uuid

from django.db import models
from django.urls import reverse
from django.contrib.auth.models import User
from rush.models.validators import FiletypeValidator


class SpreadsheetDatabase(models.Model):
    """
    A model for storing uploaded spreadsheet-like files from the admin site.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, null=False)
    title = models.CharField(max_length=255)
    slug = models.CharField(max_length=255, unique=True)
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

    def read_rows(self) -> list[list]:
        """
        Read the spreadsheet into a list of rows (the first row is the header).
        """
        with self.file.open("rb") as f:
            raw = f.read()
        if self.file.name.lower().endswith(".xlsx"):
            from openpyxl import load_workbook

            sheet = load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active
            return [["" if v is None else v for v in row] for row in sheet.iter_rows(values_only=True)]
        text = raw.decode("utf-8-sig", errors="replace")
        return list(csv.reader(io.StringIO(text)))

    @staticmethod
    def infer_columns(rows: list[list]) -> list[str]:
        """
        Column names from the header row. Blank headers become "Column N".
        """
        header = rows[0] if rows else []
        return [str(title).strip() or f"Column {i + 1}" for i, title in enumerate(header)]

    def save(self, *args, **kwargs):
        new_file = not self.file._committed
        super().save(*args, **kwargs)
        # Read the header once the file is in storage. Only when a new file was
        # uploaded (or columns were never set), so plain edits don't re-read it.
        if new_file or not self.interpreted_columns:
            self.interpreted_columns = self.infer_columns(self.read_rows())
            SpreadsheetDatabase.objects.filter(pk=self.pk).update(interpreted_columns=self.interpreted_columns)

    def get_absolute_url(self):
        return reverse("spreadsheet_database", kwargs={"slug": self.slug})

    def __str__(self):
        return self.slug
