"""CAPTCHA propio (sin servicios externos, compatible con la CSP): una suma simple que se pide solo después de
N intentos fallidos desde la misma IP (N lo define el Administrador). Frena scripts de fuerza bruta sin molestar
al operador que se equivoca una vez. La respuesta se guarda en la sesión como hash y sirve una sola vez."""
import hashlib
import hmac
import secrets
import time

from django.conf import settings
from django.core.cache import cache

from .seguridad import ip_cliente

VIGENCIA_FALLOS = 30 * 60          # los fallos se olvidan tras 30 min sin intentos
VIGENCIA_DESAFIO = 5 * 60          # el desafío caduca a los 5 min
_SESION = "captcha_login"


def _clave(request):
    return f"loginfallos:{ip_cliente(request) or '?'}"


def _hash(respuesta):
    return hmac.new(settings.SECRET_KEY.encode(), str(respuesta).encode(), hashlib.sha256).hexdigest()


def registrar_fallo(request):
    if request is None:
        return
    clave = _clave(request)
    cache.add(clave, 0, VIGENCIA_FALLOS)
    try:
        cache.incr(clave)
    except ValueError:
        cache.set(clave, 1, VIGENCIA_FALLOS)
    cache.touch(clave, VIGENCIA_FALLOS)


def limpiar_ip(ip):
    """La usa el desbloqueo del Supervisor: el operador vuelve a entrar sin CAPTCHA."""
    if ip:
        cache.delete(f"loginfallos:{ip}")


def limpiar(request):
    if request is not None:
        cache.delete(_clave(request))
        request.session.pop(_SESION, None)


def requerido(request):
    from .models import ConfiguracionSeguridad
    try:
        umbral = ConfiguracionSeguridad.obtener().captcha_tras_fallos
    except Exception:                  # si la BD falla se exige (opción segura)
        umbral = 1
    return bool(umbral) and (cache.get(_clave(request)) or 0) >= umbral


def nuevo_desafio(request, clave=_SESION):
    """`clave` separa desafíos de pantallas distintas (login, recuperación de contraseña)."""
    a, b = 2 + secrets.randbelow(18), 2 + secrets.randbelow(18)
    request.session[clave] = {"h": _hash(a + b), "t": int(time.time())}
    return f"¿Cuánto es {a} + {b}?"


def verificar(request, respuesta, clave=_SESION):
    """True si la respuesta coincide con el último desafío. El desafío se consume (un solo uso)."""
    dato = request.session.pop(clave, None)
    if not dato or time.time() - dato.get("t", 0) > VIGENCIA_DESAFIO:
        return False
    return hmac.compare_digest(dato.get("h", ""), _hash(str(respuesta).strip()))
