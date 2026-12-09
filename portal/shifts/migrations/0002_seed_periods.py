from django.db import migrations


def seed_periods(apps, schema_editor):
    period_model = apps.get_model("shifts", "ShiftPeriod")
    period_model.objects.using(schema_editor.connection.alias).bulk_create(
        [
            period_model(code=number, label=f"{number}限", sort_order=number)
            for number in range(1, 5)
        ]
    )


class Migration(migrations.Migration):
    dependencies = [("shifts", "0001_initial")]
    operations = [migrations.RunPython(seed_periods, migrations.RunPython.noop)]
