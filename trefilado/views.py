import csv
import json
import logging
import math
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib import messages
from django.db.models import ProtectedError
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import ListView, CreateView, UpdateView, DeleteView

from .models import Receta

CAMPOS = ["nombre", "espesor_mm", "materialidad", "limite_min", "limite_max"]
from datetime import date, datetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import informe as informe_mod
from .models import (AccionOperador, AcuseAlarma, Alarma, ConfiguracionSeguridad, Estado, Inspeccion, Lote, MotivoFalla,
                     NotificacionBloqueo, SolicitudMantenimiento, Turno, componer_codigo_batch, nombre_visible)
from .seguridad import api_permiso, autenticar_dispositivo, ip_cliente, registrar_evento

CAMPOS = ["nombre", "espesor_mm", "materialidad", "limite_min", "limite_max"]
class RecetaList(PermissionRequiredMixin, ListView):
    permission_required = "trefilado.view_receta"
    model = Receta
    template_name = "trefilado/receta_list.html"


class RecetaCreate(PermissionRequiredMixin, CreateView):
    permission_required = "trefilado.add_receta"
    model = Receta
    fields = CAMPOS
    template_name = "trefilado/receta_form.html"
    success_url = reverse_lazy("receta_list")


class RecetaUpdate(PermissionRequiredMixin, UpdateView):
    permission_required = "trefilado.change_receta"
    model = Receta
    fields = CAMPOS
    template_name = "trefilado/receta_form.html"
    success_url = reverse_lazy("receta_list")


class RecetaDelete(PermissionRequiredMixin, DeleteView):
    permission_required = "trefilado.delete_receta"
    model = Receta
    template_name = "trefilado/receta_confirm_delete.html"
    success_url = reverse_lazy("receta_list")

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, "No se puede borrar: hay lotes que usan esta receta.")
            return redirect("receta_list")
log = logging.getLogger(__name__)
MAX_JSON_BYTES = 4096


def _error(mensaje, status):
    return JsonResponse({"error": mensaje}, status=status)


