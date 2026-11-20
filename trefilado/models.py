from django.conf import settings
import re

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class Estado(models.TextChoices):
    APROBADO = "APROBADO", "Aprobado"
    RECHAZADO = "RECHAZADO", "Rechazado"
    SIN_RECETA = "SIN_RECETA", "Sin receta"


def nombre_visible(usuario):
    """Nombre y apellido si el usuario los tiene; si no, su nombre de usuario."""
    if usuario is None:
        return ""
    return usuario.get_full_name().strip() or usuario.get_username()


# Batch = lote + código extra de 2 caracteres ("XX"), p. ej. L-2026-001-07.
# Es legible para el operador y apto para un código de barras (solo letras ASCII, dígitos y guiones).
SUFIJO_BATCH = re.compile(r"^[0-9]{2}$")


def componer_codigo_batch(id_lote, valor):
    """Devuelve el código completo del batch o None si `valor` no es válido.
    Acepta el sufijo solo ("07") o el código completo ("L-2026-001-07") del mismo lote."""
    valor = (valor or "").strip()
    if valor.startswith(id_lote + "-"):
        valor = valor[len(id_lote) + 1:]
    return f"{id_lote}-{valor}" if SUFIJO_BATCH.match(valor) else None


class Receta(models.Model):
    """Límites aceptables de ángulo (inclusivos) y características del alambrón."""
    nombre = models.CharField(max_length=100, unique=True)
    espesor_mm = models.DecimalField("espesor (mm)", max_digits=5, decimal_places=2)
    materialidad = models.CharField(max_length=100)
    limite_min = models.FloatField("límite mínimo (°)")
    limite_max = models.FloatField("límite máximo (°)")

    class Meta:
        ordering = ["nombre"]
        constraints = [models.CheckConstraint(
            condition=Q(limite_min__lt=F("limite_max")), name="receta_limite_min_menor_que_max")]

    def clean(self):
        if self.limite_min is not None and self.limite_max is not None and self.limite_min >= self.limite_max:
            raise ValidationError("El límite mínimo debe ser menor que el máximo.")

    def __str__(self):
        return self.nombre


class Lote(models.Model):
    """Producción de un batch bajo una receta. La receta puede faltar (estado SIN_RECETA)."""
    id_lote = models.CharField(max_length=50, unique=True)
    receta = models.ForeignKey(Receta, null=True, blank=True, on_delete=models.PROTECT, related_name="lotes")
    creado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-creado_en"]

    def __str__(self):
        return self.id_lote


class DispositivoToken(models.Model):
    """Credencial de un dispositivo de captura (cámara/simulador). Solo se guarda el hash SHA-256:
    el token en claro se muestra una única vez al crearlo (ver comando crear_token_dispositivo)."""
    nombre = models.CharField(max_length=100, unique=True)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(default=timezone.now)
    ultimo_uso = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "token de dispositivo"
        verbose_name_plural = "tokens de dispositivos"

    def __str__(self):
        return f"{self.nombre} ({'activo' if self.activo else 'revocado'})"


class Inspeccion(models.Model):
    lote = models.ForeignKey(Lote, on_delete=models.PROTECT, related_name="inspecciones")
    # Código completo del batch: "<id_lote>-XX" (ver componer_codigo_batch). Los históricos anteriores
    # pueden tener el formato antiguo.
    id_batch = models.CharField("código de batch", max_length=60)
    angulo_medido = models.FloatField("ángulo medido (°)")
    estado = models.CharField(max_length=12, choices=Estado.choices)
    fecha_hora = models.DateTimeField(default=timezone.now)
    operador = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="inspecciones")
    dispositivo = models.ForeignKey(DispositivoToken, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="inspecciones")
    turno = models.ForeignKey("Turno", null=True, blank=True, on_delete=models.SET_NULL, related_name="inspecciones")
    observacion = models.TextField(blank=True)
    # Metadatos variables de la cámara. El servidor agrega la clave reservada "evaluacion"
    # con la instantánea de la receta usada (trazabilidad aunque la receta cambie después).
    datos_simulador_json = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]
        verbose_name = "inspección"
        verbose_name_plural = "inspecciones"
        indexes = [
            models.Index(fields=["-fecha_hora"], name="insp_fecha_desc"),
            models.Index(fields=["lote", "-fecha_hora"], name="insp_lote_fecha"),
            models.Index(fields=["estado"], name="insp_estado"),
        ]
        permissions = [
            ("ver_historico_completo", "Puede ver el histórico completo e inspecciones"),
            ("editar_observacion", "Puede editar la observación de una inspección"),
        ]

    @property
    def receta_evaluada(self):
        return (self.datos_simulador_json or {}).get("evaluacion")

    def __str__(self):
        return f"{self.lote} / {self.id_batch}: {self.angulo_medido}° ({self.estado})"


