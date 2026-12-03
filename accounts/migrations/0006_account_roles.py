from django.db import migrations, models


def migrate_employees(apps, schema_editor):
    users = apps.get_model("accounts", "User").objects.using(schema_editor.connection.alias)
    users.filter(role="employee", is_superuser=True).update(role="admin")
    users.filter(role="employee").update(role="staff", is_staff=False)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_user_avatar_url")]
    operations = [
        migrations.AlterField(
            model_name="user", name="role",
            field=models.CharField(max_length=20, default="staff", choices=[
                ("admin", "Administrator"), ("staff", "Staff"), ("radiologist", "Radiologist"),
            ]),
        ),
        migrations.RunPython(migrate_employees),
    ]
