"""Recuperación de contraseña con aprobación humana (ISO/IEC 27001, control 5.17 «Información de autenticación»).

Flujo:
  1. El usuario pide el restablecimiento desde el login: usuario + CAPTCHA. La respuesta es siempre la misma,
     exista o no el usuario, para no revelar qué cuentas existen.
  2. Supervisores y Administradores reciben el aviso (menú y correo). Uno de ellos confirma la identidad de la persona
     y aprueba: el sistema muestra UNA vez un código de un solo uso que vence en 15 minutos y se entrega en persona.
     Un Supervisor no puede aprobar su propia solicitud ni la de un Administrador.
  3. El usuario ingresa usuario + código + clave nueva + CAPTCHA. Con 5 códigos errados la solicitud vence.
  4. Todo queda en la auditoría: CLAVE_SOLICITADA, CLAVE_APROBADA, CLAVE_RECHAZADA, CLAVE_RESTABLECIDA, CLAVE_CODIGO_FALLIDO.
"""
import hashlib
import hmac
import secrets
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import captcha as captcha_mod
from .models import SolicitudRestablecimiento as Solicitud
from .seguridad import _contar, ip_cliente, notificar_solicitud_clave, registrar_evento

VIGENCIA_CODIGO = timedelta(minutes=15)
MAX_INTENTOS_CODIGO = 5
MAX_SOLICITUDES_IP_HORA = 5
MAX_CODIGOS_IP_HORA = 10
_ALFABETO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"        # sin 0/O ni 1/I/L, para dictarlo sin confusiones
_CAPTCHA_SOLICITAR = "captcha_recuperar"
_CAPTCHA_CODIGO = "captcha_codigo"


def _normalizar(codigo):
    return "".join(c for c in str(codigo).upper() if c.isalnum())


def _hash_codigo(solicitud_id, codigo):
    return hmac.new(settings.SECRET_KEY.encode(), f"{solicitud_id}:{_normalizar(codigo)}".encode(),
                    hashlib.sha256).hexdigest()


def _nuevo_codigo():
    c = "".join(secrets.choice(_ALFABETO) for _ in range(8))
    return f"{c[:4]}-{c[4:]}"


def _es_administrador(usuario):
    return usuario.is_superuser or usuario.is_staff or usuario.groups.filter(name="Administrador").exists()


def _vencer_antiguas():
    Solicitud.objects.filter(estado=Solicitud.APROBADA, codigo_vence__lt=timezone.now()).update(estado=Solicitud.VENCIDA)


# ------------------------------------------------------------------ 1. el usuario pide el restablecimiento
class SolicitarForm(forms.Form):
    usuario = forms.CharField(label="Usuario", max_length=150,
                              widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}))
    captcha = forms.CharField(label="Verificación", max_length=4,
                              widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}))


@require_http_methods(["GET", "POST"])
def solicitar_view(request):
    form = SolicitarForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ip = ip_cliente(request)
        if not captcha_mod.verificar(request, form.cleaned_data["captcha"], _CAPTCHA_SOLICITAR):
            form.add_error("captcha", "Verificación incorrecta o vencida. Resuelve la suma nueva.")
        else:
            nombre = form.cleaned_data["usuario"].strip()
            if _contar(f"clave_sol:{ip or '?'}", 3600) > MAX_SOLICITUDES_IP_HORA:
                registrar_evento("CLAVE_LIMITE", nombre, ip, "Demasiadas solicitudes desde la misma IP")
            else:
                usuario = get_user_model().objects.filter(username__iexact=nombre, is_active=True).first()
                _vencer_antiguas()
                abierta = usuario and Solicitud.objects.filter(
                    usuario=usuario, estado__in=[Solicitud.PENDIENTE, Solicitud.APROBADA]).exists()
                if usuario and not abierta:
                    s = Solicitud.objects.create(usuario=usuario, ip=ip)
                    registrar_evento("CLAVE_SOLICITADA", usuario.get_username(), ip, f"Solicitud #{s.pk}")
                    notificar_solicitud_clave(s)
                elif not usuario:
                    registrar_evento("CLAVE_SOLICITADA", nombre, ip, "Usuario inexistente o inactivo (sin solicitud)")
            # Misma respuesta siempre: no revela si el usuario existe.
            return redirect("clave_enviada")
    return render(request, "registration/clave_solicitar.html",
                  {"form": form, "pregunta_captcha": captcha_mod.nuevo_desafio(request, _CAPTCHA_SOLICITAR)})


@require_GET
def enviada_view(request):
    return render(request, "registration/clave_enviada.html")


# ------------------------------------------------------------------ 2. Supervisor / Administrador aprueba
@login_required
@permission_required("trefilado.aprobar_restablecimiento", raise_exception=True)
@require_GET
def solicitudes_view(request):
    _vencer_antiguas()
    return render(request, "trefilado/clave_solicitudes.html", {
        "pendientes": Solicitud.objects.filter(estado=Solicitud.PENDIENTE).select_related("usuario"),
        "historial": Solicitud.objects.exclude(estado=Solicitud.PENDIENTE).select_related("usuario", "resuelta_por")[:20],
    })


def _puede_resolver(aprobador, solicitud):
    if solicitud.usuario_id == aprobador.pk:
        raise PermissionDenied("No puedes aprobar tu propia solicitud.")
    if _es_administrador(solicitud.usuario) and not _es_administrador(aprobador):
        raise PermissionDenied("La solicitud de un Administrador solo la aprueba otro Administrador.")


