"""Genera un histórico simulado (varios días, turnos y operadores) para demostrar el informe de gestión."""
import random
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from trefilado.models import AccionOperador, Alarma, Estado, Inspeccion, Lote, Receta


class Command(BaseCommand):
    help = "Crea inspecciones simuladas de los últimos N días con operadores y acciones (solo DEBUG)."

    def add_arguments(self, p):
        p.add_argument("--dias", type=int, default=14)
        p.add_argument("--por-dia", type=int, default=24)
        p.add_argument("--semilla", type=int, default=7)
        p.add_argument("--forzar", action="store_true")

    def handle(self, *a, **o):
        if not settings.DEBUG and not o["forzar"]:
            raise CommandError("Solo con DEBUG=1 (son datos simulados).")
        ops = list(User.objects.filter(username__in=("operador1", "operador2")).order_by("username"))
        if len(ops) < 2:
            raise CommandError("Faltan operador1/operador2: ejecuta primero crear_demo.")
        recetas = list(Receta.objects.all())
        if not recetas:
            raise CommandError("No hay recetas: ejecuta primero crear_demo.")
        rnd = random.Random(o["semilla"])  # nosec B311 - datos simulados reproducibles, no es criptografía
        lotes = list(Lote.objects.filter(receta__isnull=False))
        ahora = timezone.localtime()
        creadas = 0
        for d in range(o["dias"], 0, -1):
            base = (ahora - timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
            for n in range(o["por_dia"]):
                hora = rnd.randint(0, 23)
                momento = base + timedelta(hours=hora, minutes=rnd.randint(0, 59), seconds=rnd.randint(0, 59))
                lote = rnd.choice(lotes)
                r = lote.receta
                centro = (r.limite_min + r.limite_max) / 2
                # El ángulo deriva lentamente con los días y el turno de noche es algo peor: así el informe tiene qué mostrar.
                deriva = (o["dias"] - d) * 0.04
                ruido = rnd.gauss(0, (r.limite_max - r.limite_min) / 4.2 * (1.25 if (hora >= 22 or hora < 6) else 1.0))
                angulo = round(centro + deriva + ruido, 2)
                estado = Estado.APROBADO if r.limite_min <= angulo <= r.limite_max else Estado.RECHAZADO
                operador = ops[0] if 6 <= hora < 18 else ops[1]        # operador1 de día, operador2 de tarde/noche
                insp = Inspeccion.objects.create(
                    lote=lote, id_batch=f"{lote.id_lote}-{(creadas % 99) + 1:02d}", angulo_medido=angulo, estado=estado,
                    fecha_hora=momento, operador=operador, datos_simulador_json={"fps": 1660, "num_fotos": 130, "simulado": True})
                if estado == Estado.RECHAZADO:
                    Alarma.objects.create(inspeccion=insp, creada_en=momento)
                if rnd.random() < 0.7:
                    AccionOperador.objects.create(inspeccion=insp, operador=operador, fecha=momento + timedelta(minutes=2),
                                                  accion=rnd.choice(["ADELANTAR", "RETRASAR", "SIN_AJUSTE"]))
                creadas += 1
        self.stdout.write(self.style.SUCCESS(f"{creadas} inspecciones simuladas creadas."))
