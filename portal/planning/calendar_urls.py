from django.urls import path

from . import calendar_views

app_name = "schedule"

urlpatterns = [
    path("", calendar_views.index, name="index"),
    path("events/new/", calendar_views.create, name="create"),
    path("events/<uuid:event_id>/", calendar_views.detail, name="detail"),
    path("events/<uuid:event_id>/edit/", calendar_views.edit, name="edit"),
    path("events/<uuid:event_id>/cancel/", calendar_views.cancel, name="cancel"),
]
