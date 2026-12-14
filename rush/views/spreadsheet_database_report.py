"""
The "Something looks wrong?" form on a spreadsheet database page: saves a report from
a member of the public about one row (rush.models.SpreadsheetDatabaseProblemReport).
"""

import os

from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django_ratelimit.core import is_ratelimited

from rush.models import SpreadsheetDatabaseProblemReport
from rush.models.utils import infer_spreadsheet_columns, read_spreadsheet_rows
from rush.utils import get_client_ip
from rush.views.channels import get_database_in_channel_or_raise, get_request_channel_or_raise

# Reports are public, so they are rate limited per IP address.
RATE = "5/h"


@require_POST
def spreadsheet_database_report_view(request, slug: str):
    """
    Save a "Something looks wrong?" report about one row. Form fields: row_index
    (counting from 1 for the first row under the header), description, and the
    optional contact, page_url and website (a hidden field only bots fill in).
    Answers JSON: {"ok": bool, "errors": [str]}.
    """
    Report = SpreadsheetDatabaseProblemReport
    channel = get_request_channel_or_raise(request)
    db = get_database_in_channel_or_raise(slug, channel)

    # Bots fill in the hidden field: pretend it worked, but keep nothing.
    if request.POST.get("website"):
        return JsonResponse({"ok": True, "errors": []})
    if is_ratelimited(request, group="spreadsheet-problem-report", key=get_client_ip, rate=RATE, increment=True):
        return JsonResponse(
            {"ok": False, "errors": ["Too many reports from your connection. Please try again later."]}, status=429
        )

    description = request.POST.get("description", "").strip()
    contact = request.POST.get("contact", "").strip()
    errors = []
    if not description:
        errors.append("Please describe what looks wrong.")
    elif len(description) > Report.DESCRIPTION_MAX_LENGTH:
        errors.append(f"Please keep the description under {Report.DESCRIPTION_MAX_LENGTH} characters.")
    if len(contact) > Report.CONTACT_MAX_LENGTH:
        errors.append(f"Please keep the contact details under {Report.CONTACT_MAX_LENGTH} characters.")

    # Copy the row from the file on the server, so the snapshot can't be faked.
    rows = read_spreadsheet_rows(db.file)
    body = rows[1:]
    try:
        row_index = int(request.POST.get("row_index", ""))
    except ValueError:
        row_index = 0
    if not 1 <= row_index <= len(body):
        errors.append("That row doesn't exist. The database may have changed: reload the page.")
    if errors:
        return JsonResponse({"ok": False, "errors": errors}, status=400)

    page_url = request.POST.get("page_url", "")
    Report.objects.create(
        database=db,
        row_index=row_index,
        # [column, value] pairs: a JSON object would lose the column order in the database.
        row_snapshot=[[title, str(value)] for title, value in zip(infer_spreadsheet_columns(rows), body[row_index - 1])],
        file_name=os.path.basename(db.file.name or ""),
        description=description,
        contact=contact,
        consent_text=Report.CONSENT_TEXT if contact else "",
        page_url=page_url[:2000] if page_url.startswith(("http://", "https://")) else "",
    )
    return JsonResponse({"ok": True, "errors": []})