@login_required
@permission_required("trefilado.aprobar_restablecimiento", raise_exception=True)
@require_POST
def aprobar_view(request, pk):
    with transaction.atomic():
        s = get_object_or_404(Solicitud.objects.select_for_update().select_related("usuario"), pk=pk)
        _puede_resolver(request.user, s)
        if s.estado != Solicitud.PENDIENTE:
            messages.error(request, "Esa solicitud ya fue resuelta.")
            return redirect("clave_solicitudes")
        codigo = _nuevo_codigo()
        s.estado, s.resuelta_por, s.resuelta_en = Solicitud.APROBADA, request.user, timezone.now()
        s.codigo_hash, s.codigo_vence = _hash_codigo(s.pk, codigo), timezone.now() + VIGENCIA_CODIGO
        s.save()
    registrar_evento("CLAVE_APROBADA", request.user.get_username(), ip_cliente(request),
                     f"Aprobó la solicitud #{s.pk} de «{s.usuario.get_username()}»")
    # El código se muestra UNA sola vez (la página no se guarda en caché) y nunca se almacena en claro.
    return render(request, "trefilado/clave_codigo.html", {"s": s, "codigo": codigo,
                                                            "minutos": int(VIGENCIA_CODIGO.total_seconds() // 60)})


@login_required
@permission_required("trefilado.aprobar_restablecimiento", raise_exception=True)
@require_POST
def rechazar_view(request, pk):
    s = get_object_or_404(Solicitud.objects.select_related("usuario"), pk=pk)
    _puede_resolver(request.user, s)
    actualizadas = Solicitud.objects.filter(pk=pk, estado=Solicitud.PENDIENTE).update(
        estado=Solicitud.RECHAZADA, resuelta_por=request.user, resuelta_en=timezone.now())
    if actualizadas:
        registrar_evento("CLAVE_RECHAZADA", request.user.get_username(), ip_cliente(request),
                         f"Rechazó la solicitud #{s.pk} de «{s.usuario.get_username()}»")
        messages.success(request, f"Solicitud de «{s.usuario.get_username()}» rechazada.")
    return redirect("clave_solicitudes")


# ------------------------------------------------------------------ 3. el usuario usa el código
class CodigoForm(forms.Form):
    usuario = forms.CharField(label="Usuario", max_length=150, widget=forms.TextInput(attrs={"autocomplete": "username"}))
    codigo = forms.CharField(label="Código entregado por tu supervisor", max_length=12,
                             widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "placeholder": "XXXX-XXXX"}))
    clave1 = forms.CharField(label="Contraseña nueva", strip=False,
                             widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    clave2 = forms.CharField(label="Repite la contraseña nueva", strip=False,
                             widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    captcha = forms.CharField(label="Verificación", max_length=4,
                              widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}))

    def clean(self):
        datos = super().clean()
        if datos.get("clave1") and datos.get("clave1") != datos.get("clave2"):
            self.add_error("clave2", "Las contraseñas no coinciden.")
        return datos


GENERICO = "Usuario o código incorrecto, o el código ya venció. Pide uno nuevo a tu supervisor si es necesario."


@require_http_methods(["GET", "POST"])
def codigo_view(request):
    form = CodigoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ip = ip_cliente(request)
        d = form.cleaned_data
        if not captcha_mod.verificar(request, d["captcha"], _CAPTCHA_CODIGO):
            form.add_error("captcha", "Verificación incorrecta o vencida. Resuelve la suma nueva.")
        elif _contar(f"clave_cod:{ip or '?'}", 3600) > MAX_CODIGOS_IP_HORA:
            registrar_evento("CLAVE_LIMITE", d["usuario"], ip, "Demasiados intentos de código desde la misma IP")
            form.add_error(None, "Demasiados intentos desde este equipo. Espera una hora o habla con tu supervisor.")
        else:
            _vencer_antiguas()
            s = (Solicitud.objects.select_related("usuario")
                 .filter(usuario__username__iexact=d["usuario"].strip(), usuario__is_active=True,
                         estado=Solicitud.APROBADA).order_by("-resuelta_en").first())
            if s is None or not hmac.compare_digest(s.codigo_hash, _hash_codigo(s.pk, d["codigo"])):
                if s is not None:
                    s.intentos_codigo += 1
                    if s.intentos_codigo >= MAX_INTENTOS_CODIGO:
                        s.estado = Solicitud.VENCIDA
                    s.save(update_fields=["intentos_codigo", "estado"])
                registrar_evento("CLAVE_CODIGO_FALLIDO", d["usuario"], ip, "Código incorrecto o sin solicitud aprobada")
                form.add_error(None, GENERICO)
            else:
                try:
                    password_validation.validate_password(d["clave1"], s.usuario)
                except ValidationError as e:
                    form.add_error("clave1", e)
                else:
                    from axes.utils import reset
                    with transaction.atomic():
                        s.usuario.set_password(d["clave1"])   # cierra también sus sesiones abiertas
                        s.usuario.save(update_fields=["password"])
                        s.estado, s.usada_en = Solicitud.USADA, timezone.now()
                        s.save(update_fields=["estado", "usada_en"])
                    reset(username=s.usuario.get_username())   # si estaba bloqueado, queda habilitado
                    captcha_mod.limpiar(request)
                    registrar_evento("CLAVE_RESTABLECIDA", s.usuario.get_username(), ip,
                                     f"Solicitud #{s.pk}, aprobada por «{s.resuelta_por}»")
                    messages.success(request, "Contraseña actualizada. Ya puedes ingresar con tu clave nueva.")
                    return redirect("login")
    return render(request, "registration/clave_codigo.html",
                  {"form": form, "pregunta_captcha": captcha_mod.nuevo_desafio(request, _CAPTCHA_CODIGO)})
