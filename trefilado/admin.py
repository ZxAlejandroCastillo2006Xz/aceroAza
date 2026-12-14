from django.contrib import admin

from .models import (AccionOperador, AcuseAlarma, Alarma, ConfiguracionSeguridad, DispositivoToken, EventoAuditoria, Inspeccion, Lote,
                     MotivoFalla, NotificacionBloqueo, Receta, SolicitudMantenimiento, SolicitudRestablecimiento, Turno, CapturaInspeccion)


@admin.register(Receta)
class RecetaAdmin(admin.ModelAdmin):
    list_display = ("codigo", "nombre", "espesor_mm", "materialidad", "rendimiento_palanquilla_m",
                    "limite_min", "angulo_ideal", "limite_max")
    search_fields = ("codigo", "nombre", "materialidad")


@admin.register(Lote)
class LoteAdmin(admin.ModelAdmin):
    list_display = ("id_lote", "receta", "creado_en")
    list_filter = ("receta",)
    search_fields = ("id_lote",)


@admin.register(Inspeccion)
class InspeccionAdmin(admin.ModelAdmin):
    list_display = ("id_batch", "lote", "angulo_medido", "estado", "fecha_hora")
    list_filter = ("estado", "fecha_hora", "lote")
    search_fields = ("id_batch", "lote__id_lote")
    date_hierarchy = "fecha_hora"

    def has_add_permission(self, request):          # las inspecciones solo entran por la API
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    def get_readonly_fields(self, request, obj=None):
        # Quien no es superusuario solo puede editar la observación.
        if request.user.is_superuser:
            return ()
        return ("lote", "id_batch", "angulo_medido", "estado", "fecha_hora", "operador", "datos_simulador_json")


@admin.register(Alarma)
class AlarmaAdmin(admin.ModelAdmin):
    list_display = ("id", "inspeccion", "estado", "creada_en", "atendida_por", "atendida_en")
    list_filter = ("estado", "creada_en")
    readonly_fields = ("inspeccion", "creada_en", "atendida_por", "atendida_en")

    def has_add_permission(self, request):
        return False


@admin.register(DispositivoToken)
class DispositivoTokenAdmin(admin.ModelAdmin):
    """Los tokens se crean por consola (se muestran una sola vez). Aquí solo se revocan o reactivan."""
    list_display = ("nombre", "activo", "creado_en", "ultimo_uso")
    list_filter = ("activo",)
    readonly_fields = ("nombre", "creado_en", "ultimo_uso")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False                     # se revoca (activo=False) para conservar la trazabilidad


@admin.register(EventoAuditoria)
class EventoAuditoriaAdmin(admin.ModelAdmin):
    list_display = ("fecha", "evento", "usuario", "ip", "detalle")
    list_filter = ("evento", "fecha")
    search_fields = ("usuario", "ip", "detalle")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False                     # la bitácora no se edita ni se borra desde la aplicación


@admin.register(ConfiguracionSeguridad)
class ConfiguracionSeguridadAdmin(admin.ModelAdmin):
    """Tabla de una sola fila: el Administrador cambia aquí los intentos de login y el tiempo de bloqueo."""
    list_display = ("max_intentos_login", "minutos_bloqueo", "captcha_tras_fallos", "rechazos_seguidos_alerta", "actualizado_en")
    list_display_links = ("max_intentos_login",)

    def has_add_permission(self, request):
        ConfiguracionSeguridad.obtener()          # garantiza que la fila exista; no se crean más
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        from .seguridad import ip_cliente, registrar_evento
        registrar_evento("CONFIG_SEGURIDAD", request.user.get_username(), ip_cliente(request),
                         f"intentos={obj.max_intentos_login} bloqueo_min={obj.minutos_bloqueo}")

    def changelist_view(self, request, extra_context=None):
        ConfiguracionSeguridad.obtener()
        return super().changelist_view(request, extra_context)


@admin.register(AccionOperador)
class AccionOperadorAdmin(admin.ModelAdmin):
    list_display = ("fecha", "operador", "accion", "inspeccion", "comentario")
    list_filter = ("accion", "operador", "fecha")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(NotificacionBloqueo)
class NotificacionBloqueoAdmin(admin.ModelAdmin):
    list_display = ("fecha", "usuario", "ip", "leida", "leida_por")
    list_filter = ("leida", "fecha")

    def has_add_permission(self, request):
        return False

    def get_readonly_fields(self, request, obj=None):
        return ("usuario", "ip", "fecha", "leida_por", "leida_en")


@admin.register(MotivoFalla)
class MotivoFallaAdmin(admin.ModelAdmin):
    """Lista predefinida de motivos de falla que ve el operador al acusar una alarma."""
    list_display = ("nombre", "activo")
    list_filter = ("activo",)


class _SoloLectura(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Turno)
class TurnoAdmin(_SoloLectura):
    list_display = ("inicio", "fin", "operador", "abierto", "bitacora")
    list_filter = ("abierto", "operador")


@admin.register(AcuseAlarma)
class AcuseAlarmaAdmin(_SoloLectura):
    list_display = ("fecha", "operador", "alarma", "motivo", "linea_detenida", "velocidad_modificada")
    list_filter = ("motivo", "linea_detenida", "velocidad_modificada")


@admin.register(SolicitudMantenimiento)
class SolicitudMantenimientoAdmin(_SoloLectura):
    list_display = ("creada_en", "tipo", "estado", "creada_por", "resuelta_en")
    list_filter = ("tipo", "estado")


@admin.register(SolicitudRestablecimiento)
class SolicitudRestablecimientoAdmin(admin.ModelAdmin):
    """Solo lectura: se aprueban desde «Solicitudes de clave», que exige confirmar la identidad y audita."""
    list_display = ("usuario", "estado", "creada_en", "resuelta_por", "resuelta_en", "usada_en")
    list_filter = ("estado",)
    exclude = ("codigo_hash",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CapturaInspeccion)
class CapturaInspeccionAdmin(admin.ModelAdmin):
    """Solo lectura: la captura es evidencia del batch y no se edita."""
    list_display = ("inspeccion", "ancho", "alto", "bytes", "creada_en")
    exclude = ("imagen",)
    readonly_fields = ("inspeccion", "ancho", "alto", "bytes", "sha256", "creada_en")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
