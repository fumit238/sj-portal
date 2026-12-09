from django.db import migrations


def remove_legacy_grants(apps, schema_editor):
    role_grant = apps.get_model("accounts", "RoleGrant")
    role_grant.objects.using(schema_editor.connection.alias).filter(role="account_admin").delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_rolegrant")]
    operations = [migrations.RunPython(remove_legacy_grants)]
