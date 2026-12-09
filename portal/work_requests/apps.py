from django.apps import AppConfig


class WorkRequestsConfig(AppConfig):
    name = "portal.work_requests"
    verbose_name = "業務依頼"

    def ready(self):
        from . import signals  # noqa: F401
