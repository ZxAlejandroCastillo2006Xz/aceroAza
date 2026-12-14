"""Usuarios y roles (RBAC): muestra qué puede hacer cada rol y qué usuario tiene cada rol.
Todo se calcula en vivo desde los grupos y permisos de la base de datos (no hay nada escrito a mano que pueda
quedar desactualizado): si el Administrador cambia un permiso, esta pantalla lo refleja al instante."""
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.models import Group
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

ROLES = [
    ("Operador", "Opera la línea de trefilado: ve cada batch, abre su turno, registra si adelanta o retrasa "
                 "la velocidad, acusa alarmas y pide mantenimiento."),
    ("Supervisor", "Jefe de turno: revisa la trazabilidad, compara el desempeño, gestiona el mantenimiento y "
                   "desbloquea a un operador para no detener la producción."),
    ("Calidad", "Audita sin operar la línea: consulta el histórico, el informe y las recetas, y anota "
                "observaciones en los lotes."),
    ("Administrador", "Encargado del sistema: crea recetas y lotes, gestiona usuarios y roles, y define la "
                      "configuración de seguridad."),
]

# Capacidad visible para el usuario -> permiso que la habilita (app.codename). Agrupadas por tema.
CAPACIDADES = [
    ("Operación", [
        ("Ver el dashboard e inspecciones", "trefilado.view_inspeccion"),
        ("Abrir y cerrar su turno", "trefilado.add_turno"),
        ("Registrar acción (adelantar / retrasar)", "trefilado.add_accionoperador"),
        ("Acusar recibo de alarmas", "trefilado.add_acusealarma"),
        ("Pedir mantenimiento", "trefilado.add_solicitudmantenimiento"),
    ]),
    ("Supervisión y reportes", [
        ("Histórico completo, informe y comparar trabajadores", "trefilado.ver_historico_completo"),
        ("Editar la observación de una inspección", "trefilado.editar_observacion"),
        ("Gestionar solicitudes de mantenimiento", "trefilado.change_solicitudmantenimiento"),
        ("Ver avisos de bloqueo", "trefilado.view_notificacionbloqueo"),
        ("Desbloquear a un usuario", "trefilado.desbloquear_usuario"),
        ("Aprobar restablecimiento de contraseña", "trefilado.aprobar_restablecimiento"),
    ]),
    ("Recetas", [
        ("Ver recetas", "trefilado.view_receta"),
        ("Crear y editar recetas", "trefilado.change_receta"),
        ("Crear lotes", "trefilado.add_lote"),
    ]),
    ("Administración y seguridad", [
        ("Gestionar usuarios y roles", "auth.change_user"),
        ("Configuración de seguridad (intentos, bloqueo, CAPTCHA)", "trefilado.change_configuracionseguridad"),
        ("Ver la auditoría", "trefilado.view_eventoauditoria"),
        ("Gestionar tokens de dispositivos", "trefilado.change_dispositivotoken"),
    ]),
]


def _permisos_del_grupo(grupo):
    return {f"{app}.{cod}" for app, cod in grupo.permissions.values_list("content_type__app_label", "codename")}


@login_required
@permission_required("auth.view_user", raise_exception=True)
@require_GET
def roles_view(request):
    grupos = {g.name: g for g in Group.objects.prefetch_related("permissions__content_type")}
    roles = []
    for nombre, descripcion in ROLES:
        g = grupos.get(nombre)
        roles.append({"nombre": nombre, "descripcion": descripcion, "existe": g is not None,
                      "permisos": _permisos_del_grupo(g) if g else set(),
                      "usuarios": g.user_set.filter(is_active=True).count() if g else 0})
    matriz = [{"tema": tema, "filas": [{"capacidad": texto, "codigo": codigo,
                                         "celdas": [codigo in r["permisos"] for r in roles]}
                                        for texto, codigo in filas]}
              for tema, filas in CAPACIDADES]
    orden = {nombre: i for i, (nombre, _) in enumerate(ROLES)}
    usuarios = sorted(get_user_model().objects.prefetch_related("groups"),     # por rol, como en la matriz
                      key=lambda u: (not u.is_active, min((orden.get(g.name, 99) for g in u.groups.all()), default=99),
                                     u.get_full_name() or u.username))
    return render(request, "trefilado/roles.html", {
        "roles": roles, "matriz": matriz, "usuarios": usuarios, "generado": timezone.localtime(),
        "faltantes": [r["nombre"] for r in roles if not r["existe"]]})
