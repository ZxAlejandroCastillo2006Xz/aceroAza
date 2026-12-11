import csv
import json
import logging
import math
import re
import unicodedata
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.signals import user_login_failed
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import captcha as captcha_mod
from . import informe as informe_mod
from .capturas import CapturaInvalida, procesar_captura
from .models import (AccionOperador, AcuseAlarma, Alarma, CapturaInspeccion, ConfiguracionSeguridad, Estado, Inspeccion, Lote, MotivoFalla,
                     NotificacionBloqueo, Receta, SolicitudMantenimiento, Turno, componer_codigo_batch, nombre_visible)
from .seguridad import api_permiso, autenticar_dispositivo, ip_cliente, registrar_evento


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
    cuerpo = _leer_cuerpo(request, settings.API_MAX_CUERPO)
    if cuerpo is None:
        return _error("Cuerpo demasiado grande", 413)
    try:
        datos = json.loads(cuerpo)
        if not isinstance(datos, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return _error("JSON inválido", 400)

    id_lote = str(datos.get("id_lote") or "").strip()
    sufijo_batch = str(datos.get("id_batch") or "").strip()
    meta = datos.get("datos_simulador_json", {})
    if not id_lote or not sufijo_batch:
        return _error("Faltan id_lote o id_batch", 400)
    id_batch = componer_codigo_batch(id_lote, sufijo_batch)      # "<lote>-BXX-HHMM" (código que habla)
    if id_batch is None:
        return _error("id_batch debe ser el número de batch de 2 dígitos (XX o BXX)", 400)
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
    captura = None
    if datos.get("captura_b64") not in (None, ""):
        try:
            captura = procesar_captura(datos["captura_b64"])          # se valida antes de tocar la base de datos
        except CapturaInvalida as e:
            return _error(str(e), 400)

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
                    "receta_id": receta.id, "receta_codigo": receta.codigo, "receta_nombre": receta.nombre,
                    "limite_min": receta.limite_min, "limite_max": receta.limite_max,
                    "angulo_ideal": receta.angulo_ideal,
                    "desvio_ideal": round(angulo - receta.angulo_ideal, 2) if receta.angulo_ideal is not None else None}
            turno = Turno.objects.filter(abierto=True).first()           # el batch queda ligado al operador de turno
            insp = Inspeccion.objects.create(
                lote=lote, id_batch=id_batch, angulo_medido=angulo, dispositivo=dispositivo,
                estado=estado, datos_simulador_json=meta, turno=turno, operador=turno.operador if turno else None)
            if captura:
                CapturaInspeccion.objects.create(inspeccion=insp, **captura)
            if estado != Estado.APROBADO:
                alarma = Alarma.objects.create(inspeccion=insp)
                transaction.on_commit(lambda: _notificar(alarma.pk))
    except DatabaseError:
        log.exception("Falla de persistencia al registrar inspección")
        return _error("Servicio no disponible", 503)
    return JsonResponse({"id": insp.id, "estado": estado, "id_batch": insp.id_batch, "captura": bool(captura)}, status=201)


def _leer_cuerpo(request, limite):
    """Lee el cuerpo con un límite propio. Solo esta API lo necesita (la imagen en base64 supera los 64 KB del
    resto del sitio), así que no se sube DATA_UPLOAD_MAX_MEMORY_SIZE para todos. None si excede el límite."""
    try:
        largo = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return None
    if largo > limite:
        return None
    datos = request.read(limite + 1)
    return None if len(datos) > limite else datos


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
        "captura_url": f"/inspecciones/{i.id}/captura.jpg" if getattr(i, "tiene_captura", False) else None,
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
        "puede_desbloquear": request.user.has_perm("trefilado.desbloquear_usuario"),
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
    qs = (Inspeccion.objects.select_related("lote").prefetch_related("acciones__operador")
          .annotate(tiene_captura=Exists(CapturaInspeccion.objects.filter(inspeccion=OuterRef("pk")))).order_by("-id"))[:20]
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


# ---------------------------------------------------------------- Notificaciones de bloqueo (Supervisor y Administrador)
@require_GET
@api_permiso("trefilado.view_notificacionbloqueo")
def api_notificaciones(request):
    qs = NotificacionBloqueo.objects.filter(leida=False)
    return JsonResponse({"pendientes": qs.count(), "notificaciones": [
        {"id": n.id, "usuario": n.usuario, "mensaje": n.mensaje, "fecha": timezone.localtime(n.fecha).isoformat()}
        for n in qs[:10]]})


