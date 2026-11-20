import secrets

from django.conf import settings
from django.utils.cache import patch_cache_control


class SecurityHeadersMiddleware:
    """Cabeceras de seguridad: CSP estricta con nonce, Permissions-Policy y no-store."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.csp_nonce = secrets.token_urlsafe(16)
        resp = self.get_response(request)
        n = request.csp_nonce
        if request.path.startswith("/" + settings.ADMIN_URL):
            # El admin de Django usa estilos en línea: política algo más laxa solo allí.
            csp = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                   "img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; "
                   "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        else:
            csp = (f"default-src 'none'; script-src 'self' 'nonce-{n}'; style-src 'self' 'nonce-{n}'; "
                   "img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; "
                   "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        resp.headers.setdefault("Content-Security-Policy", csp)
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        if request.user.is_authenticated or request.path.startswith("/api/"):
            patch_cache_control(resp, no_store=True, private=True)   # nada sensible queda en caché
        return resp
