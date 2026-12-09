from django.urls import path

from . import views

app_name = "shifts"

urlpatterns = [
    path("", views.month_view, name="month"),
    path("mine/", views.my_preferences, name="mine"),
    path("export/", views.month_export, name="export"),
    path("periods/", views.period_times, name="periods"),
]
