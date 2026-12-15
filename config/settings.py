"""
Настройки Django-проекта «FloraIS» — информационная система цветочного магазина.

Конфигурация читается из переменных окружения. Для локальной разработки можно
создать файл `.env` в корне проекта (см. `.env.example`).
"""

from pathlib import Path
from urllib.parse import unquote, urlparse
import os


BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Минимальный загрузчик .env без внешних зависимостей."""

    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-florais-educational-project-change-me-in-production",
)
DEBUG = _env_bool("DJANGO_DEBUG", "1")
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(",")
    if host.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# HTTPS-настройки. По умолчанию выключены, потому что Docker-демо работает по
# HTTP; за обратным прокси с TLS включите их через переменные окружения.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = _env_bool("DJANGO_SECURE_SSL_REDIRECT", "0")
SESSION_COOKIE_SECURE = _env_bool("DJANGO_SECURE_COOKIES", "0")
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = SECURE_HSTS_SECONDS > 0
SECURE_HSTS_PRELOAD = SECURE_HSTS_SECONDS > 0

# Дополнительные приложения подключаются только если установлены,
# чтобы проект запускался и без production/API-пакетов.
try:  # pragma: no cover - зависит от окружения
    import whitenoise  # noqa: F401

    HAS_WHITENOISE = True
except ImportError:  # pragma: no cover
    HAS_WHITENOISE = False

try:  # pragma: no cover - зависит от окружения
    import drf_spectacular  # noqa: F401

    HAS_SPECTACULAR = True
except ImportError:  # pragma: no cover
    HAS_SPECTACULAR = False

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "rest_framework",
    "rest_framework.authtoken",
    "shop",
]
if HAS_SPECTACULAR:
    INSTALLED_APPS.append("drf_spectacular")

AUTH_USER_MODEL = "shop.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
]
if HAS_WHITENOISE:
    MIDDLEWARE.append("whitenoise.middleware.WhiteNoiseMiddleware")
MIDDLEWARE += [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.debug",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "shop.context_processors.global_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

def _database_config() -> dict:
    """SQLite по умолчанию, PostgreSQL через DATABASE_URL."""

    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    parsed = urlparse(url)
    if parsed.scheme in {"postgres", "postgresql"}:
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed.path.lstrip("/")),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "localhost",
            "PORT": str(parsed.port or 5432),
            "CONN_MAX_AGE": 60,
        }
    if parsed.scheme == "sqlite":
        name = unquote(parsed.path)
        if name in {"", "/"}:
            name = str(BASE_DIR / "db.sqlite3")
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": name}
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }


DATABASES = {"default": _database_config()}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ru-ru"
TIME_ZONE = "Europe/Moscow"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

if not DEBUG and HAS_WHITENOISE:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        },
    }

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "home"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.BasicAuthentication",
        "rest_framework.authentication.TokenAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticatedOrReadOnly",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_FILTER_BACKENDS": [
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.environ.get("API_THROTTLE_ANON", "60/hour"),
        "user": os.environ.get("API_THROTTLE_USER", "1000/hour"),
    },
    "DATETIME_FORMAT": "%d.%m.%Y %H:%M",
    "DATE_FORMAT": "%d.%m.%Y",
}
if HAS_SPECTACULAR:
    REST_FRAMEWORK["DEFAULT_SCHEMA_CLASS"] = "drf_spectacular.openapi.AutoSchema"

SPECTACULAR_SETTINGS = {
    "TITLE": "FloraIS REST API",
    "DESCRIPTION": "Информационная система цветочного магазина: товары, заказы, "
    "продажи, прогноз спроса и рекомендации по закупке.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

# Параметры прогнозного модуля (можно переопределить в .env)
FORECAST_SAFETY_STOCK_RATE = float(os.environ.get("FORECAST_SAFETY_STOCK_RATE", "0.15"))
FORECAST_MODEL = os.environ.get("FORECAST_MODEL", "sarimax")
FORECAST_HORIZON_DAYS = int(os.environ.get("FORECAST_HORIZON_DAYS", "7"))
# Условная стоимость ошибок для подбора порога тревоги.
FORECAST_COST_FP = float(os.environ.get("FORECAST_COST_FP", "1"))
FORECAST_COST_FN = float(os.environ.get("FORECAST_COST_FN", "3"))
# empirical — интервалы по квантилям остатков, model — доверительный интервал SARIMAX.
FORECAST_INTERVAL_MODE = os.environ.get("FORECAST_INTERVAL_MODE", "empirical")
FORECAST_WALK_FORWARD_FOLDS = int(os.environ.get("FORECAST_WALK_FORWARD_FOLDS", "3"))
FORECAST_WALK_FORWARD_HORIZON = int(os.environ.get("FORECAST_WALK_FORWARD_HORIZON", "90"))
# Калибровка интервалов и смещения по out-of-sample хвосту обучающего ряда.
# Модель учится на первой части истории и проверяется на последней, поэтому
# поправки оцениваются на данных, которых она не видела.
FORECAST_CALIBRATION_ENABLED = _env_bool("FORECAST_CALIBRATION_ENABLED", "1")
FORECAST_BIAS_CORRECTION = _env_bool("FORECAST_BIAS_CORRECTION", "1")
FORECAST_CALIBRATION_FOLDS = int(os.environ.get("FORECAST_CALIBRATION_FOLDS", "2"))
FORECAST_THRESHOLD_VALIDATION_FOLDS = int(
    os.environ.get("FORECAST_THRESHOLD_VALIDATION_FOLDS", "4")
)
FORECAST_CALIBRATION_WINDOW_DAYS = int(
    os.environ.get("FORECAST_CALIBRATION_WINDOW_DAYS", "60")
)
FORECAST_CALIBRATION_STEP_DAYS = int(
    os.environ.get("FORECAST_CALIBRATION_STEP_DAYS", "120")
)
FORECAST_CALIBRATION_MIN_TRAIN_DAYS = int(
    os.environ.get("FORECAST_CALIBRATION_MIN_TRAIN_DAYS", "120")
)
# Конформный квантиль абсолютных относительных ошибок для 80% интервала.
FORECAST_INTERVAL_QUANTILE = float(
    os.environ.get("FORECAST_INTERVAL_QUANTILE", "0.90")
)
# Ограничение поправки смещения, чтобы шумный хвост не «разогнал» прогноз.
FORECAST_BIAS_CLIP = float(os.environ.get("FORECAST_BIAS_CLIP", "0.15"))
# Запуск в статусе running старше N минут считается зависшим.
FORECAST_STUCK_RUN_MINUTES = int(os.environ.get("FORECAST_STUCK_RUN_MINUTES", "180"))
# Фоновое обучение: True — задание выполняется в daemon-потоке,
# False — синхронно (удобно для тестов и отладки).
FORECAST_ASYNC_JOBS = _env_bool("FORECAST_ASYNC_JOBS", "1")
# True — задание выполняется в daemon-потоке процесса web; False — остаётся
# в очереди для отдельного воркера (`manage.py run_job_worker`).
FORECAST_JOB_THREAD = _env_bool("FORECAST_JOB_THREAD", "1")

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "{levelname} {asctime} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
    },
    "root": {"handlers": ["console"], "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO")},
}
