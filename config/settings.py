"""
SJ業務ポータルの設定。

値は .env（または環境変数）から読みます。
- 就職課のパソコン1台で動かす標準構成では、データ（データベース・.env・バックアップ）を
  プログラムとは別のフォルダ（PORTAL_DATA_DIR、例：C:\\SJPortal\\data）に置きます。
  プログラムを新しい版に入れ替えても、データはそのまま残ります。
- 開発用PCでは、プログラムのフォルダの .env を使い、DJANGO_DEBUG=1 にします。
"""

import os
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PORTAL_DATA_DIR") or BASE_DIR)
# 先に読んだ値が優先される（環境変数 > データフォルダの .env > プログラムのフォルダの .env）
load_dotenv(DATA_DIR / ".env", interpolate=False)
load_dotenv(BASE_DIR / ".env", interpolate=False)


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# Application definition

INSTALLED_APPS = [
    "portal.accounts.apps.AccountsConfig",
    "portal.collaboration.apps.CollaborationConfig",
    "portal.shifts.apps.ShiftsConfig",
    "portal.tasks.apps.TasksConfig",
    "portal.planning.apps.PlanningConfig",
    "portal.announcements.apps.AnnouncementsConfig",
    "portal.work_requests.apps.WorkRequestsConfig",
    "portal.messaging.apps.MessagingConfig",
    "portal.reports.apps.ReportsConfig",
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # フォームの部品テンプレートをアプリ側で上書きするため（portal/accounts/templates/django/forms/）
    'django.forms',
]

# フォームの描画にプロジェクトのテンプレート設定を使う（上書きした field.html を有効にする）
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # 画面の見た目のファイル（CSS など）を Django から直接配信する（Webサーバーを別に用意しなくてよい）
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # 画面が自動で行う確認では、ログインの期限を延ばさない（portal/accounts/middleware.py）
    "portal.accounts.middleware.PortalSessionMiddleware",
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    "portal.accounts.middleware.RequirePasswordChangeMiddleware",
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    "portal.accounts.middleware.NoIndexMiddleware",
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Database

# 標準は SQLite（データベースがファイル1つ。インストール不要で、バックアップはファイルのコピー）。
# 利用者が数十人程度なら十分な性能。大規模に運用する場合だけ DB_ENGINE=postgresql にする。
DB_ENGINE = os.environ.get("DB_ENGINE", "sqlite").strip().lower()
if DB_ENGINE == "postgresql":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["DB_NAME"],
            "USER": os.environ["DB_USER"],
            "PASSWORD": os.environ["DB_PASSWORD"],
            "HOST": os.environ["DB_HOST"],
            "PORT": os.environ["DB_PORT"],
            "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "60")),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": DATA_DIR / os.environ.get("DB_FILE", "portal.sqlite3"),
            "OPTIONS": {
                # 同時に使われても待ち合わせて順番に書き込む（「database is locked」を防ぐ）
                "transaction_mode": "IMMEDIATE",
                "timeout": 20,
                "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
            },
        }
    }

# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'portal.accounts.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'portal.accounts.password_validation.MinimumLengthValidator'},
    {'NAME': 'portal.accounts.password_validation.CommonPasswordValidator'},
    {'NAME': 'portal.accounts.password_validation.NumericPasswordValidator'},
]


# Internationalization

LANGUAGE_CODE = 'ja'
TIME_ZONE = "Asia/Tokyo"
USE_I18N = True
USE_TZ = True


# Static files

STATIC_URL = 'static/'
STATIC_ROOT = Path(os.environ.get("DJANGO_STATIC_ROOT", BASE_DIR / "staticfiles"))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # ファイル名に版番号を付けて配信する（更新したデザインが古いまま表示されるのを防ぐ）
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# 画面に表示する「このポータルのアドレス」で使う入口の番号
PORTAL_PORT = int(os.environ.get("PORTAL_PORT", "8000"))

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["portal.accounts.backends.PortalAuthenticationBackend"]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "accounts:login"


# ---- セッション（就職課の共有PCを前提にする） ----
# ブラウザーを閉じたらログアウト。開いたままでも、操作がなければ一定時間で切れる。
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_AGE = int(os.environ.get("DJANGO_SESSION_SECONDS", str(4 * 60 * 60)))
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"


# ---- HTTPS（学内運用では DJANGO_HTTPS=1。開発用の runserver では 0） ----
USE_HTTPS = env_bool("DJANGO_HTTPS", not DEBUG)
SESSION_COOKIE_SECURE = USE_HTTPS
CSRF_COOKIE_SECURE = USE_HTTPS
SECURE_SSL_REDIRECT = USE_HTTPS and env_bool("DJANGO_SSL_REDIRECT", True)
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "31536000" if USE_HTTPS else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = False  # 大学ドメイン全体には影響させない
# 上の理由で、サブドメインと preload の HSTS は意図して無効にしている
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
# Cross-Origin-Opener-Policy は https でしか効かない。学内で http のまま（アドレスの番号で）開くと、
# ブラウザーが「無視した」という警告を毎回出すだけなので、http のときは送らない
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin" if USE_HTTPS else None
X_FRAME_OPTIONS = "DENY"
if env_bool("DJANGO_BEHIND_PROXY", False):
    # TLS をリバースプロキシで終端する構成のとき
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")


# ---- ログインの試行回数制限 ----
PORTAL_LOGIN_MAX_FAILURES = int(os.environ.get("PORTAL_LOGIN_MAX_FAILURES", "5"))
PORTAL_LOGIN_LOCK_SECONDS = int(os.environ.get("PORTAL_LOGIN_LOCK_SECONDS", str(15 * 60)))
# 複数プロセスで動かす場合は、プロセス間で共有されるキャッシュ（DB キャッシュなど）にする
CACHES = {
    "default": {
        "BACKEND": os.environ.get("DJANGO_CACHE_BACKEND", "django.core.cache.backends.locmem.LocMemCache"),
        "LOCATION": os.environ.get("DJANGO_CACHE_LOCATION", "sj-portal"),
    }
}


# ---- Django 管理サイト（通常は使わない） ----
PORTAL_ADMIN_ENABLED = env_bool("DJANGO_ADMIN_ENABLED", DEBUG)


# ---- 画面に出す運用情報 ----
PORTAL_ORGANIZATION = os.environ.get("PORTAL_ORGANIZATION", "札幌大学 就職課")
PORTAL_CONTACT = os.environ.get("PORTAL_CONTACT", "")
# プログラムの版。画面の下に表示し、更新できたかの確認に使う（CHANGELOG.md と合わせる）
APP_VERSION = "2.3.1"
PORTAL_VERSION = os.environ.get("PORTAL_VERSION") or APP_VERSION

# ポータル本体の更新：新しい版を確かめる GitHub のリポジトリ（所有者/名前）。空にすると確かめない。
PORTAL_UPDATE_REPO = os.environ.get("PORTAL_UPDATE_REPO", "fumit238/sj-portal").strip()
# リポジトリが非公開のときだけ必要：読み取り専用のトークン（このリポジトリの Contents の読み取りだけを許可したもの）
PORTAL_UPDATE_TOKEN = os.environ.get("PORTAL_UPDATE_TOKEN", "").strip()

# 勤務希望の締切：翌月分を、毎月この日までに入力する（月末を超える日は月末）
PORTAL_SHIFT_DEADLINE_DAY = int(os.environ.get("PORTAL_SHIFT_DEADLINE_DAY", "25"))
