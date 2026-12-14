from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

PERMISOS = {
    "Operador": ["view_inspeccion", "view_alarma", "add_accionoperador", "view_accionoperador",
                 "view_turno", "add_turno", "change_turno", "add_acusealarma", "view_acusealarma",
                 "view_solicitudmantenimiento", "add_solicitudmantenimiento"],
    "Supervisor": ["view_inspeccion", "change_inspeccion", "view_alarma", "change_alarma",
                   "view_receta", "view_lote", "ver_historico_completo", "editar_observacion",
                   "add_accionoperador", "view_accionoperador",
                   "view_turno", "add_turno", "change_turno", "add_acusealarma", "view_acusealarma",
                   "view_solicitudmantenimiento", "add_solicitudmantenimiento", "change_solicitudmantenimiento",
                   # Habilitación rápida: el Supervisor de turno desbloquea sin esperar al Administrador
                   "view_notificacionbloqueo", "change_notificacionbloqueo", "desbloquear_usuario",
                   # Recuperación de contraseña con aprobación humana (ISO 27001, control 5.17)
                   "view_solicitudrestablecimiento", "aprobar_restablecimiento"],
    # Calidad: audita sin operar la línea. Solo lectura + histórico, informe, recetas y la observación del lote.
    "Calidad": ["view_inspeccion", "view_alarma", "view_receta", "view_lote", "ver_historico_completo",
                "editar_observacion", "view_accionoperador", "view_turno", "view_acusealarma"],
}


class Command(BaseCommand):
    help = "Crea/actualiza los grupos Operador, Supervisor, Calidad y Administrador con sus permisos (RBAC)."

    def handle(self, *args, **opts):
        for nombre, codigos in PERMISOS.items():
            g, _ = Group.objects.get_or_create(name=nombre)
            perms = Permission.objects.filter(content_type__app_label="trefilado", codename__in=codigos)
            if perms.count() != len(codigos):
                self.stderr.write(f"Faltan permisos para {nombre}: ¿ejecutaste migrate?")
            g.permissions.set(perms)
        admin, _ = Group.objects.get_or_create(name="Administrador")
        todos = Permission.objects.filter(content_type__app_label="trefilado") | Permission.objects.filter(
            content_type__app_label="auth", content_type__model__in=["user", "group"])
        admin.permissions.set(todos)
        self.stdout.write(self.style.SUCCESS("Roles listos: Operador, Supervisor, Calidad, Administrador"))
