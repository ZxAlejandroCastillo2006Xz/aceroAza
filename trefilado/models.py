from django.conf import settings
import math
import re

from django.core.exceptions import ValidationError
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


# "Códigos que hablan" (apto para código de barras: solo letras ASCII, dígitos y guiones)
#   Lote : AAAAMMDD-<código receta>-NN       p. ej. 20261211-R55S08-01  -> fecha de inicio, receta, correlativo del día
#   Batch: <lote>-B<XX>-<HHMM>               p. ej. 20261211-R55S08-01-B07-1432 -> lote, número de batch y hora del disparo
# La cámara solo envía el número XX; el servidor arma el resto, así el código no depende del dispositivo.
SUFIJO_BATCH = re.compile(r"^B?([0-9]{2})$")
CODIGO_RECETA = re.compile(r"^[A-Z0-9]{2,10}$")
PALANQUILLA_LARGO_M = 12.0          # palanquilla estándar de AZA: 12 m de largo
PALANQUILLA_LADO_MM = 130.0         # sección 130 x 130 mm


def componer_codigo_batch(id_lote, valor, momento=None):
    """Devuelve el código completo del batch o None si `valor` no es válido.
    Acepta el número solo ("07" o "B07") o con el lote adelante ("<lote>-07"); la hora sale de `momento`."""
    valor = (valor or "").strip()
    if valor.startswith(id_lote + "-"):
        valor = valor[len(id_lote) + 1:]
    m = SUFIJO_BATCH.match(valor)
    if not m:
        return None
    momento = timezone.localtime(momento or timezone.now())
    return f"{id_lote}-B{m.group(1)}-{momento:%H%M}"


def rendimiento_teorico_m(espesor_mm):
    """Metros de alambrón por palanquilla (conservación del volumen, sin pérdidas):
    largo · lado² / (π · (d/2)²). Para 5,5 mm da ≈ 8.500 m, coherente con los ~8 km por batch del caso."""
    d = float(espesor_mm or 0)
    if d <= 0:
        return None
    return round(PALANQUILLA_LARGO_M * (PALANQUILLA_LADO_MM / 1000) ** 2 / (math.pi * (d / 2000) ** 2))


class Receta(models.Model):
    """Receta de producción (la administra solo el Administrador): características del alambrón, rendimiento de la
    palanquilla y ángulo de salida ideal con sus límites aceptables (inclusivos)."""
    codigo = models.CharField("código", max_length=10, unique=True, blank=True,
                              help_text="Código corto que aparece en el código del lote (2 a 10 letras mayúsculas o dígitos). "
                                        "Vacío = se genera con el espesor y el acero, p. ej. 5,5 mm SAE 1008 -> R55S1008.")
    nombre = models.CharField(max_length=100, unique=True)
    espesor_mm = models.DecimalField("espesor del alambrón (mm)", max_digits=5, decimal_places=2,
                                     validators=[MinValueValidator(0.5)])
    materialidad = models.CharField("tipo de acero", max_length=100, help_text="Calidad del acero, p. ej. SAE 1008.")
    rendimiento_palanquilla_m = models.PositiveIntegerField(
        "rendimiento de la palanquilla (m de alambrón)", null=True, blank=True,
        help_text="Metros de alambrón por palanquilla de 12 m y 130×130 mm. Si se deja vacío se calcula el valor teórico.")
    angulo_ideal = models.FloatField("ángulo ideal de salida (°)", null=True, blank=True,
                                     help_text="Debe estar entre los límites. Si se deja vacío se usa el punto medio.")
    limite_min = models.FloatField("límite mínimo (°)")
    limite_max = models.FloatField("límite máximo (°)")

    class Meta:
        ordering = ["nombre"]
        constraints = [models.CheckConstraint(
            condition=Q(limite_min__lt=F("limite_max")), name="receta_limite_min_menor_que_max")]

    def clean(self):
        errores = {}
        self.codigo = (self.codigo or "").strip().upper()
        if self.codigo and not CODIGO_RECETA.match(self.codigo):
            errores["codigo"] = "Usa de 2 a 10 letras mayúsculas o dígitos, sin espacios ni guiones."
        if self.limite_min is not None and self.limite_max is not None and self.limite_min >= self.limite_max:
            errores["limite_max"] = "El límite mínimo debe ser menor que el máximo."
        elif (self.angulo_ideal is not None and self.limite_min is not None and self.limite_max is not None
              and not (self.limite_min <= self.angulo_ideal <= self.limite_max)):
            errores["angulo_ideal"] = "El ángulo ideal debe estar entre el límite mínimo y el máximo."
        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        self.codigo = (self.codigo or "").strip().upper() or self._codigo_automatico()
        if self.angulo_ideal is None and self.limite_min is not None and self.limite_max is not None:
            self.angulo_ideal = round((self.limite_min + self.limite_max) / 2, 2)
        if self.rendimiento_palanquilla_m is None:
            self.rendimiento_palanquilla_m = rendimiento_teorico_m(self.espesor_mm)
        super().save(*args, **kwargs)

    def _codigo_automatico(self):
        espesor = re.sub(r"[^0-9]", "", f"{float(self.espesor_mm or 0):g}")[:3]
        acero = re.sub(r"[^A-Z0-9]", "", (self.materialidad or "").upper())
        base = (f"R{espesor}" + (acero[0] + re.sub(r"[^0-9]", "", acero)[-4:] if acero else ""))[:8]
        codigo, n = base, 2
        while Receta.objects.filter(codigo=codigo).exclude(pk=self.pk).exists():
            codigo, n = f"{base[:8]}{n}", n + 1
        return codigo

    @property
    def rendimiento_teorico_m(self):
        return rendimiento_teorico_m(self.espesor_mm)

    def __str__(self):
        return self.nombre