class Alarma(models.Model):
    """Seguimiento de una inspección RECHAZADA o SIN_RECETA."""
    class EstadoAlarma(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ATENDIDA = "ATENDIDA", "Atendida"

    inspeccion = models.OneToOneField(Inspeccion, on_delete=models.CASCADE, related_name="alarma")
    estado = models.CharField(max_length=10, choices=EstadoAlarma.choices, default=EstadoAlarma.PENDIENTE)
    creada_en = models.DateTimeField(default=timezone.now)
    atendida_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="alarmas_atendidas")
    atendida_en = models.DateTimeField(null=True, blank=True)
    comentario = models.TextField(blank=True)

    class Meta:
        ordering = ["-creada_en"]

    def __str__(self):
        return f"Alarma {self.pk} ({self.estado})"


class EventoAuditoria(models.Model):
    """Registro de eventos de seguridad: accesos, bloqueos, atención de alarmas, tokens."""
    fecha = models.DateTimeField(default=timezone.now, db_index=True)
    evento = models.CharField(max_length=30, db_index=True)
    usuario = models.CharField(max_length=150, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    detalle = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "evento de auditoría"
        verbose_name_plural = "eventos de auditoría"

    def __str__(self):
        return f"{self.fecha:%Y-%m-%d %H:%M:%S} {self.evento} {self.usuario}"


class ConfiguracionSeguridad(models.Model):
    """Parámetros de seguridad editables por el Administrador (una sola fila). Sustituye valores fijos en código:
    django-axes los consulta en cada intento de login (ver seguridad.limite_intentos_login / tiempo_bloqueo)."""
    max_intentos_login = models.PositiveSmallIntegerField(
        "intentos de login permitidos", default=5, validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Cantidad de intentos fallidos antes de bloquear al usuario (1 a 20).")
    minutos_bloqueo = models.PositiveSmallIntegerField(
        "minutos de bloqueo", default=15, validators=[MinValueValidator(1), MaxValueValidator(1440)],
        help_text="Tiempo que dura el bloqueo (1 a 1440 minutos).")
    rechazos_seguidos_alerta = models.PositiveSmallIntegerField(
        "rechazos seguidos para alerta crítica", default=3, validators=[MinValueValidator(2), MaxValueValidator(10)],
        help_text="Con esta cantidad de rechazos consecutivos el operador debe acusar recibo y indicar el motivo (2 a 10).")
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "configuración de seguridad"
        verbose_name_plural = "configuración de seguridad"

    def save(self, *args, **kwargs):
        self.pk = 1                                  # tabla de una sola fila
        super().save(*args, **kwargs)

    @classmethod
    def obtener(cls):
        obj, _ = cls.objects.get_or_create(pk=1, defaults={
            "max_intentos_login": settings.LOGIN_MAX_INTENTOS_DEFECTO})
        return obj

    def __str__(self):
        return f"{self.max_intentos_login} intentos / {self.minutos_bloqueo} min de bloqueo"


class AccionOperador(models.Model):
    """Interacción del operador con el sistema: qué hizo con el siguiente batch tras ver un resultado."""
    class Accion(models.TextChoices):
        ADELANTAR = "ADELANTAR", "Adelantar el siguiente batch"
        RETRASAR = "RETRASAR", "Retrasar el siguiente batch"
        SIN_AJUSTE = "SIN_AJUSTE", "Sin ajuste"

    inspeccion = models.ForeignKey(Inspeccion, on_delete=models.CASCADE, related_name="acciones")
    operador = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                                 related_name="acciones_operador")
    accion = models.CharField(max_length=12, choices=Accion.choices)
    comentario = models.CharField(max_length=300, blank=True)
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "acción del operador"
        verbose_name_plural = "acciones de operadores"

    def __str__(self):
        return f"{self.get_accion_display()} · {self.inspeccion.id_batch}"


class NotificacionBloqueo(models.Model):
    """Aviso para el Administrador: un usuario quedó bloqueado por intentos fallidos de login."""
    usuario = models.CharField(max_length=150)
    ip = models.GenericIPAddressField(null=True, blank=True)
    fecha = models.DateTimeField(default=timezone.now)
    leida = models.BooleanField(default=False)
    leida_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name="+")
    leida_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "notificación de bloqueo"
        verbose_name_plural = "notificaciones de bloqueo"

    @property
    def mensaje(self):
        return f"Usuario «{self.usuario or 'desconocido'}» bloqueado por intentos fallidos de login (IP {self.ip or '?'})."

    def __str__(self):
        return f"Bloqueo de {self.usuario} ({self.fecha:%d/%m %H:%M})"


