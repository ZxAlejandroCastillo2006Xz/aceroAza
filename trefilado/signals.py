from axes.signals import user_locked_out
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from .seguridad import ip_cliente, notificar_bloqueo_a_administradores, registrar_evento


def _ip(request):
    return ip_cliente(request) if request is not None else None


@receiver(user_logged_in)
def _login(sender, request, user, **kw):
    registrar_evento("LOGIN", user.get_username(), _ip(request))
    from .captcha import limpiar
    limpiar(request)


@receiver(user_logged_out)
def _logout(sender, request, user, **kw):
    if user:
        registrar_evento("LOGOUT", user.get_username(), _ip(request))


@receiver(user_login_failed)
def _fallo(sender, credentials, request=None, **kw):
    registrar_evento("LOGIN_FALLIDO", (credentials or {}).get("username", ""), _ip(request))
    from .captcha import registrar_fallo
    registrar_fallo(request)


@receiver(user_locked_out)
def _bloqueo(sender, request=None, username=None, ip_address=None, **kw):
    registrar_evento("BLOQUEO", username or "", ip_address, "Demasiados intentos fallidos de login")
    notificar_bloqueo_a_administradores(username, ip_address)
