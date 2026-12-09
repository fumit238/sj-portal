from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.report_list, name="list"),
    path("new/", views.report_create, name="create"),
    path("absence/", views.report_absence, name="absence"),
    path("export/", views.report_export, name="export"),
    path("<uuid:report_id>/", views.report_detail, name="detail"),
    path("<uuid:report_id>/history/", views.report_history, name="history"),
    path("<uuid:report_id>/thanks/", views.report_thank, name="thank"),
    path("<uuid:report_id>/correct/", views.report_correct, name="correct"),
]
