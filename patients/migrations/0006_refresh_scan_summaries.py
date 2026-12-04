from django.db import migrations
from django.db.models import OuterRef, Subquery, Value
from django.db.models.functions import Coalesce


def refresh_summaries(apps, schema_editor):
    patients = apps.get_model("patients", "Patient").objects.using(schema_editor.connection.alias)
    scans = apps.get_model("diagnostics", "Scan").objects.filter(
        patient_id=OuterRef("pk")
    ).order_by("-upload_timestamp", "-pk")
    definitive = scans.filter(diagnosis__detection_result__in=["Positive", "Negative"])
    patients.update(
        last_scan_date=Subquery(scans.values("upload_timestamp")[:1]),
        status=Coalesce(Subquery(definitive.values("diagnosis__detection_result")[:1]), Value("Pending")),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("patients", "0005_patient_allergies_patient_chief_complaint_and_more"),
        ("diagnostics", "0002_alter_diagnosis_detection_result"),
    ]
    operations = [migrations.RunPython(refresh_summaries, migrations.RunPython.noop)]
