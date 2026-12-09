from django.conf import settings
from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path
from django.views.decorators.http import require_safe

from portal.accounts.address import portal_address
from portal.accounts.help import help_page
from portal.accounts.pwa import manifest, service_worker
from portal.accounts.views import home


@require_safe
def robots_txt(request):
    # 学内専用のため、検索エンジンには一切載せない
    return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain; charset=utf-8")


urlpatterns = [
    path("", home, name="home"),
    path("robots.txt", robots_txt, name="robots_txt"),
    path("portal-address/", portal_address, name="portal_address"),
    path("help/", help_page, name="help"),
    path("manifest.webmanifest", manifest, name="pwa_manifest"),
    path("service-worker.js", service_worker, name="pwa_worker"),
    path("accounts/", include("portal.accounts.urls")),
    path("shifts/", include("portal.shifts.urls")),
    path("tasks/", include("portal.tasks.urls")),
    path("projects/", include("portal.planning.urls")),
    path("announcements/", include("portal.announcements.urls")),
    path("work-requests/", include("portal.work_requests.urls")),
    path("messages/", include("portal.messaging.urls")),
    path("calendar/", include("portal.planning.calendar_urls")),
    path("reports/", include("portal.reports.urls")),
]

if settings.PORTAL_ADMIN_ENABLED:
    urlpatterns.append(path("admin/", admin.site.urls))
