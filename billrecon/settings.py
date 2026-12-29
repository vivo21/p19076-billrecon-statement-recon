"""billrecon 判分工程配置。

数据库、渠道桩地址、端口全部可用环境变量覆盖（TASK §6 手工复现链）；
缺省值即判分约定：PG 17.6 @ 127.0.0.1:5433 / 库 billrecon / 应用 8215 / 渠道桩 9802。
口令 clawhunt123 为判分合成凭证（SOURCES.md 申报），非真实密钥。
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get(
    "BILLRECON_SECRET_KEY", "billrecon-local-eval-synthetic-key-not-a-secret"
)
DEBUG = False
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "rest_framework",
    "reconapp",
]

MIDDLEWARE = [
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "billrecon.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("BILLRECON_DB_NAME", "billrecon"),
        "USER": os.environ.get("BILLRECON_DB_USER", "postgres"),
        "PASSWORD": os.environ.get("BILLRECON_DB_PASSWORD", "clawhunt123"),
        "HOST": os.environ.get("BILLRECON_DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("BILLRECON_DB_PORT", "5433"),
        "CONN_MAX_AGE": 30,
    }
}

# 渠道桩（mock-pay）：账单申请/轮询/下载的对端。verifier 经 __inject/__clock 控制其故障。
CHANNEL_BASE = os.environ.get("BILLRECON_CHANNEL_BASE", "http://127.0.0.1:9802")

# 渠道共享密钥（HMAC-SHA256 签名用）。判分合成值，非真实凭证（SOURCES.md 申报）。
CHANNEL_SECRET = os.environ.get("BILLRECON_CHANNEL_SECRET", "ch-synthetic-shared-key-20261227")

# 商户→渠道号映射的本地登记表（渠道侧商户号合成）
CHANNEL_MERCHANT_PREFIX = "CH"

REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "reconapp.errors.drf_exception_handler",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "UNAUTHENTICATED_USER": None,
    "UNAUTHENTICATED_TOKEN": None,
}

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "UTC"
USE_TZ = True
STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}

DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024 * 1024