@require_POST
@api_permiso("trefilado.desbloquear_usuario")
def desbloquear_usuario_api(request, notificacion_id):
    """Habilitación rápida: borra los intentos fallidos del usuario (django-axes) para que vuelva a entrar de inmediato.
    Queda auditado con el nombre de quien desbloqueó. Todos los avisos pendientes de ese usuario se cierran."""
    from axes.utils import reset
    n = NotificacionBloqueo.objects.filter(pk=notificacion_id).first()
    if n is None:
        return _error("Notificación inexistente", 404)
    if not n.usuario:
        return _error("El aviso no tiene un usuario asociado", 400)
    borrados = reset(username=n.usuario)
    for ip in NotificacionBloqueo.objects.filter(usuario=n.usuario, leida=False).values_list("ip", flat=True):
        captcha_mod.limpiar_ip(ip)
    captcha_mod.limpiar_ip(n.ip)
    ahora = timezone.now()
    NotificacionBloqueo.objects.filter(usuario=n.usuario, leida=False).update(
        leida=True, leida_por=request.user, leida_en=ahora, desbloqueado_por=request.user, desbloqueado_en=ahora)
    NotificacionBloqueo.objects.filter(pk=n.pk).update(desbloqueado_por=request.user, desbloqueado_en=ahora)
    registrar_evento("DESBLOQUEO", request.user.get_username(), ip_cliente(request),
                     f"Desbloqueó a «{n.usuario}» ({borrados} registro(s) de intentos borrados)")
    return JsonResponse({"usuario": n.usuario, "desbloqueado": True})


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


def _periodo_lado(get, prefijo, aviso):
    """Fechas de un lado de la comparación (?a_desde=&a_hasta=). Por defecto, los últimos 30 días."""
    hoy = timezone.localdate()
    try:
        hasta = date.fromisoformat(get.get(prefijo + "hasta", "")) if get.get(prefijo + "hasta") else hoy
        desde = date.fromisoformat(get.get(prefijo + "desde", "")) if get.get(prefijo + "desde") else hasta - timedelta(days=29)
    except ValueError:
        aviso.append(f"Fecha inválida en el trabajador {prefijo[0].upper()}: se usaron los últimos 30 días.")
        desde, hasta = hoy - timedelta(days=29), hoy
    if desde > hasta:
        desde, hasta = hasta, desde
        aviso.append(f"Las fechas del trabajador {prefijo[0].upper()} estaban invertidas: se intercambiaron.")
    return desde, hasta


def _armar_comparacion(request, auditar):
    """Lee el filtro (?a_op=&a_desde=&a_hasta=&b_op=&b_desde=&b_hasta=&receta=) y calcula la comparación.
    La usan la pantalla y la exportación CSV, así ambas muestran exactamente los mismos números."""
    g, avisos = request.GET, []
    lista = informe_mod.trabajadores()
    a_desde, a_hasta = _periodo_lado(g, "a_", avisos)
    b_desde, b_hasta = _periodo_lado(g, "b_", avisos)
    receta = Receta.objects.filter(pk=g["receta"]).first() if g.get("receta", "").isdigit() else None
    op_a = lista.filter(pk=g["a_op"]).first() if g.get("a_op", "").isdigit() else None
    op_b = lista.filter(pk=g["b_op"]).first() if g.get("b_op", "").isdigit() else None
    a = b = comp = None
    if op_a and op_b:
        a = informe_mod.resumen_trabajador(op_a, a_desde, a_hasta, receta)
        b = informe_mod.resumen_trabajador(op_b, b_desde, b_hasta, receta)
        comp = informe_mod.comparar_trabajadores(a, b)
        registrar_evento(auditar, request.user.get_username(), ip_cliente(request),
                         f"{op_a.username} {a_desde}..{a_hasta} vs {op_b.username} {b_desde}..{b_hasta}")
    elif "a_op" in g or "b_op" in g:
        avisos.append("Elige un trabajador en cada lado.")
    f = {"a_op": g.get("a_op", ""), "b_op": g.get("b_op", ""), "receta": g.get("receta", ""),
         "a_desde": a_desde.isoformat(), "a_hasta": a_hasta.isoformat(),
         "b_desde": b_desde.isoformat(), "b_hasta": b_hasta.isoformat()}
    return {"operadores": lista, "recetas": Receta.objects.all(), "receta_sel": receta, "avisos": avisos,
            "a": a, "b": b, "comp": comp, "min_batches": informe_mod.MIN_BATCHES, "f": f,
            "filtro_url": urlencode({k: v for k, v in f.items() if v}), "generado": timezone.localtime()}


