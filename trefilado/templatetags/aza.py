from django import template

register = template.Library()


@register.filter
def minutos(delta):
    """timedelta -> minutos enteros (redondeo hacia arriba). Se usa en la pantalla de bloqueo."""
    try:
        segundos = int(delta.total_seconds())
    except AttributeError:
        return ""
    return max(1, -(-segundos // 60))
