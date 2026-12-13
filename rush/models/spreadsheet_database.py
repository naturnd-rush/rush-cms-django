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



    def get_absolute_url(self):
        return reverse("spreadsheet_database", kwargs={"slug": self.slug})

    def __str__(self):
        return self.slug
