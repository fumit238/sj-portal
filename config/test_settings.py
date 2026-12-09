from .settings import *

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}

# テストでは collectstatic をしないので、版番号付きの配信を使わない
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# テストクライアントは HTTP で接続するため、HTTPS 関連は無効にする
USE_HTTPS = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0

# 既存テストが管理サイトの URL を使うため有効にする
PORTAL_ADMIN_ENABLED = True

# 試行回数制限は専用テスト（override_settings）でだけ確かめる
PORTAL_LOGIN_MAX_FAILURES = 1000
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "sj-portal-tests"}}
