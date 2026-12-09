from uuid import uuid4

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, F
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent
from portal.tasks.access import board_member_required, board_roles, can_read_board

from .forms import ProjectForm
from .models import Project


@board_member_required
@require_GET
def index(request):
    projects = Project.objects.select_related("owner").annotate(task_count=Count("tasks"))
    return render(request, "planning/index.html", {"projects": projects})


@board_member_required
@require_GET
def detail(request, project_id):
    project = get_object_or_404(Project.objects.select_related("owner"), pk=project_id)
    tasks = project.tasks.order_by(F("due_date").asc(nulls_last=True), "-updated_at", "-id")
    return render(request, "planning/detail.html", {
        "project": project,
        "tasks": tasks,
        "can_edit": project.owner_id == request.user.pk,
        "can_create_task": RoleGrant.Role.SJ in board_roles(request.user),
    })


def _lock_editor(user):
    actor = get_user_model().objects.select_for_update().get(pk=user.pk)
    if actor.must_change_password or not can_read_board(actor):
        raise PermissionDenied
    return actor


@board_member_required
@require_http_methods(["GET", "POST"])
def create(request):
    form = ProjectForm(
        request.POST if request.method == "POST" else None, initial={"submission_key": uuid4()},
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            actor = _lock_editor(request.user)
            project, created = Project.objects.get_or_create(
                pk=form.cleaned_data["submission_key"],
                defaults={"owner": actor, **{field: form.cleaned_data[field] for field in form.Meta.fields}},
            )
            if project.owner_id != actor.pk:
                raise PermissionDenied
            if created:
                AuditEvent.objects.create(
                    actor=actor, subject_user=actor, action="project.created",
                    metadata={"project_id": str(project.pk), "stage": project.stage},
                )
        messages.success(request, "企画を登録しました。")
        return redirect("planning:detail", project_id=project.pk)
    return render(request, "planning/form.html", {"form": form, "heading": "企画を登録"})


@board_member_required
@require_http_methods(["GET", "POST"])
def edit(request, project_id):
    if request.method == "GET":
        project = get_object_or_404(Project, pk=project_id)
        if project.owner_id != request.user.pk:
            raise PermissionDenied
        return render(request, "planning/form.html", {
            "form": ProjectForm(instance=project), "project": project, "heading": "企画を更新",
        })

    status = 200
    with transaction.atomic():
        actor = _lock_editor(request.user)
        project = get_object_or_404(Project.objects.select_for_update(), pk=project_id)
        if project.owner_id != actor.pk:
            raise PermissionDenied
        previous_stage = project.stage
        form = ProjectForm(request.POST, instance=project)
        if form.is_valid():
            if form.cleaned_data["version"] == project.version:
                changed = [field for field in form.Meta.fields if field in form.changed_data]
                if changed:
                    project.version += 1
                    project.save(update_fields=[*changed, "version", "updated_at"])
                    AuditEvent.objects.create(
                        actor=actor, subject_user=actor, action="project.updated",
                        metadata={
                            "project_id": str(project.pk), "fields": changed,
                            "previous_stage": previous_stage, "stage": project.stage,
                        },
                    )
                messages.success(request, "企画を保存しました。")
                return redirect("planning:detail", project_id=project.pk)
            form.add_error(None, "別の画面で更新されました。最新版を開いて内容を確認してください。")
            status = 409
    return render(request, "planning/form.html", {
        "form": form, "project": project, "heading": "企画を更新",
    }, status=status)
