from django.urls import path

from . import views

app_name = "announcements"

urlpatterns = [
    path("", views.index, name="index"),
    path("new/", views.create, name="create"),
    path("individual/new/", views.create, {"individual": True}, name="create_individual"),
    path("notifications/", views.notifications, name="notifications"),
    path("notifications/count/", views.notification_count, name="notification_count"),
    path("keep-alive/", views.keep_alive, name="keep_alive"),
    path("<uuid:announcement_id>/remind/", views.remind_unread, name="remind"),
    path("notifications/read-all/", views.mark_all_notifications_read, name="mark_all_notifications_read"),
    path("notifications/<uuid:notification_id>/read/", views.mark_notification_read, name="mark_notification_read"),
    path("<uuid:announcement_id>/", views.detail, name="detail"),
    path("<uuid:announcement_id>/edit/", views.edit, name="edit"),
    path("<uuid:announcement_id>/publish/", views.publish, name="publish"),
    path("<uuid:announcement_id>/withdraw/", views.withdraw, name="withdraw"),
]
