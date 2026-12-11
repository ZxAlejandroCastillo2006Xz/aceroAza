import functools


def csp(request):
    """Expone el nonce de CSP a las plantillas (<script nonce="{{ csp_nonce }}">)."""
    return {"csp_nonce": getattr(request, "csp_nonce", "")}


@functools.lru_cache(maxsize=1)
def _logo():
    """Usa el logo oficial si el equipo lo dejó en static/trefilado/ (se busca una sola vez por proceso)."""
    from django.contrib.staticfiles import finders
    for nombre in ("trefilado/logo-aza.svg", "trefilado/logo-aza.png"):
        if finders.find(nombre):
            return nombre
    return None


def app_info(request):
    """Versión y autoría visibles en todas las pantallas (pie de página y "Acerca de")."""
    from django.conf import settings
    return {"app": {"nombre": settings.APP_NOMBRE, "version": settings.APP_VERSION,
                    "fecha": settings.APP_FECHA_VERSION, "equipo": settings.APP_EQUIPO,
                    "equipo_txt": ", ".join(settings.APP_EQUIPO[:-1]) + " y " + settings.APP_EQUIPO[-1],
                    "institucion": settings.APP_INSTITUCION, "logo": _logo()}}
