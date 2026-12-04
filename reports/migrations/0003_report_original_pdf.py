from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('reports', '0002_report_date_range_end_report_date_range_start_and_more')]
    operations = [
        migrations.AddField(model_name='report', name='original_pdf',
                            field=models.BinaryField(editable=False, null=True)),
    ]
