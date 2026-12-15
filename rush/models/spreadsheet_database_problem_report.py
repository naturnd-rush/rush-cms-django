import uuid

from django.contrib.auth.models import User
from django.db import models


class SpreadsheetDatabaseProblemReport(models.Model):
    """
    A report from a member of the public that something in one row of a
    spreadsheet database looks wrong. Sent from the "Something looks wrong?"
    form on the public database page, through GraphQL.
    """

    class Status(models.TextChoices):
        NEW = "new", "New"
        REVIEWING = "reviewing", "Reviewing"
        FIXED = "fixed", "Fixed"
        DISMISSED = "dismissed", "Dismissed"

    DESCRIPTION_MAX_LENGTH = 2000
    CONTACT_MAX_LENGTH = 255
    # Shown under the optional contact field of the "Something looks wrong?" form, and
    # saved with each report that includes contact details.
    CONSENT_TEXT = (
        "By entering in your email or phone number, you give consent to the RUSH Initiative "
        "to store your contact information and use it for the sole purpose of contacting you to discuss "
        "the quality or accuracy of information presented on this website."
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, null=False)
    database = models.ForeignKey(
        "SpreadsheetDatabase",
        on_delete=models.CASCADE,
        related_name="problem_reports",
    )
    row_index = models.PositiveIntegerField(
        help_text="Position of the reported row in the file, counting from 1 for the first row under the header.",
    )
    row_snapshot = models.JSONField(
        default=list,
        help_text=(
            "The row as it was when reported, as [column name, value] pairs in column order. "
            "Kept because a new upload can change or move rows."
        ),
    )
    file_name = models.CharField(max_length=255, blank=True, help_text="The file the row was read from.")
    description = models.TextField(max_length=DESCRIPTION_MAX_LENGTH, help_text="What the person said looks wrong.")
    contact = models.CharField(
        max_length=CONTACT_MAX_LENGTH,
        blank=True,
        help_text="Optional email or other contact details, given with the consent text below.",
    )
    consent_text = models.TextField(blank=True, help_text="The consent wording shown when the contact details were given.")
    page_url = models.URLField(max_length=2000, blank=True, help_text="The page the report was sent from.")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    staff_notes = models.TextField(blank=True, help_text="Private notes for staff. Never shown publicly.")
    resolved_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, editable=False, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "spreadsheet database problem report"
        verbose_name_plural = "spreadsheet database problem reports"
        ordering = ["-created_at"]

    @property
    def row_title(self) -> str:
        """The first value in the reported row, to recognise it by."""
        return self.row_snapshot[0][1] if self.row_snapshot else ""

    def __str__(self):
        return f"{self.database} row {self.row_index}: {self.description[:60]}"
