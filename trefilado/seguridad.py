import hashlib
import logging
import secrets
import time
from datetime import timedelta
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.utils import timezone

log = logging.getLogger(__name__)
PREFIJO_TOKEN = "aza_"  # nosec B105 - prefijo público del formato de token, no es una clave


# ------------------------------------------------------------------ utilidades
def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generar_token() -> str:
    return PREFIJO_TOKEN + secrets.token_urlsafe(32)      # 256 bits de entropía


def ip_cliente(request):
    """IP del cliente. Solo confía en X-Forwarded-For si BEHIND_PROXY=1 (hay Nginx delante)."""
    if settings.BEHIND_PROXY:
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if xff:
            return xff.split(",")[0].strip()[:45]
    return request.META.get("REMOTE_ADDR")


def _ventana(base, ventana=60):
    """Clave de ventana fija: cambia cada `ventana` segundos, así el contador siempre se reinicia.
    (No se usa un TTL sobre una clave única: cache.incr() renueva la expiración y el bloqueo nunca terminaría.)"""
    return f"{base}:{int(time.time() // ventana)}"


def _contar(base, ventana=60):
    """Cuenta eventos dentro de la ventana de tiempo actual (aproximado entre procesos)."""
    clave = _ventana(base, ventana)
    cache.add(clave, 0, ventana * 2)
    try:
        return cache.incr(clave)
    except ValueError:
        cache.set(clave, 1, ventana * 2)
        return 1


def registrar_evento(evento, usuario="", ip=None, detalle=""):
    from .models import EventoAuditoria
    log.info("AUDITORIA %s usuario=%s ip=%s %s", evento, usuario, ip, detalle)
    try:
        EventoAuditoria.objects.create(evento=evento, usuario=str(usuario)[:150], ip=ip or None,
                                       detalle=str(detalle)[:300])
    except Exception:                       # la auditoría nunca debe romper la operación
        log.exception("No se pudo guardar el evento de auditoría")


# ------------------------------------------------------------------ API de dispositivos
def autenticar_dispositivo(request):
    """Devuelve (dispositivo, None) o (None, código_http). 401 token inválido, 429 abuso."""
    from .models import DispositivoToken
    ip = ip_cliente(request) or "?"
    if (cache.get(_ventana(f"apifallos:{ip}")) or 0) >= settings.API_FALLOS_POR_MIN:
        return None, 429
    cabecera = request.headers.get("Authorization", "")
    token = cabecera[7:].strip() if cabecera.startswith("Bearer ") else ""
    disp = None
    if token and len(token) <= 200:
        disp = DispositivoToken.objects.filter(token_hash=hash_token(token), activo=True).first()
    if disp is None:
        _contar(f"apifallos:{ip}")
        log.warning("API: token ausente, inválido o revocado desde %s", ip)
        return None, 401
    if _contar(f"apiok:{disp.pk}") > settings.API_LIMITE_POR_MIN:
        log.warning("API: límite de tasa excedido por el dispositivo %s", disp.nombre)
        return None, 429
    ahora = timezone.now()
    if disp.ultimo_uso is None or ahora - disp.ultimo_uso > timedelta(seconds=60):
        DispositivoToken.objects.filter(pk=disp.pk).update(ultimo_uso=ahora)
    return disp, None


# ------------------------------------------------------------------ usuarios con sesión
def api_permiso(permiso):
    """Para endpoints JSON de sesión: 401 sin login, 403 sin permiso (nunca redirige)."""
    def deco(vista):
        @wraps(vista)
        def envoltura(request, *a, **kw):
            if not request.user.is_authenticated:
                return JsonResponse({"error": "No autenticado"}, status=401)
            if not request.user.has_perm(permiso):
                return JsonResponse({"error": "Sin permiso"}, status=403)
            return vista(request, *a, **kw)
        return envoltura
    return deco


# ------------------------------------------------------------------ configuración editable (django-axes)
def limite_intentos_login(request, credentials):
    """Intentos fallidos permitidos: se lee de la tabla ConfiguracionSeguridad, no del código."""
    from .models import ConfiguracionSeguridad
    try:
        return ConfiguracionSeguridad.obtener().max_intentos_login
    except Exception:                       # si la BD falla, se usa el valor por defecto (nunca abrir el login)
        log.exception("No se pudo leer la configuración de seguridad")
        return settings.LOGIN_MAX_INTENTOS_DEFECTO


def tiempo_bloqueo(request=None):
    from .models import ConfiguracionSeguridad
    try:
        return timedelta(minutes=ConfiguracionSeguridad.obtener().minutos_bloqueo)
    except Exception:
        log.exception("No se pudo leer la configuración de seguridad")
        return timedelta(minutes=15)


def notificar_bloqueo_a_administradores(usuario, ip):
    """Crea la notificación interna y envía correo a Supervisores, Administradores y superusuarios.
    El Supervisor de turno es quien puede desbloquear al operador sin detener la producción."""
    from django.contrib.auth import get_user_model
    from django.core.mail import send_mail
    from django.db.models import Q
    from .models import NotificacionBloqueo
    try:
        usuario = str(usuario or "")[:150]
        # Un solo aviso (y un solo correo) por bloqueo: los intentos que siguen llegando mientras la cuenta
        # está bloqueada no generan avisos nuevos, así un ataque de fuerza bruta no inunda al Supervisor.
        if NotificacionBloqueo.objects.filter(usuario=usuario, leida=False).exists():
            registrar_evento("BLOQUEO_REPETIDO", usuario, ip, "Intento sobre una cuenta ya bloqueada (sin aviso nuevo)")
            return
        n = NotificacionBloqueo.objects.create(usuario=usuario, ip=ip or None)
        mensaje = n.mensaje
        correos = set(get_user_model().objects.filter(is_active=True).exclude(email="").filter(
            Q(groups__name__in=["Supervisor", "Administrador"]) | Q(is_superuser=True)).values_list("email", flat=True))
        correos.update(settings.ALERT_EMAILS)
        if correos:
            send_mail("[AZA] Bloqueo de usuario", mensaje, None, sorted(correos), fail_silently=True)
    except Exception:                       # la notificación nunca debe romper el flujo de login
        log.exception("No se pudo notificar el bloqueo")


def notificar_solicitud_clave(solicitud):
    """Avisa por correo a Supervisores y Administradores que hay una solicitud de restablecimiento pendiente.
    El correo NO lleva el código: el código solo se genera al aprobar y se entrega en persona."""
    from django.contrib.auth import get_user_model
    from django.core.mail import send_mail
    from django.db.models import Q
    try:
        correos = set(get_user_model().objects.filter(is_active=True).exclude(email="").filter(
            Q(groups__name__in=["Supervisor", "Administrador"]) | Q(is_superuser=True)).values_list("email", flat=True))
        correos.update(settings.ALERT_EMAILS)
        if correos:
            send_mail("[AZA] Solicitud de restablecimiento de contraseña",
                      f"El usuario «{solicitud.usuario.get_username()}» pidió restablecer su contraseña "
                      f"(IP {solicitud.ip or '?'}). Revísala en «Solicitudes de clave» de AZA Monitor: "
                      "confirma la identidad de la persona antes de aprobar.",
                      None, sorted(correos), fail_silently=True)
    except Exception:                       # el aviso nunca debe romper la solicitud
        log.exception("No se pudo notificar la solicitud de restablecimiento")
