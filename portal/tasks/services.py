from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent

from .access import CLOSED_STATUSES, board_roles
from .models import Task, TaskAssignment, TaskUpdate


def lock_member(actor):
    current = get_user_model().objects.select_for_update().get(pk=actor.pk)
    if RoleGrant.Role.SJ not in board_roles(current):
        raise PermissionDenied
    return current


def assignments_for(task):
    return dict(task.assignments.values_list("user_id", "role"))


def set_assignments(task, current, desired):
    changed = {key for key in current.keys() | desired.keys() if current.get(key) != desired.get(key)}
    if changed:
        task.assignments.filter(user_id__in=changed).delete()
        TaskAssignment.objects.bulk_create([
            TaskAssignment(task=task, user_id=key, role=desired[key])
            for key in changed if key in desired
        ])
    return bool(changed)


def record_update(task, actor, previous_status, changed_fields, *, report=None):
    TaskUpdate.objects.create(
        task=task, actor=actor, previous_status=previous_status, new_status=task.status,
        next_action=task.next_action, changed_fields=changed_fields, report=report,
    )
    metadata = {"task_id": str(task.pk), "version": task.version, "fields": changed_fields}
    action = "task.updated" if previous_status else "task.created"
    if report is not None:
        metadata["report_id"] = str(report.pk)
        action = "task.report_updated" if changed_fields else "task.report_linked"
    AuditEvent.objects.create(actor=actor, subject_user=actor, action=action, metadata=metadata)


class TaskProgressConflict(Exception):
    pass


def lock_report_updates(actor, selections):
    if not selections:
        return []

    tasks = list(Task.objects.select_for_update().filter(pk__in=selections).order_by("pk"))
    assigned_ids = set(TaskAssignment.objects.filter(
        user=actor, task_id__in=selections,
    ).values_list("task_id", flat=True))
    if len(tasks) != len(selections) or assigned_ids != selections.keys():
        raise TaskProgressConflict
    for task in tasks:
        if task.version != selections[task.pk]["version"] or task.status in CLOSED_STATUSES:
            raise TaskProgressConflict
    return [(task, selections[task.pk]) for task in tasks]


def apply_report_updates(actor, report, locked_updates):
    for task, update in locked_updates:
        previous_status = task.status
        changed_fields = []
        for field in ("status", "next_action"):
            if getattr(task, field) != update[field]:
                setattr(task, field, update[field])
                changed_fields.append(field)
        if changed_fields:
            task.version += 1
            task.save(update_fields=[*changed_fields, "version", "updated_at"])
        record_update(task, actor, previous_status, changed_fields, report=report)
