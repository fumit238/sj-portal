from django.apps import AppConfig
from django.contrib.auth.signals import user_logged_in


class AccountsConfig(AppConfig):
    name = "portal.accounts"

    def ready(self):
        from .sessions import remember_session_version

        user_logged_in.connect(
            remember_session_version, dispatch_uid="sj_accounts_remember_session_version"
        )
