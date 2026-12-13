from typing import TYPE_CHECKING

from django.db import migrations

if TYPE_CHECKING:
    from rush.models import MimeType

CSV = dict(human_name="CSV", _values="text/csv")
XLSX = dict(human_name="XLSX", _values="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def populate_csv_xlsx(apps, schema_editor):
    MimeTypeModel: MimeType = apps.get_model("rush", "MimeType")
    MimeTypeModel.objects.create(**CSV)
    MimeTypeModel.objects.create(**XLSX)


def depopulate_csv_xlsx(apps, schema_editor):
    MimeTypeModel: MimeType = apps.get_model("rush", "MimeType")
    MimeTypeModel.objects.filter(**CSV).delete()
    MimeTypeModel.objects.filter(**XLSX).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("rush", "0131_stylesonlayer_min_max_zoom"),
    ]

    operations = [
        migrations.RunPython(code=populate_csv_xlsx, reverse_code=depopulate_csv_xlsx),
    ]
