from django.urls import path

from . import views

app_name = "work_requests"

urlpatterns = [
    path("", views.index, name="index"),
    path("new/", views.create, name="create"),
    path("<uuid:request_id>/", views.detail, name="detail"),
    path("<uuid:request_id>/edit/", views.edit, name="edit"),
    path("<uuid:request_id>/act/", views.act, name="act"),
]