@login_required
@permission_required("trefilado.ver_historico_completo", raise_exception=True)
@require_GET
def comparar_view(request):
    """Compara dos trabajadores, cada uno en su propio período (p. ej. Juan en oct-2019 vs. Pepe en jun-2026)."""
    return render(request, "trefilado/comparar.html", _armar_comparacion(request, "COMPARACION"))


def _num(valor):
    """Número con coma decimal para que Excel en español lo reconozca como número (no como texto o fecha)."""
    if valor is None:
        return ""
    return f"{valor:g}".replace(".", ",") if isinstance(valor, float) else str(valor)


@login_required
@permission_required("trefilado.ver_historico_completo", raise_exception=True)
@require_GET
def comparar_csv(request):
    """Exporta la comparación de trabajadores (indicadores, detalle por receta y acciones) para Excel."""
    ctx = _armar_comparacion(request, "EXPORTACION")
    a, b, comp = ctx["a"], ctx["b"], ctx["comp"]
    if comp is None:
        return redirect(f"{reverse('comparar')}?{ctx['filtro_url']}")
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    nombre = unicodedata.normalize("NFKD", f"comparacion_{a['nombre']}_vs_{b['nombre']}".replace(" ", "_"))
    nombre = nombre.encode("ascii", "ignore").decode()          # Muñoz -> Munoz (nombre de archivo seguro)
    resp["Content-Disposition"] = f'attachment; filename="{re.sub(r"[^A-Za-z0-9_.-]", "", nombre)}.csv"'
    resp.write("\ufeff")                                   # BOM: Excel reconoce UTF-8 (tildes y ñ)
    w = csv.writer(resp, delimiter=";")
    t = lambda *celdas: w.writerow([_celda_csv(c) for c in celdas])      # textos: protegidos contra fórmulas
    t("Comparación de trabajadores — Aceros AZA")
    t("Generado", f"{ctx['generado']:%d/%m/%Y %H:%M}", "por", request.user.get_full_name() or request.user.get_username())
    t("Trabajador A", a["nombre"], "período", f"{a['desde']:%d/%m/%Y} – {a['hasta']:%d/%m/%Y}")
    t("Trabajador B", b["nombre"], "período", f"{b['desde']:%d/%m/%Y} – {b['hasta']:%d/%m/%Y}")
    t("Receta", ctx["receta_sel"].nombre if ctx["receta_sel"] else "Todas")
    t("Conclusión", comp["conclusion"] or f"Datos insuficientes para concluir (mínimo {ctx['min_batches']} batches evaluados por lado).")
    for aviso in comp["avisos"]:
        t("Aviso", aviso)
    w.writerow([])
    t("Indicador", f"A · {a['nombre']}", f"B · {b['nombre']}", "Diferencia (B − A)", "Unidad", "Mejor")
    for fila in comp["tabla"]:
        dif = fila["dif"] or {}
        unidad = "pp" if fila["unidad"] == "%" else fila["unidad"]
        w.writerow([_celda_csv(fila["titulo"]), _num(fila["a"]), _num(fila["b"]), _num(dif.get("valor")),
                    _celda_csv(fila["unidad"] and unidad), {"A": "A", "B": "B"}.get(dif.get("mejor"), "")])
    w.writerow([])
    t("Detalle por receta")
    t("Trabajador", "Receta", "Batches", "Evaluados", "% éxito", "% error")
    for lado, r in (("A", a), ("B", b)):
        for x in r["recetas"]:
            w.writerow([_celda_csv(f"{lado} · {r['nombre']}"), _celda_csv(x["nombre"]), x["total"], x["evaluados"],
                        _num(x["tasa_exito"]), _num(x["tasa_error"])])
    w.writerow([])
    t("Actividad", f"A · {a['nombre']}", f"B · {b['nombre']}")
    for etiqueta, campo in (("Turnos", "turnos"), ("Días con producción", "dias_con_datos"),
                            ("Alarmas", "alarmas"), ("Alarmas acusadas", "acusadas")):
        w.writerow([_celda_csv(etiqueta), a[campo], b[campo]])
    for (texto, na), (_, nb) in zip(a["acciones"], b["acciones"]):
        w.writerow([_celda_csv(texto), na, nb])
    return resp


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
    qs = Inspeccion.objects.select_related("lote", "lote__receta", "operador")
    lote, estado = request.GET.get("lote", "").strip(), request.GET.get("estado", "")
    desde, hasta = request.GET.get("desde", ""), request.GET.get("hasta", "")
    operador, receta = request.GET.get("operador", ""), request.GET.get("receta", "")
    if lote:
        qs = qs.filter(lote__id_lote__icontains=lote)
    if estado in Estado.values:
        qs = qs.filter(estado=estado)
    if operador == "ninguno":
        qs = qs.filter(operador__isnull=True)          # batches que llegaron sin turno abierto
    elif operador.isdigit():
        qs = qs.filter(operador_id=int(operador))
    if receta.isdigit():
        qs = qs.filter(lote__receta_id=int(receta))
    for campo, valor in (("fecha_hora__date__gte", desde), ("fecha_hora__date__lte", hasta)):
        if valor:
            try:
                qs = qs.filter(**{campo: date.fromisoformat(valor)})
            except ValueError:
                qs = qs.none()          # fecha inválida: sin resultados, nunca error 500
    pagina = Paginator(qs, 25).get_page(request.GET.get("p"))
    f = {"lote": lote, "estado": estado, "desde": desde, "hasta": hasta, "operador": operador, "receta": receta}
    return render(request, "trefilado/historico.html", {
        "pagina": pagina, "estados": Estado.choices, "f": f,
        "operadores": informe_mod.trabajadores(), "recetas": Receta.objects.all(),
        "filtros_url": urlencode({k: v for k, v in f.items() if v})})   # para conservar el filtro al paginar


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
        "i": insp, "captura": CapturaInspeccion.objects.filter(inspeccion=insp).defer("imagen").first(), "puede_editar": puede_editar, "acciones": insp.acciones.select_related("operador")})