class MotivoFalla(models.Model):
    """Lista predefinida de motivos de falla (la administra el Administrador)."""
    nombre = models.CharField(max_length=80, unique=True)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "motivo de falla"
        verbose_name_plural = "motivos de falla"

    def __str__(self):
        return self.nombre


class Turno(models.Model):
    """Turno de un operador. Todo batch que entra mientras está abierto queda vinculado a él (trazabilidad).
    Solo puede haber un turno abierto a la vez (restricción en la base de datos)."""
    operador = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="turnos")
    inicio = models.DateTimeField(default=timezone.now)
    fin = models.DateTimeField(null=True, blank=True)
    abierto = models.BooleanField(default=True)
    bitacora = models.TextField("entrega de turno", blank=True, max_length=1000,
                                help_text="Novedades operativas para el siguiente turno (desviaciones, ajustes recientes).")
    cerrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-inicio"]
        constraints = [models.UniqueConstraint(fields=["abierto"], condition=Q(abierto=True), name="un_solo_turno_abierto")]

    def __str__(self):
        return f"Turno de {nombre_visible(self.operador)} ({self.inicio:%d/%m %H:%M})"


class AcuseAlarma(models.Model):
    """Acuse de recibo del operador sobre una alarma: motivo de la falla y acción correctiva tomada."""
    alarma = models.OneToOneField(Alarma, on_delete=models.CASCADE, related_name="acuse")
    operador = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="acuses")
    motivo = models.ForeignKey(MotivoFalla, on_delete=models.PROTECT, related_name="acuses")
    linea_detenida = models.BooleanField("detuvo la línea (enredo real)", default=False)
    velocidad_modificada = models.BooleanField("modificó la velocidad del laminador", default=False)
    comentario = models.CharField(max_length=300, blank=True)
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "acuse de alarma"
        verbose_name_plural = "acuses de alarma"

    def __str__(self):
        return f"Acuse alarma {self.alarma_id}: {self.motivo}"


class SolicitudMantenimiento(models.Model):
    """Ticket rápido del operador hacia mantención/instrumentación (p. ej. cámara sucia o sin señal)."""
    class Tipo(models.TextChoices):
        SUCIA = "CAMARA_SUCIA", "Cámara sucia"
        DESENFOCADA = "CAMARA_DESENFOCADA", "Cámara desenfocada"
        SIN_SENAL = "CAMARA_SIN_SENAL", "Cámara perdiendo señal"
        ILUMINACION = "ILUMINACION", "Iluminación deficiente"
        OTRO = "OTRO", "Otro"

    class EstadoSolicitud(models.TextChoices):
        ABIERTA = "ABIERTA", "Abierta"
        EN_PROCESO = "EN_PROCESO", "En proceso"
        CERRADA = "CERRADA", "Cerrada"

    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    descripcion = models.CharField(max_length=300, blank=True)
    estado = models.CharField(max_length=12, choices=EstadoSolicitud.choices, default=EstadoSolicitud.ABIERTA)
    creada_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="solicitudes")
    creada_en = models.DateTimeField(default=timezone.now)
    turno = models.ForeignKey(Turno, null=True, blank=True, on_delete=models.SET_NULL, related_name="solicitudes")
    resuelta_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    resuelta_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-creada_en"]
        verbose_name = "solicitud de mantenimiento"
        verbose_name_plural = "solicitudes de mantenimiento"

    def __str__(self):
        return f"{self.get_tipo_display()} ({self.get_estado_display()})"
