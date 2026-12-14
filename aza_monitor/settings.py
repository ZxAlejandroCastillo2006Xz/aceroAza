"""Configuración del proyecto Aceros AZA. Los secretos vienen del entorno / archivo .env."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _cargar_env(ruta):
    """Lector mínimo de .env (sin dependencias). No pisa variables ya definidas."""
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        k, v = linea.split("=", 1)
        os.environ.setdefault(k.strip(), v.split("  #")[0].strip().strip('"').strip("'"))


_cargar_env(BASE_DIR / ".env")

DEBUG = os.environ.get("DEBUG", "0") == "1"
SECRET_KEY = os.environ.get("SECRET_KEY") or ("dev-insegura-solo-local" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("Define SECRET_KEY en el entorno o en .env")
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]  # https://mi-app.onrender.com
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "axes",
    "trefilado",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",        # sirve /static/ desde Gunicorn (Render, Railway, EC2 sin Nginx)
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "trefilado.middleware.SecurityHeadersMiddleware",   # CSP con nonce, Permissions-Policy, no-store
    "axes.middleware.AxesMiddleware",                    # debe ir al final
]

ROOT_URLCONF = "aza_monitor.urls"
WSGI_APPLICATION = "aza_monitor.wsgi.application"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "trefilado.context_processors.csp",
        "trefilado.context_processors.app_info",
        "trefilado.context_processors.avisos_clave",
    ]},
}]

# ---- Base de datos: PostgreSQL (producción y desarrollo), MariaDB/MySQL o SQLite (pruebas rápidas)
_MOTOR = os.environ.get("DB_ENGINE", "sqlite")
if _MOTOR == "postgres":
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("DB_NAME", "aceros_aza"),
        "USER": os.environ.get("DB_USER", "aza_app"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "5432"),
        # AWS RDS exige TLS. Con DB_SSLROOTCERT (ruta al global-bundle.pem de AWS) se valida el servidor (verify-full);
        # sin él se usa DB_SSLMODE (por defecto "prefer": cifra si el servidor lo ofrece, sirve para PostgreSQL local).
        "OPTIONS": {k: v for k, v in {
            "sslmode": "verify-full" if os.environ.get("DB_SSLROOTCERT") else os.environ.get("DB_SSLMODE", "prefer"),
            "sslrootcert": (str(BASE_DIR / os.environ["DB_SSLROOTCERT"]) if os.environ.get("DB_SSLROOTCERT")
                            and not os.path.isabs(os.environ["DB_SSLROOTCERT"]) else os.environ.get("DB_SSLROOTCERT")),
        }.items() if v},
        "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "60")),   # reutiliza conexiones: menos latencia hacia RDS
        "CONN_HEALTH_CHECKS": True,
    }}
elif _MOTOR == "mysql":
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ.get("DB_NAME", "aceros_aza"),
        "USER": os.environ.get("DB_USER", "aza_app"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4"},
    }}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---- Identificación de la aplicación (se muestra al pie de cada pantalla y en "Acerca de")
APP_NOMBRE = "AZA Monitor — Trazabilidad del trefilado"
APP_VERSION = "1.5.0"
APP_FECHA_VERSION = "2026-12-11"
APP_EQUIPO = ["José Vallejos", "Bastián Vergara", "Alejandro Castillo"]
APP_INSTITUCION = "INACAP · Proyecto Integrado · Desafío API 2 (Robotic Systems Chile)"

LANGUAGE_CODE = "es-cl"
TIME_ZONE = "America/Santiago"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"}}
STATICFILES_DIRS = [BASE_DIR / "static"]

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

# ---- Parámetros del dominio y de la API
ANGULO_MIN = float(os.environ.get("ANGULO_MIN", "0"))
ANGULO_MAX = float(os.environ.get("ANGULO_MAX", "360"))
ALERT_EMAILS = [e.strip() for e in os.environ.get("ALERT_EMAILS", "").split(",") if e.strip()]
DEFAULT_FROM_EMAIL = "alertas@aceros-aza.local"
if DEBUG:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# ---- Seguridad -------------------------------------------------------------------
BEHIND_PROXY = os.environ.get("BEHIND_PROXY", "0") == "1"   # 1 si hay Nginx delante (confía en X-Forwarded-For)
ADMIN_URL = os.environ.get("ADMIN_URL", "admin/").strip("/") + "/"   # en producción: una ruta no obvia

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(os.environ.get("SESSION_HORAS", "8")) * 3600   # un turno; luego hay que reingresar
CSRF_COOKIE_HTTPONLY = True                                  # los formularios usan {% csrf_token %}
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024                      # ninguna petición necesita más de 64 KB
DATA_UPLOAD_MAX_NUMBER_FIELDS = 100

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SECURE_REDIRECT_EXEMPT = [r"^salud/$"]                   # health-check local sin TLS
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = os.environ.get("HSTS_PRELOAD", "0") == "1"   # solo si el dominio es suyo y exclusivo HTTPS
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Bloqueo de login por intentos fallidos (django-axes)
AUTHENTICATION_BACKENDS = ["axes.backends.AxesStandaloneBackend", "django.contrib.auth.backends.ModelBackend"]
# Valor inicial; después manda la tabla "Configuración de seguridad" (editable en /admin/ sin tocar código).
LOGIN_MAX_INTENTOS_DEFECTO = int(os.environ.get("LOGIN_MAX_INTENTOS", "5"))
AXES_FAILURE_LIMIT = "trefilado.seguridad.limite_intentos_login"
AXES_COOLOFF_TIME = "trefilado.seguridad.tiempo_bloqueo"
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "registration/bloqueado.html"
if BEHIND_PROXY:
    AXES_IPWARE_META_PRECEDENCE_ORDER = ["HTTP_X_FORWARDED_FOR", "REMOTE_ADDR"]

# Límites de la API (por dispositivo y por IP ante tokens inválidos), por minuto
API_LIMITE_POR_MIN = int(os.environ.get("API_LIMITE_POR_MIN", "120"))
API_FALLOS_POR_MIN = int(os.environ.get("API_FALLOS_POR_MIN", "20"))
# Captura del alambrón enviada por el dispositivo (opcional en cada medición)
CAPTURA_MAX_BYTES = int(os.environ.get("CAPTURA_MAX_KB", "400")) * 1024   # imagen original, antes de base64
CAPTURA_MAX_PIXELES = 12_000_000                                          # tope contra imágenes gigantes
CAPTURA_MAX_LADO = 1280                                                    # se reduce a este lado mayor al guardar
API_MAX_CUERPO = CAPTURA_MAX_BYTES * 4 // 3 + 64 * 1024                    # JSON + imagen en base64
# Caché compartida entre procesos (python manage.py createcachetable)
CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "cache_aza"}}

LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"std": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "std"}},
    "loggers": {"trefilado": {"handlers": ["console"], "level": "INFO"},
                "axes": {"handlers": ["console"], "level": "WARNING"}},
}
