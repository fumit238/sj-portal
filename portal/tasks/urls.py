from django.urls import path

from . import views

app_name = "tasks"

urlpatterns = [
    path("", views.board, name="board"),
    path("new/", views.create, name="create"),
    path("workload/", views.workload, name="workload"),
    path("availability/", views.availability, name="availability"),
    path("<uuid:task_id>/", views.detail, name="detail"),
    path("<uuid:task_id>/edit/", views.edit, name="edit"),
]