@login_required
@permission_required("trefilado.view_inspeccion", raise_exception=True)
@require_GET
def captura_view(request, pk):
    """Entrega la foto del batch solo a usuarios con sesión y permiso (no es un archivo público)."""
    c = get_object_or_404(CapturaInspeccion.objects.only("imagen", "sha256"), inspeccion_id=pk)
    resp = HttpResponse(bytes(c.imagen), content_type="image/jpeg")
    resp["Content-Disposition"] = f'inline; filename="captura_{pk}.jpg"'
    resp["ETag"] = f'"{c.sha256}"'
    return resp


# ---------------------------------------------------------------- Acerca de (versión y autoría)
@require_GET
def acerca_view(request):
    """Pública: no muestra datos de producción, solo la versión y el equipo desarrollador."""
    return render(request, "trefilado/acerca.html")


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


class LoginForm(AuthenticationForm):
    """Login con CAPTCHA condicional: se verifica ANTES de autenticar, así un script no puede seguir probando claves."""
    captcha = forms.CharField(label="Verificación", required=False, max_length=4,
                              widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}))

    def clean(self):
        if captcha_mod.requerido(self.request):
            if not captcha_mod.verificar(self.request, self.cleaned_data.get("captcha", "")):
                usuario = self.cleaned_data.get("username", "")
                registrar_evento("CAPTCHA_FALLIDO", usuario, ip_cliente(self.request))
                # Cuenta como intento fallido: django-axes lo suma y el bloqueo sigue funcionando igual.
                user_login_failed.send(sender=__name__, credentials={"username": usuario}, request=self.request)
                raise forms.ValidationError("Verificación incorrecta o vencida. Resuelve la suma nueva.", code="captcha")
        return super().clean()


class LoginConCookie(LoginView):
    """Inicio de sesión que usa una cookie funcional con la fecha de la última visita.

    - LECTURA:  al entrar, lee la cookie 'ultima_visita' del navegador.
    - CREACIÓN: al terminar el login, la renueva con la fecha y hora actuales (30 días).
    - USO:      la visita anterior se guarda en la sesión y base.html la muestra al usuario.
    Tras N intentos fallidos desde la misma IP pide un CAPTCHA (ver trefilado/captcha.py).
    """
    form_class = LoginForm

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        if captcha_mod.requerido(self.request):
            ctx["pregunta_captcha"] = captcha_mod.nuevo_desafio(self.request)   # una suma nueva en cada intento
        return ctx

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

