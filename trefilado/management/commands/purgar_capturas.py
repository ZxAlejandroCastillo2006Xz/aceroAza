"""Mantención: borra las fotos antiguas para controlar el tamaño de la base. La inspección (ángulo, estado, operador,
receta evaluada) se conserva siempre; solo se elimina la imagen. Queda registrado en la auditoría."""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from trefilado.models import CapturaInspeccion
from trefilado.seguridad import registrar_evento


class Command(BaseCommand):
    help = "Elimina capturas de más de N días (por defecto 90). Use --simular para ver cuántas se borrarían."

    def add_arguments(self, p):
        p.add_argument("--dias", type=int, default=90)
        p.add_argument("--simular", action="store_true", help="solo informa, no borra")

    def handle(self, *a, **o):
        if o["dias"] < 7:
            raise CommandError("Por seguridad el mínimo es 7 días.")
        limite = timezone.now() - timedelta(days=o["dias"])
        qs = CapturaInspeccion.objects.filter(creada_en__lt=limite)
        n = qs.count()
        if o["simular"]:
            self.stdout.write(f"Se borrarían {n} captura(s) anteriores a {limite:%Y-%m-%d}.")
            return
        qs.delete()
        registrar_evento("PURGA_CAPTURAS", "sistema", None, f"{n} capturas anteriores a {limite:%Y-%m-%d}")
        self.stdout.write(self.style.SUCCESS(f"{n} captura(s) eliminadas (anteriores a {limite:%Y-%m-%d})."))
