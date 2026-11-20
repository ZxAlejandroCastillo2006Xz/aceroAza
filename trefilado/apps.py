from django.apps import AppConfig


class TrefiladoConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "trefilado"

    def ready(self):
        from . import signals  # noqa: F401  (registra la auditoría de accesos)
