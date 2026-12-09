from django.urls import path

from . import views

app_name = "planning"

urlpatterns = [
    path("", views.index, name="index"),
    path("new/", views.create, name="create"),
    path("<uuid:project_id>/", views.detail, name="detail"),
    path("<uuid:project_id>/edit/", views.edit, name="edit"),
]
