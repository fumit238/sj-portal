import re

from django.db import migrations


def assign_member_ids(apps, schema_editor):
    user_model = apps.get_model("accounts", "User")
    alias = schema_editor.connection.alias
    users = user_model.objects.using(alias)
    assigned = set(users.exclude(login_id__isnull=True).values_list("login_id", flat=True))
    members = (
        users.filter(role_grants__role="sj", login_id__isnull=True)
        .exclude(role_grants__role="staff")
        .order_by("created_at", "pk")
    )
    for member in members.iterator():
        local_part = (member.email or "").partition("@")[0].lower()
        stem = re.sub(r"[^a-z0-9._-]+", "-", local_part).lstrip("._-") or "sj"
        candidate = stem[:50]
        number = 2
        while candidate in assigned:
            suffix = f"-{number}"
            candidate = stem[:50 - len(suffix)] + suffix
            number += 1
        users.filter(pk=member.pk).update(login_id=candidate)
        assigned.add(candidate)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_add_member_login_id")]
    operations = [migrations.RunPython(assign_member_ids)]
