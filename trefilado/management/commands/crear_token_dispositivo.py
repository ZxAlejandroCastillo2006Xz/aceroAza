from django.core.management.base import BaseCommand, CommandError

from trefilado.models import DispositivoToken
from trefilado.seguridad import generar_token, hash_token, registrar_evento


class Command(BaseCommand):
    help = "Crea un token de API para un dispositivo (cámara/simulador). Se muestra UNA sola vez."

    def add_arguments(self, p):
        p.add_argument("nombre")
        p.add_argument("--rotar", action="store_true", help="Reemplaza el token de un dispositivo existente")

    def handle(self, *a, **o):
        nombre = o["nombre"].strip()
        existente = DispositivoToken.objects.filter(nombre=nombre).first()
        if existente and not o["rotar"]:
            raise CommandError("Ya existe ese dispositivo. Use --rotar para generar un token nuevo.")
        token = generar_token()
        if existente:
            existente.token_hash, existente.activo = hash_token(token), True
            existente.save()
        else:
            DispositivoToken.objects.create(nombre=nombre, token_hash=hash_token(token))
        registrar_evento("TOKEN_CREADO", "consola", None, f"dispositivo={nombre}")
        self.stdout.write(self.style.SUCCESS(f"Token para «{nombre}» (guárdelo ahora; no se vuelve a mostrar):"))
        self.stdout.write(token)