# ---------------------------------------------------------------- API de captura (CU01)
@csrf_exempt            # la API no usa cookies: se autentica con token (ver seguridad.py)
@require_POST           # cualquier otro método -> 405
def registrar_inspeccion_api(request):
    dispositivo, fallo = autenticar_dispositivo(request)
    if fallo == 429:
        return _error("Demasiadas solicitudes", 429)
    if dispositivo is None:
        return _error("No autorizado", 401)
    try:
        datos = json.loads(request.body)
        if not isinstance(datos, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return _error("JSON inválido", 400)

    id_lote = str(datos.get("id_lote") or "").strip()
    sufijo_batch = str(datos.get("id_batch") or "").strip()
    meta = datos.get("datos_simulador_json", {})
    if not id_lote or not sufijo_batch:
        return _error("Faltan id_lote o id_batch", 400)
    id_batch = componer_codigo_batch(id_lote, sufijo_batch)      # batch = lote + código extra "XX"
    if id_batch is None:
        return _error("id_batch debe ser el código extra de 2 dígitos del lote (XX)", 400)
    if isinstance(datos.get("angulo"), bool):
        return _error("angulo debe ser numérico", 400)
    try:
        angulo = float(datos.get("angulo"))
    except (TypeError, ValueError):
        return _error("angulo debe ser numérico", 400)
    if not math.isfinite(angulo) or not (settings.ANGULO_MIN <= angulo <= settings.ANGULO_MAX):
        return _error("angulo fuera del rango físico permitido", 400)
    if not isinstance(meta, dict) or len(json.dumps(meta)) > MAX_JSON_BYTES:
        return _error("datos_simulador_json inválido", 400)

    try:
        with transaction.atomic():
            lote = Lote.objects.select_related("receta").filter(id_lote=id_lote).first()
            if lote is None:
                return _error("Lote inexistente", 400)
            meta.pop("evaluacion", None)                 # clave reservada del servidor
            receta = lote.receta
            if receta is None:
                estado = Estado.SIN_RECETA
            else:
                dentro = receta.limite_min <= angulo <= receta.limite_max
                estado = Estado.APROBADO if dentro else Estado.RECHAZADO
                meta["evaluacion"] = {
                    "receta_id": receta.id, "receta_nombre": receta.nombre,
                    "limite_min": receta.limite_min, "limite_max": receta.limite_max}
            turno = Turno.objects.filter(abierto=True).first()           # el batch queda ligado al operador de turno
            insp = Inspeccion.objects.create(
                lote=lote, id_batch=id_batch, angulo_medido=angulo, dispositivo=dispositivo,
                estado=estado, datos_simulador_json=meta, turno=turno, operador=turno.operador if turno else None)
            if estado != Estado.APROBADO:
                alarma = Alarma.objects.create(inspeccion=insp)
                transaction.on_commit(lambda: _notificar(alarma.pk))
    except DatabaseError:
        log.exception("Falla de persistencia al registrar inspección")
        return _error("Servicio no disponible", 503)
    return JsonResponse({"id": insp.id, "estado": estado}, status=201)


def _notificar(alarma_id):
    if not settings.ALERT_EMAILS:
        return
    try:
        a = Alarma.objects.select_related("inspeccion__lote").get(pk=alarma_id)
        send_mail(
            f"[AZA] Alerta: {a.inspeccion.estado} en lote {a.inspeccion.lote.id_lote}",
            f"Batch {a.inspeccion.id_batch}, ángulo {a.inspeccion.angulo_medido}°, estado {a.inspeccion.estado}.",
            None, settings.ALERT_EMAILS, fail_silently=True)
    except Exception:           # una falla de correo no debe afectar el registro
        log.exception("No se pudo enviar la notificación")


# ---------------------------------------------------------------- Dashboard (CU04)
def _serializar(i):
    return {
        "id": i.id, "id_lote": i.lote.id_lote, "id_batch": i.id_batch,
        "angulo": i.angulo_medido, "estado": i.estado,
        "fecha_hora": timezone.localtime(i.fecha_hora).isoformat(),
        "receta": i.receta_evaluada,
        "accion": _serializar_accion(i),
    }


def _serializar_accion(i):
    a = next(iter(i.acciones.all()), None)          # la más reciente (orden -fecha); usa prefetch si existe
    if a is None:
        return None
    return {"accion": a.accion, "texto": a.get_accion_display(), "operador": nombre_visible(a.operador),
            "comentario": a.comentario}


@login_required
@permission_required("trefilado.view_inspeccion", raise_exception=True)
def dashboard_view(request):
    return render(request, "trefilado/dashboard.html", {
        "puede_atender": request.user.has_perm("trefilado.change_alarma"),
        "puede_accionar": request.user.has_perm("trefilado.add_accionoperador"),
        "ve_notificaciones": request.user.has_perm("trefilado.view_notificacionbloqueo"),
        "acciones": AccionOperador.Accion.choices,
        "puede_acusar": request.user.has_perm("trefilado.add_acusealarma"),
        "motivos": MotivoFalla.objects.filter(activo=True)})


@require_GET
@api_permiso("trefilado.view_inspeccion")
def api_historico(request):
    pendientes = Alarma.objects.filter(estado=Alarma.EstadoAlarma.PENDIENTE).count()
    ultimo = Inspeccion.objects.order_by("-id").values_list("id", flat=True).first() or 0
    ultima_accion = ((AccionOperador.objects.order_by("-id").values_list("id", flat=True).first() or 0)
                     + (AcuseAlarma.objects.order_by("-id").values_list("id", flat=True).first() or 0))   # cambia con cada acción o acuse
    # Reducción de carga: si el cliente ya tiene lo último, no se vuelve a consultar.
    try:
        desde_id, pend = int(request.GET["desde_id"]), int(request.GET["pend"])
        acc = int(request.GET.get("acc", ultima_accion))      # opcional: clientes antiguos no lo envían
        if desde_id == ultimo and pend == pendientes and acc == ultima_accion:
            return HttpResponse(status=204)
    except (KeyError, ValueError):
        pass
    qs = Inspeccion.objects.select_related("lote").prefetch_related("acciones__operador").order_by("-id")[:20]
    alarmas = Alarma.objects.filter(estado=Alarma.EstadoAlarma.PENDIENTE).select_related(
        "inspeccion__lote", "acuse__motivo", "acuse__operador").order_by("-creada_en")[:10]
    turno = Turno.objects.filter(abierto=True).select_related("operador").first()
    return JsonResponse({
        "racha": _racha_rechazos(),
        "turno": {"operador": nombre_visible(turno.operador), "inicio": timezone.localtime(turno.inicio).strftime("%d/%m %H:%M")} if turno else None,
        "inspecciones": [_serializar(i) for i in qs],
        "ultimo_id": ultimo,
        "ultima_accion_id": ultima_accion,
        "alarmas_pendientes": pendientes,
        "alarmas": [{"id": a.id, "id_lote": a.inspeccion.lote.id_lote, "id_batch": a.inspeccion.id_batch,
                     "angulo": a.inspeccion.angulo_medido, "estado": a.inspeccion.estado, "acuse": _serializar_acuse(a)}
                    for a in alarmas],
    })


def _serializar_acuse(alarma):
    ac = getattr(alarma, "acuse", None)
    if ac is None:
        return None
    return {"operador": nombre_visible(ac.operador), "motivo": ac.motivo.nombre,
            "linea_detenida": ac.linea_detenida, "velocidad_modificada": ac.velocidad_modificada}


def _racha_rechazos():
    """Rechazos consecutivos más recientes. Si alcanzan el umbral configurado, el operador debe acusar recibo."""
    umbral = ConfiguracionSeguridad.obtener().rechazos_seguidos_alerta
    racha, ultima = 0, None
    for i in Inspeccion.objects.order_by("-id").select_related("alarma__acuse")[:50]:
        if i.estado != Estado.RECHAZADO:
            break
        racha += 1
        if ultima is None:
            ultima = i
    if racha < umbral:
        return None
    alarma = getattr(ultima, "alarma", None)
    return {"seguidos": racha, "umbral": umbral, "alarma_id": alarma.id if alarma else None,
            "acusada": bool(alarma and hasattr(alarma, "acuse"))}


# ---------------------------------------------------------------- Alertas (CU08)
@require_POST
@api_permiso("trefilado.change_alarma")
def atender_alarma_api(request, alarma_id):
    try:
        comentario = (json.loads(request.body or b"{}").get("comentario") or "").strip()[:500]
    except (ValueError, AttributeError):
        return _error("JSON inválido", 400)
    try:
        with transaction.atomic():
            alarma = Alarma.objects.select_for_update().filter(pk=alarma_id).first()
            if alarma is None:
                return _error("Alarma inexistente", 404)
            if alarma.estado == Alarma.EstadoAlarma.ATENDIDA:
                return _error("La alarma ya fue atendida", 409)
            alarma.estado = Alarma.EstadoAlarma.ATENDIDA
            alarma.atendida_por = request.user
            alarma.atendida_en = timezone.now()
            alarma.comentario = comentario
            alarma.save()
    except DatabaseError:
        log.exception("Falla al atender alarma")
        return _error("Servicio no disponible", 503)
    registrar_evento("ALARMA_ATENDIDA", request.user.get_username(), ip_cliente(request), f"alarma={alarma.id}")
    return JsonResponse({"id": alarma.id, "estado": alarma.estado})


# ---------------------------------------------------------------- Acuse de recibo de alarmas
@require_POST
@api_permiso("trefilado.add_acusealarma")
def acusar_alarma_api(request, alarma_id):
    """El operador confirma que vio la alarma, elige el motivo de la lista y documenta su acción correctiva."""
    try:
        datos = json.loads(request.body or b"{}")
        if not isinstance(datos, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return _error("JSON inválido", 400)
    motivo = MotivoFalla.objects.filter(pk=datos.get("motivo_id") if isinstance(datos.get("motivo_id"), int) else None,
                                        activo=True).first()
    if motivo is None:
        return _error("Debes elegir un motivo de la lista", 400)
    try:
        with transaction.atomic():
            alarma = Alarma.objects.select_for_update().filter(pk=alarma_id).first()
            if alarma is None:
                return _error("Alarma inexistente", 404)
            if AcuseAlarma.objects.filter(alarma=alarma).exists():
                return _error("La alarma ya fue acusada", 409)
            ac = AcuseAlarma.objects.create(
                alarma=alarma, operador=request.user, motivo=motivo,
                linea_detenida=datos.get("linea_detenida") is True,
                velocidad_modificada=datos.get("velocidad_modificada") is True,
                comentario=str(datos.get("comentario") or "").strip()[:300])
    except DatabaseError:
        log.exception("Falla al acusar alarma")
        return _error("Servicio no disponible", 503)
    registrar_evento("ALARMA_ACUSADA", request.user.get_username(), ip_cliente(request),
                     f"alarma={alarma_id} motivo={motivo.nombre}")
    return JsonResponse({"id": ac.id, "motivo": motivo.nombre}, status=201)


# ---------------------------------------------------------------- Turnos y bitácora de entrega
def _exigir(request, permiso):
    if not request.user.has_perm(permiso):
        raise PermissionDenied


@login_required
@permission_required("trefilado.view_turno", raise_exception=True)
def turno_view(request):
    if request.method == "POST":
        accion = request.POST.get("accion")
        if accion == "abrir":
            _exigir(request, "trefilado.add_turno")
            try:
                with transaction.atomic():
                    t = Turno.objects.create(operador=request.user)
                registrar_evento("TURNO_ABIERTO", request.user.get_username(), ip_cliente(request), f"turno={t.id}")
                messages.success(request, "Turno abierto: los batches que lleguen quedan a tu nombre.")
            except IntegrityError:
                actual = Turno.objects.filter(abierto=True).select_related("operador").first()
                messages.error(request, "Ya hay un turno abierto" + (f" de {nombre_visible(actual.operador)}." if actual else "."))
        elif accion == "cerrar":
            _exigir(request, "trefilado.change_turno")
            bitacora = (request.POST.get("bitacora") or "").strip()[:1000]
            t = Turno.objects.filter(abierto=True, pk=request.POST.get("turno_id") or 0).first()
            if t is None:
                messages.error(request, "No hay un turno abierto que cerrar.")
            elif t.operador_id != request.user.id and not request.user.has_perm("trefilado.ver_historico_completo"):
                raise PermissionDenied                       # solo el dueño (o un supervisor) cierra un turno
            elif not bitacora:
                messages.error(request, "Escribe la entrega de turno (novedades para el siguiente operador).")
            else:
                t.abierto, t.fin, t.bitacora, t.cerrado_por = False, timezone.now(), bitacora, request.user
                t.save(update_fields=["abierto", "fin", "bitacora", "cerrado_por"])
                registrar_evento("TURNO_CERRADO", request.user.get_username(), ip_cliente(request), f"turno={t.id}")
                messages.success(request, "Turno cerrado y entrega registrada.")
        return redirect("turno")
    abierto = Turno.objects.filter(abierto=True).select_related("operador").first()
    historial = (Turno.objects.select_related("operador")
                 .annotate(batches=Count("inspecciones"),
                           rechazos=Count("inspecciones", filter=Q(inspecciones__estado=Estado.RECHAZADO)))[:10])
    anterior = Turno.objects.filter(abierto=False).exclude(bitacora="").select_related("operador").order_by("-fin").first()
    return render(request, "trefilado/turno.html", {
        "abierto": abierto, "historial": historial, "anterior": anterior,
        "puede_abrir": request.user.has_perm("trefilado.add_turno"),
        "puede_cerrar": abierto is not None and request.user.has_perm("trefilado.change_turno") and (
            abierto.operador_id == request.user.id or request.user.has_perm("trefilado.ver_historico_completo"))})


# ---------------------------------------------------------------- Mantenimiento
@login_required
@permission_required("trefilado.view_solicitudmantenimiento", raise_exception=True)
def mantenimiento_view(request):
    S = SolicitudMantenimiento
    if request.method == "POST":
        accion = request.POST.get("accion")
        if accion == "crear":
            _exigir(request, "trefilado.add_solicitudmantenimiento")
            tipo = request.POST.get("tipo")
            if tipo not in S.Tipo.values:
                messages.error(request, "Elige el tipo de problema.")
            else:
                sol = S.objects.create(tipo=tipo, descripcion=(request.POST.get("descripcion") or "").strip()[:300],
                                       creada_por=request.user, turno=Turno.objects.filter(abierto=True).first())
                registrar_evento("MANTENCION_SOLICITADA", request.user.get_username(), ip_cliente(request), f"solicitud={sol.id} {tipo}")
                messages.success(request, "Solicitud enviada al equipo de mantención.")
        elif accion == "estado":
            _exigir(request, "trefilado.change_solicitudmantenimiento")
            nuevo = request.POST.get("estado")
            sol = S.objects.filter(pk=request.POST.get("id") or 0).first()
            if sol is None or nuevo not in (S.EstadoSolicitud.EN_PROCESO, S.EstadoSolicitud.CERRADA):
                messages.error(request, "Solicitud o estado inválido.")
            else:
                sol.estado = nuevo
                sol.resuelta_por, sol.resuelta_en = (request.user, timezone.now()) if nuevo == S.EstadoSolicitud.CERRADA else (None, None)
                sol.save(update_fields=["estado", "resuelta_por", "resuelta_en"])
                registrar_evento("MANTENCION_ESTADO", request.user.get_username(), ip_cliente(request), f"solicitud={sol.id} {nuevo}")
                messages.success(request, "Solicitud actualizada.")
        return redirect("mantenimiento")
    return render(request, "trefilado/mantenimiento.html", {
        "solicitudes": S.objects.select_related("creada_por", "resuelta_por")[:50],
        "tipos": S.Tipo.choices,
        "puede_crear": request.user.has_perm("trefilado.add_solicitudmantenimiento"),
        "puede_gestionar": request.user.has_perm("trefilado.change_solicitudmantenimiento")})


# ---------------------------------------------------------------- Interacción del operador
@require_POST
@api_permiso("trefilado.add_accionoperador")
def registrar_accion_api(request, inspeccion_id):
    """El operador registra qué hizo con el siguiente batch tras ver el resultado de una inspección."""
    try:
        datos = json.loads(request.body or b"{}")
        if not isinstance(datos, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return _error("JSON inválido", 400)
    accion = str(datos.get("accion") or "")
    if accion not in AccionOperador.Accion.values:
        return _error("Acción inválida", 400)
    comentario = str(datos.get("comentario") or "").strip()[:300]
    try:
        with transaction.atomic():
            insp = Inspeccion.objects.select_for_update().filter(pk=inspeccion_id).first()
            if insp is None:
                return _error("Inspección inexistente", 404)
            a = AccionOperador.objects.create(inspeccion=insp, operador=request.user,
                                              accion=accion, comentario=comentario)
            if insp.operador_id is None:
                insp.operador = request.user
                insp.save(update_fields=["operador"])
    except DatabaseError:
        log.exception("Falla al registrar acción del operador")
        return _error("Servicio no disponible", 503)
    registrar_evento("ACCION_OPERADOR", request.user.get_username(), ip_cliente(request),
                     f"inspeccion={insp.id} accion={accion}")
    return JsonResponse({"id": a.id, "accion": a.accion}, status=201)


# ---------------------------------------------------------------- Notificaciones al administrador
@require_GET
@api_permiso("trefilado.view_notificacionbloqueo")
def api_notificaciones(request):
    qs = NotificacionBloqueo.objects.filter(leida=False)
    return JsonResponse({"pendientes": qs.count(), "notificaciones": [
        {"id": n.id, "mensaje": n.mensaje, "fecha": timezone.localtime(n.fecha).isoformat()}
        for n in qs[:10]]})


@require_POST
@api_permiso("trefilado.change_notificacionbloqueo")
def leer_notificacion_api(request, notificacion_id):
    actualizadas = NotificacionBloqueo.objects.filter(pk=notificacion_id, leida=False).update(
        leida=True, leida_por=request.user, leida_en=timezone.now())
    if not actualizadas and not NotificacionBloqueo.objects.filter(pk=notificacion_id).exists():
        return _error("Notificación inexistente", 404)
    return JsonResponse({"id": notificacion_id, "leida": True})


# ---------------------------------------------------------------- Histórico (CU02, CU09, CU10)
# ---------------------------------------------------------------- Informe de gestión
@login_required
@permission_required("trefilado.ver_historico_completo", raise_exception=True)
def informe_view(request):
    desde, hasta, aviso, seleccion = informe_mod.resolver_periodo(request.GET)
    return render(request, "trefilado/informe.html", {
        "i": informe_mod.construir_informe(desde, hasta), "aviso": aviso, "seleccion": seleccion,
        "umbral": informe_mod.UMBRAL_RECHAZO, "min_batches": informe_mod.MIN_BATCHES,
        "dias_proy": informe_mod.DIAS_PROYECCION, "min_dias": informe_mod.MIN_DIAS_PROYECCION,
        "f": {"desde": desde.isoformat(), "hasta": hasta.isoformat()}})


def _celda_csv(valor):
    """Evita la inyección de fórmulas al abrir el CSV en Excel."""
    texto = "" if valor is None else str(valor)
    return "'" + texto if texto[:1] in ("=", "+", "-", "@", "\t", "\r") else texto


@login_required
@permission_required("trefilado.ver_historico_completo", raise_exception=True)
@require_GET
def informe_csv(request):
    """Exporta las inspecciones del período (trazabilidad) para analizarlas fuera del sistema (RF15)."""
    desde, hasta, _, _ = informe_mod.resolver_periodo(request.GET)
    ini = informe_mod._limites_dia(desde)[0]
    fin = informe_mod._limites_dia(hasta)[1]
    qs = (Inspeccion.objects.filter(fecha_hora__gte=ini, fecha_hora__lt=fin)
          .select_related("lote", "lote__receta", "operador").order_by("fecha_hora")[:50000])
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="inspecciones_{desde}_{hasta}.csv"'
    resp.write("\ufeff")                                   # BOM: Excel reconoce UTF-8
    w = csv.writer(resp, delimiter=";")
    w.writerow(["fecha_hora", "lote", "receta", "codigo_batch", "angulo_grados", "estado", "operador", "observacion"])
    for i in qs:
        w.writerow([_celda_csv(c) for c in (
            timezone.localtime(i.fecha_hora).strftime("%Y-%m-%d %H:%M:%S"), i.lote.id_lote,
            i.lote.receta.nombre if i.lote.receta else "", i.id_batch, i.angulo_medido, i.estado,
            nombre_visible(i.operador), i.observacion)])
    registrar_evento("EXPORTACION", request.user.get_username(), ip_cliente(request), f"informe csv {desde}..{hasta}")
    return resp


@login_required
@permission_required("trefilado.ver_historico_completo", raise_exception=True)
def historico_view(request):
    qs = Inspeccion.objects.select_related("lote", "lote__receta")
    lote, estado = request.GET.get("lote", "").strip(), request.GET.get("estado", "")
    desde, hasta = request.GET.get("desde", ""), request.GET.get("hasta", "")
    if lote:
        qs = qs.filter(lote__id_lote__icontains=lote)
    if estado in Estado.values:
        qs = qs.filter(estado=estado)
    for campo, valor in (("fecha_hora__date__gte", desde), ("fecha_hora__date__lte", hasta)):
        if valor:
            try:
                qs = qs.filter(**{campo: date.fromisoformat(valor)})
            except ValueError:
                qs = qs.none()          # fecha inválida: sin resultados, nunca error 500
    pagina = Paginator(qs, 25).get_page(request.GET.get("p"))
    return render(request, "trefilado/historico.html", {
        "pagina": pagina, "estados": Estado.choices,
        "f": {"lote": lote, "estado": estado, "desde": desde, "hasta": hasta}})


@login_required
@permission_required("trefilado.ver_historico_completo", raise_exception=True)
@require_http_methods(["GET", "POST"])
def inspeccion_detalle(request, pk):
    insp = get_object_or_404(Inspeccion.objects.select_related("lote", "lote__receta"), pk=pk)
    puede_editar = request.user.has_perm("trefilado.editar_observacion")
    if request.method == "POST":
        if not puede_editar:
            return HttpResponse("Sin permiso", status=403)
        insp.observacion = request.POST.get("observacion", "").strip()[:2000]
        insp.save(update_fields=["observacion"])
        return redirect("inspeccion_detalle", pk=insp.pk)
    return render(request, "trefilado/detalle.html", {
        "i": insp, "puede_editar": puede_editar, "acciones": insp.acciones.select_related("operador")})


# ---------------------------------------------------------------- Salud del servicio
@require_GET
def salud(request):
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"estado": "error"}, status=503)
    return JsonResponse({"estado": "ok"})


# ---------------------------------------------------------------- Cookie funcional: última visita
COOKIE_VISITA = "ultima_visita"


def _leer_visita(valor):
    """Convierte el valor de la cookie a texto legible; si falta o fue alterada, devuelve None."""
    try:
        return datetime.strptime(valor, "%Y-%m-%dT%H:%M").strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return None


class LoginConCookie(LoginView):
    """Inicio de sesión que usa una cookie funcional con la fecha de la última visita.

    - LECTURA:  al entrar, lee la cookie 'ultima_visita' del navegador.
    - CREACIÓN: al terminar el login, la renueva con la fecha y hora actuales (30 días).
    - USO:      la visita anterior se guarda en la sesión y base.html la muestra al usuario.
    """

    def form_valid(self, form):
        anterior = _leer_visita(self.request.COOKIES.get(COOKIE_VISITA))
        respuesta = super().form_valid(form)
        if anterior:
            self.request.session["visita_anterior"] = anterior
        respuesta.set_cookie(
            COOKIE_VISITA, timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
            max_age=30 * 24 * 3600, httponly=True, samesite="Lax",
            secure=settings.SESSION_COOKIE_SECURE)
        return respuesta