class Lote(models.Model):
    """Producción bajo una receta (puede durar horas o días). La receta puede faltar (estado SIN_RECETA)."""
    id_lote = models.CharField("código de lote", max_length=50, unique=True, blank=True,
                               help_text="Déjalo vacío para generarlo: AAAAMMDD-<código receta>-NN.")
    receta = models.ForeignKey(Receta, null=True, blank=True, on_delete=models.PROTECT, related_name="lotes")
    creado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-creado_en"]

    def save(self, *args, **kwargs):
        if not (self.id_lote or "").strip():
            self.id_lote = self.generar_codigo()
        super().save(*args, **kwargs)

    def generar_codigo(self):
        """AAAAMMDD-<receta>-NN: fecha de inicio, receta y correlativo del día para esa receta."""
        base = f"{timezone.localtime(self.creado_en):%Y%m%d}-{self.receta.codigo if self.receta else 'SR'}-"
        usados = set(Lote.objects.filter(id_lote__startswith=base).values_list("id_lote", flat=True))
        n = 1
        while f"{base}{n:02d}" in usados:
            n += 1
        return f"{base}{n:02d}"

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
    # Código completo del batch: "<id_lote>-BXX-HHMM" (ver componer_codigo_batch). Los históricos anteriores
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
    captcha_tras_fallos = models.PositiveSmallIntegerField(
        "CAPTCHA tras intentos fallidos", default=2, validators=[MaxValueValidator(20)],
        help_text="Desde cuántos intentos fallidos (misma IP) se pide resolver un CAPTCHA. 0 = desactivado. "
                  "Debe ser menor que los intentos permitidos para que actúe antes del bloqueo.")
    rechazos_seguidos_alerta = models.PositiveSmallIntegerField(
        "rechazos seguidos para alerta crítica", default=3, validators=[MinValueValidator(2), MaxValueValidator(10)],
        help_text="Con esta cantidad de rechazos consecutivos el operador debe acusar recibo y indicar el motivo (2 a 10).")
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "configuración de seguridad"
        verbose_name_plural = "configuración de seguridad"

    def clean(self):
        if self.captcha_tras_fallos and self.max_intentos_login and self.captcha_tras_fallos >= self.max_intentos_login:
            raise ValidationError({"captcha_tras_fallos": "Debe ser menor que los intentos permitidos (o 0 para desactivarlo)."})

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
    desbloqueado_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                         on_delete=models.SET_NULL, related_name="+")
    desbloqueado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "notificación de bloqueo"
        verbose_name_plural = "notificaciones de bloqueo"
        permissions = [("desbloquear_usuario", "Puede desbloquear a un usuario bloqueado por intentos fallidos")]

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


class CapturaInspeccion(models.Model):
    """Foto del alambrón elegida por el dispositivo (Jetson) de la ráfaga del batch. Va en una tabla aparte para que las
    consultas de inspecciones no carguen la imagen. El servidor la recodifica a JPEG (quita metadatos y cualquier contenido
    que no sea imagen) y guarda su huella SHA-256 para verificar que no se alteró."""
    inspeccion = models.OneToOneField(Inspeccion, on_delete=models.CASCADE, related_name="captura")
    imagen = models.BinaryField()
    ancho = models.PositiveIntegerField()
    alto = models.PositiveIntegerField()
    bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    creada_en = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        verbose_name = "captura de inspección"
        verbose_name_plural = "capturas de inspección"

    def __str__(self):
        return f"Captura de {self.inspeccion.id_batch} ({self.ancho}x{self.alto}, {self.bytes // 1024} KB)"


class SolicitudRestablecimiento(models.Model):
    """Recuperación de contraseña con aprobación humana (ISO/IEC 27001, control 5.17 «Información de autenticación»).
    El usuario la pide desde el login; un Supervisor o Administrador la aprueba y entrega en persona un código de un
    solo uso que vence en pocos minutos. Solo se guarda el hash del código, nunca el código."""
    PENDIENTE, APROBADA, RECHAZADA, USADA, VENCIDA = "PENDIENTE", "APROBADA", "RECHAZADA", "USADA", "VENCIDA"
    ESTADOS = [(PENDIENTE, "Pendiente"), (APROBADA, "Aprobada"), (RECHAZADA, "Rechazada"),
               (USADA, "Usada"), (VENCIDA, "Vencida")]

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="solicitudes_clave")
    creada_en = models.DateTimeField(default=timezone.now, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    estado = models.CharField(max_length=10, choices=ESTADOS, default=PENDIENTE, db_index=True)
    resuelta_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="+")
    resuelta_en = models.DateTimeField(null=True, blank=True)
    codigo_hash = models.CharField(max_length=64, blank=True)
    codigo_vence = models.DateTimeField(null=True, blank=True)
    intentos_codigo = models.PositiveSmallIntegerField(default=0)
    usada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-creada_en"]
        verbose_name = "solicitud de restablecimiento de contraseña"
        verbose_name_plural = "solicitudes de restablecimiento de contraseña"
        permissions = [("aprobar_restablecimiento", "Puede aprobar o rechazar solicitudes de restablecimiento de contraseña")]

    def __str__(self):
        return f"{self.usuario} · {self.get_estado_display()} ({self.creada_en:%d/%m %H:%M})"
