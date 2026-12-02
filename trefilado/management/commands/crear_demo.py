from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management import call_command

from trefilado.models import DispositivoToken
from trefilado.seguridad import generar_token, hash_token
from django.core.management.base import BaseCommand, CommandError

from trefilado.models import Lote, Receta


class Command(BaseCommand):
    help = "Carga datos de demostración: roles, 4 usuarios (dos operadores), una receta y lotes (uno sin receta)."

    def add_arguments(self, p):
        p.add_argument("--password", default="Demo-AZA-2026!", help="Clave de los usuarios demo")
        p.add_argument("--forzar", action="store_true", help="Permitir fuera de DEBUG (no recomendado)")

    def handle(self, *a, **o):
        if not settings.DEBUG and not o["forzar"]:
            raise CommandError("crear_demo solo corre con DEBUG=1 (use --forzar bajo su responsabilidad).")
        call_command("crear_roles")
        for nombre, grupo, staff, nom, ape in (
                ("operador1", "Operador", False, "Carlos", "Muñoz"), ("operador2", "Operador", False, "Daniela", "Rojas"),
                ("supervisor", "Supervisor", True, "Marcela", "Soto"), ("calidad1", "Calidad", False, "Paula", "Vera"), ("admin_aza", "Administrador", True, "Andrés", "Pérez")):
            u, _ = User.objects.get_or_create(username=nombre, defaults={"is_staff": staff})
            if not u.first_name:                                   # no pisa nombres que ya hayan editado
                u.first_name, u.last_name = nom, ape
            u.is_staff = staff
            u.set_password(o["password"])
            u.save()
            u.groups.set([Group.objects.get(name=grupo)])
        r, _ = Receta.objects.get_or_create(nombre="Alambrón 5.5 mm SAE 1008", defaults=dict(
            espesor_mm="5.50", materialidad="SAE 1008", limite_min=10, limite_max=20))
        Lote.objects.get_or_create(id_lote="L-2026-001", defaults={"receta": r})
        Lote.objects.get_or_create(id_lote="L-2026-002", defaults={"receta": r})
        Lote.objects.get_or_create(id_lote="L-SIN-RECETA", defaults={"receta": None})
        token = generar_token()
        DispositivoToken.objects.update_or_create(nombre="simulador-demo", defaults={
            "token_hash": hash_token(token), "activo": True})
        self.stdout.write(self.style.SUCCESS(f"Token del simulador demo (úselo en API_TOKEN_SIMULADOR): {token}"))
        self.stdout.write(self.style.SUCCESS(
            f"Demo lista. Usuarios: operador1, operador2, supervisor, admin_aza (clave: {o['password']})"))
