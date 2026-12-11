import json
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, override_settings

from django.core.cache import cache
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import (AccionOperador, AcuseAlarma, Alarma, ConfiguracionSeguridad, DispositivoToken, EventoAuditoria, Inspeccion, MotivoFalla,
                     Lote, NotificacionBloqueo, Receta, SolicitudMantenimiento, Turno)
from .seguridad import generar_token, hash_token

TOKEN = generar_token()
H = {"HTTP_AUTHORIZATION": "Bearer " + TOKEN}


@override_settings(SECURE_SSL_REDIRECT=False)
class Base(TestCase):
    def setUp(self):
        cache.clear()                       # los límites de tasa no deben arrastrarse entre pruebas

    def entrar(self, nombre):
        self.client.force_login(User.objects.get(username=nombre))

    @classmethod
    def setUpTestData(cls):
        call_command("crear_roles")
        cls.dispositivo = DispositivoToken.objects.create(nombre="cam-1", token_hash=hash_token(TOKEN))
        cls.receta = Receta.objects.create(nombre="R1", espesor_mm="5.5", materialidad="SAE", limite_min=10, limite_max=20)
        cls.lote = Lote.objects.create(id_lote="L1", receta=cls.receta)
        cls.lote_sin = Lote.objects.create(id_lote="L0", receta=None)
        for n, g, staff in (("op", "Operador", False), ("sup", "Supervisor", True), ("adm", "Administrador", True)):
            u = User.objects.create_user(n, password="x-Clave-123", is_staff=staff)
            u.groups.add(Group.objects.get(name=g))

    def post(self, cuerpo, headers=H, raw=False):
        data = cuerpo if raw else json.dumps(cuerpo)
        return self.client.post("/api/inspeccion/", data=data, content_type="application/json", **headers)

    def medicion(self, angulo=15, lote="L1", id_batch="01", **extra):
        d = {"id_lote": lote, "id_batch": id_batch, "angulo": angulo, "datos_simulador_json": {"fps": 1660, "num_fotos": 130}}
        d.update(extra)
        return self.post(d)


class ModelosTests(Base):                                       # PU-01 a PU-06
    def test_pu01_receta_valida(self):
        self.assertTrue(Receta.objects.filter(nombre="R1").exists())

    def test_pu02_receta_duplicada(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Receta.objects.create(nombre="R1", espesor_mm="1", materialidad="x", limite_min=1, limite_max=2)

    def test_pu03_lote_duplicado(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Lote.objects.create(id_lote="L1")

    def test_pu04_protect(self):
        with self.assertRaises(ProtectedError):
            self.receta.delete()

    def test_pu05_json_se_conserva(self):
        i = Inspeccion.objects.create(lote=self.lote, id_batch="b", angulo_medido=1, estado="APROBADO",
                                      datos_simulador_json={"fps": 30, "temperatura_c": 23.4})
        i.refresh_from_db()
        self.assertEqual(i.datos_simulador_json, {"fps": 30, "temperatura_c": 23.4})

    def test_pu06_operador_y_observacion_opcionales(self):
        i = Inspeccion.objects.create(lote=self.lote, id_batch="b", angulo_medido=1, estado="APROBADO")
        self.assertIsNone(i.operador)
        self.assertEqual(i.observacion, "")

    def test_limites_invertidos_rechazados_por_la_bd(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Receta.objects.create(nombre="mala", espesor_mm="1", materialidad="x", limite_min=20, limite_max=10)


class ApiTests(Base):                                           # PI-01 a PI-17
    def test_pi01_aprobado(self):
        r = self.medicion(15)
        self.assertEqual((r.status_code, r.json()["estado"]), (201, "APROBADO"))
        self.assertEqual(Inspeccion.objects.count(), 1)
        self.assertFalse(Alarma.objects.exists())

    def test_pi02_pi03_rechazado_genera_alarma(self):
        for ang in (9, 21):
            self.assertEqual(self.medicion(ang).json()["estado"], "RECHAZADO")
        self.assertEqual(Alarma.objects.filter(estado="PENDIENTE").count(), 2)

    def test_pi04_bordes_inclusivos(self):
        self.assertEqual(self.medicion(10).json()["estado"], "APROBADO")
        self.assertEqual(self.medicion(20).json()["estado"], "APROBADO")

    def test_pi05_lote_inexistente(self):
        self.assertEqual(self.medicion(15, lote="NO").status_code, 400)
        self.assertEqual(Inspeccion.objects.count(), 0)

    def test_pi06_json_invalido(self):
        self.assertEqual(self.post("esto no es json", raw=True).status_code, 400)
        self.assertEqual(self.post("[1,2]", raw=True).status_code, 400)

    def test_pi06b_campo_faltante(self):
        self.assertEqual(self.post({"id_lote": "L1", "id_batch": "b"}).status_code, 400)
        self.assertEqual(self.post({"id_batch": "b", "angulo": 1}).status_code, 400)
        self.assertEqual(Inspeccion.objects.count(), 0)

    def test_pi10_metodo_no_permitido(self):
        self.assertEqual(self.client.get("/api/inspeccion/", **H).status_code, 405)

    def test_pi11_sin_token_o_token_malo(self):
        self.assertEqual(self.post({"id_lote": "L1"}, headers={}).status_code, 401)
        self.assertEqual(self.post({"id_lote": "L1"}, headers={"HTTP_AUTHORIZATION": "Bearer mal"}).status_code, 401)
        self.assertEqual(Inspeccion.objects.count(), 0)

    def test_pi11_token_vacio_o_sin_prefijo_rechazado(self):
        self.assertEqual(self.post({"id_lote": "L1"}, headers={"HTTP_AUTHORIZATION": "Bearer "}).status_code, 401)
        self.assertEqual(self.post({"id_lote": "L1"}, headers={"HTTP_AUTHORIZATION": TOKEN}).status_code, 401)

    def test_pi13_angulo_invalido_da_400_nunca_500(self):
        for malo in ("abc", None, "NaN", "Infinity", 99999, -5, True, [1], {"a": 1}):
            with self.subTest(angulo=malo):
                self.assertEqual(self.medicion(malo).status_code, 400)
        self.assertEqual(Inspeccion.objects.count(), 0)

    def test_pi13_angulo_numero_como_texto_se_acepta(self):
        self.assertEqual(self.medicion("15.5").status_code, 201)

    def test_pi13_json_con_nan_literal(self):
        r = self.post('{"id_lote":"L1","id_batch":"b","angulo":NaN}', raw=True)
        self.assertEqual(r.status_code, 400)

    def test_json_demasiado_grande(self):
        self.assertEqual(self.medicion(15, datos_simulador_json={"x": "a" * 5000}).status_code, 400)

    def test_pi14_sin_receta(self):
        r = self.medicion(15, lote="L0")
        self.assertEqual((r.status_code, r.json()["estado"]), (201, "SIN_RECETA"))
        self.assertEqual(Alarma.objects.count(), 1)

    def test_pi15_falla_de_persistencia_da_503(self):
        with mock.patch.object(Inspeccion.objects, "create", side_effect=OperationalError("bd caída")):
            r = self.medicion(15)
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("bd caída", r.content.decode())          # no se filtran detalles internos
        self.assertEqual(Inspeccion.objects.count(), 0)

    def test_instantanea_de_receta_sobrevive_a_cambios(self):       # trazabilidad extendida
        self.medicion(15)
        self.receta.limite_max = 12
        self.receta.save()
        i = Inspeccion.objects.get()
        self.assertEqual(i.receta_evaluada["limite_max"], 20)
        self.assertEqual(i.estado, "APROBADO")

    def test_cliente_no_puede_falsear_la_evaluacion(self):
        self.medicion(15, datos_simulador_json={"evaluacion": {"limite_max": 999}})
        self.assertEqual(Inspeccion.objects.get().receta_evaluada["limite_max"], 20)


class HistoricoYRolesTests(Base):                               # PI-07, PI-08, PI-12, PS-xx
    def test_pi08_historico_vacio(self):
        self.entrar("op")
        r = self.client.get("/api/historico/")
        self.assertEqual((r.status_code, r.json()["inspecciones"]), (200, []))

    def test_pi07_maximo_20_mas_reciente_primero(self):
        for k in range(25):
            self.medicion(15, id_batch=f"{k:02d}")
        self.entrar("op")
        d = self.client.get("/api/historico/").json()
        self.assertEqual(len(d["inspecciones"]), 20)
        self.assertTrue(d["inspecciones"][0]["id_batch"].startswith("L1-B24-"))
        self.assertEqual(d["inspecciones"][0]["receta"]["receta_nombre"], "R1")

    def test_polling_204_si_no_hay_cambios(self):
        self.medicion(15)
        self.entrar("op")
        d = self.client.get("/api/historico/").json()
        r = self.client.get(f"/api/historico/?desde_id={d['ultimo_id']}&pend={d['alarmas_pendientes']}")
        self.assertEqual(r.status_code, 204)

    def test_pi12_sin_sesion(self):
        self.assertEqual(self.client.get("/api/historico/").status_code, 401)
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertEqual(self.client.get("/historico/").status_code, 302)

    def test_pi09_admin_sin_sesion_redirige(self):
        self.assertEqual(self.client.get("/admin/").status_code, 302)

    def test_login_incorrecto(self):
        r = self.client.post("/login/", {"username": "op", "password": "mala"})
        self.assertContains(r, "incorrectos")

    def test_operador_ve_dashboard_pero_no_historico_ni_admin(self):         # PS-01
        self.entrar("op")
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/historico/").status_code, 403)
        self.assertNotEqual(self.client.get("/admin/").status_code, 200)

    def test_supervisor_ve_historico_y_filtra(self):
        self.medicion(15)
        self.medicion(30, id_batch="99")
        self.entrar("sup")
        self.assertContains(self.client.get("/historico/?estado=RECHAZADO"), "RECHAZADO")
        self.assertEqual(self.client.get("/historico/?desde=no-es-fecha").status_code, 200)   # nunca 500

    def test_supervisor_no_crea_recetas_admin_si(self):                       # PS-02 / PS-03
        self.entrar("sup")
        self.assertEqual(self.client.get("/admin/trefilado/receta/add/").status_code, 403)
        self.client.logout()
        self.entrar("adm")
        self.assertEqual(self.client.get("/admin/trefilado/receta/add/").status_code, 200)

    def test_atender_alarma_solo_supervisor(self):                            # PI-17
        self.medicion(30)
        a = Alarma.objects.get()
        url = f"/api/alarmas/{a.id}/atender/"
        self.entrar("op")
        self.assertEqual(self.client.post(url, "{}", content_type="application/json").status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.post(url, "{}", content_type="application/json").status_code, 401)
        self.entrar("sup")
        r = self.client.post(url, json.dumps({"comentario": "revisado"}), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        a.refresh_from_db()
        self.assertEqual((a.estado, a.atendida_por.username, a.comentario), ("ATENDIDA", "sup", "revisado"))
        self.assertIsNotNone(a.atendida_en)
        self.assertEqual(self.client.post(url, "{}", content_type="application/json").status_code, 409)

    def test_supervisor_edita_observacion_operador_no(self):
        self.medicion(15)
        i = Inspeccion.objects.get()
        self.entrar("sup")
        self.client.post(f"/inspecciones/{i.pk}/", {"observacion": "ok"})
        i.refresh_from_db()
        self.assertEqual(i.observacion, "ok")
        self.client.logout()
        self.entrar("op")
        self.assertEqual(self.client.post(f"/inspecciones/{i.pk}/", {"observacion": "hack"}).status_code, 403)

    def test_ps03b_xss_en_observacion_se_escapa(self):
        self.medicion(15)
        i = Inspeccion.objects.get()
        i.observacion = "<script>alert(1)</script>"
        i.save()
        self.entrar("sup")
        html = self.client.get(f"/inspecciones/{i.pk}/").content.decode()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_salud(self):
        self.assertEqual(self.client.get("/salud/").json(), {"estado": "ok"})


class SeguridadTests(Base):
    # ---------- tokens por dispositivo
    def test_el_token_no_se_guarda_en_claro(self):
        self.assertNotIn(TOKEN, str(list(DispositivoToken.objects.values())))
        self.assertEqual(len(self.dispositivo.token_hash), 64)

    def test_token_revocado_da_401(self):
        self.assertEqual(self.medicion(15).status_code, 201)
        DispositivoToken.objects.update(activo=False)
        self.assertEqual(self.medicion(15).status_code, 401)

    def test_la_inspeccion_queda_ligada_al_dispositivo(self):
        self.medicion(15)
        self.assertEqual(Inspeccion.objects.get().dispositivo, self.dispositivo)

    def test_comando_crea_token_y_rota(self):
        from io import StringIO
        out = StringIO()
        call_command("crear_token_dispositivo", "cam-2", stdout=out)
        token = out.getvalue().strip().splitlines()[-1]
        self.assertTrue(token.startswith("aza_"))
        self.assertTrue(DispositivoToken.objects.filter(token_hash=hash_token(token)).exists())
        with self.assertRaises(Exception):
            call_command("crear_token_dispositivo", "cam-2")           # sin --rotar no pisa el existente
        out2 = StringIO()
        call_command("crear_token_dispositivo", "cam-2", "--rotar", stdout=out2)
        self.assertFalse(DispositivoToken.objects.filter(token_hash=hash_token(token)).exists())

    # ---------- límites de tasa
    @override_settings(API_LIMITE_POR_MIN=3)
    def test_limite_de_tasa_por_dispositivo_429(self):
        codigos = [self.medicion(15, id_batch=f"{k:02d}").status_code for k in range(5)]
        self.assertEqual(codigos, [201, 201, 201, 429, 429])

    @override_settings(API_FALLOS_POR_MIN=3)
    def test_fuerza_bruta_de_token_bloquea_la_ip_429(self):
        for _ in range(3):
            self.assertEqual(self.post({"id_lote": "L1"}, headers={"HTTP_AUTHORIZATION": "Bearer " + "x" * 20}).status_code, 401)
        self.assertEqual(self.medicion(15).status_code, 429)           # incluso con token válido, mientras dure el bloqueo

    @override_settings(API_FALLOS_POR_MIN=3, API_LIMITE_POR_MIN=3)
    def test_los_limites_se_reinician_al_pasar_el_minuto(self):         # regresión: el bloqueo no debe ser eterno
        t0 = 1_000_000.0
        with mock.patch("trefilado.seguridad.time", mock.Mock(time=lambda: t0)):
            for _ in range(3):
                self.post({"id_lote": "L1"}, headers={"HTTP_AUTHORIZATION": "Bearer " + "x" * 20})
            self.assertEqual(self.medicion(15).status_code, 429)
        with mock.patch("trefilado.seguridad.time", mock.Mock(time=lambda: t0 + 61)):
            self.assertEqual(self.medicion(15).status_code, 201)

    @override_settings(API_LIMITE_POR_MIN=3)
    def test_un_dispositivo_normal_no_se_agota_con_el_tiempo(self):     # regresión del límite que nunca se vaciaba
        t0 = 2_000_000.0
        for minuto in range(6):
            with mock.patch("trefilado.seguridad.time", mock.Mock(time=lambda m=minuto: t0 + 60 * m)):
                for k in range(3):
                    self.assertEqual(self.medicion(15, id_batch=f"{minuto}{k}").status_code, 201)

    def test_cuerpo_demasiado_grande_se_rechaza(self):
        r = self.post("x" * (70 * 1024), raw=True)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Inspeccion.objects.count(), 0)

    # ---------- login: bloqueo y auditoría
    def test_bloqueo_tras_intentos_fallidos(self):
        for _ in range(5):
            self.client.post("/login/", {"username": "op", "password": "mala"})
        r = self.client.post("/login/", {"username": "op", "password": "x-Clave-123"})   # clave correcta, pero bloqueado
        self.assertEqual(r.status_code, 429)
        self.assertTrue(EventoAuditoria.objects.filter(evento="BLOQUEO").exists())

    def test_login_logout_y_fallos_quedan_auditados(self):
        self.client.post("/login/", {"username": "op", "password": "mala"})
        self.client.post("/login/", {"username": "op", "password": "x-Clave-123"})
        self.client.post("/logout/")
        eventos = set(EventoAuditoria.objects.values_list("evento", flat=True))
        self.assertTrue({"LOGIN_FALLIDO", "LOGIN", "LOGOUT"} <= eventos)

    def test_atender_alarma_queda_auditado(self):
        self.medicion(30)
        self.entrar("sup")
        self.client.post(f"/api/alarmas/{Alarma.objects.get().id}/atender/", "{}", content_type="application/json")
        self.assertTrue(EventoAuditoria.objects.filter(evento="ALARMA_ATENDIDA", usuario="sup").exists())

    def test_cookie_de_sesion_httponly_y_samesite(self):
        self.client.post("/login/", {"username": "op", "password": "x-Clave-123"})
        c = self.client.cookies["sessionid"]
        self.assertTrue(c["httponly"])
        self.assertEqual(c["samesite"], "Lax")

    def test_clave_debil_rechazada(self):
        for mala in ("1234567890", "password", "corta1"):
            with self.subTest(mala), self.assertRaises(ValidationError):
                validate_password(mala)

    # ---------- cabeceras
    def test_cabeceras_y_csp_con_nonce(self):
        self.entrar("op")
        r = self.client.get("/")
        csp = r["Content-Security-Policy"]
        nonce = csp.split("'nonce-")[1].split("'")[0]
        html = r.content.decode()
        self.assertIn(f'nonce="{nonce}"', html)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertIn("camera=()", r["Permissions-Policy"])
        self.assertIn("no-store", r["Cache-Control"])

    def test_el_nonce_cambia_en_cada_peticion(self):
        a = self.client.get("/login/")["Content-Security-Policy"]
        b = self.client.get("/login/")["Content-Security-Policy"]
        self.assertNotEqual(a, b)

    def test_ninguna_pagina_tiene_script_o_estilo_en_linea_sin_nonce(self):
        import re
        self.entrar("sup")
        for url in ("/", "/historico/", "/login/"):
            html = self.client.get(url).content.decode()
            with self.subTest(url):
                self.assertEqual(re.findall(r"<(?:script|style)(?![^>]*nonce)[^>]*>", html), [])
                self.assertNotIn(' style="', html)
                self.assertNotRegex(html, r"\son\w+=")          # sin manejadores onclick=, onload=…

    def test_api_no_se_cachea(self):
        self.entrar("op")
        self.assertIn("no-store", self.client.get("/api/historico/")["Cache-Control"])

    def test_admin_tiene_csp_propia(self):
        r = self.client.get("/admin/login/")
        self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"])

    # ---------- permisos sobre lo sensible
    def test_solo_administrador_ve_tokens_y_auditoria(self):
        for url in ("/admin/trefilado/dispositivotoken/", "/admin/trefilado/eventoauditoria/"):
            with self.subTest(url):
                self.entrar("sup")
                self.assertEqual(self.client.get(url).status_code, 403)
                self.entrar("adm")
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_auditoria_no_se_puede_editar_ni_borrar_ni_crear(self):
        EventoAuditoria.objects.create(evento="X")
        self.entrar("adm")
        e = EventoAuditoria.objects.get(evento="X")
        self.assertEqual(self.client.get(f"/admin/trefilado/eventoauditoria/{e.pk}/delete/").status_code, 403)
        self.assertEqual(self.client.get("/admin/trefilado/eventoauditoria/add/").status_code, 403)



class CookieUltimaVisitaTests(Base):
    """Cookie funcional 'ultima_visita': creación, lectura y uso."""

    def ingresar(self):
        return self.client.post("/login/", {"username": "op", "password": "x-Clave-123"})

    def test_cookie_se_crea_al_iniciar_sesion(self):
        self.ingresar()
        c = self.client.cookies["ultima_visita"]
        self.assertTrue(c["httponly"])
        self.assertEqual(c["samesite"], "Lax")
        self.assertEqual(int(c["max-age"]), 30 * 24 * 3600)

    def test_cookie_se_lee_y_se_muestra_la_visita_anterior(self):
        self.client.cookies["ultima_visita"] = "2026-10-01T08:30"
        self.ingresar()
        self.assertContains(self.client.get("/"), "Última visita: 01/10/2026 08:30")

    def test_primera_vez_no_muestra_visita_anterior(self):
        self.ingresar()
        self.assertNotContains(self.client.get("/"), "Última visita")

    def test_cookie_alterada_no_rompe_el_login(self):
        self.client.cookies["ultima_visita"] = "<script>x</script>"
        self.assertEqual(self.ingresar().status_code, 302)
        self.assertNotContains(self.client.get("/"), "Última visita")


class BatchLoteTests(Base):
    """Batch = <lote>-BXX-HHMM: el dispositivo envía XX y el servidor agrega el lote y la hora (código que habla)."""
    def test_batch_se_compone_con_el_lote(self):
        self.assertEqual(self.medicion(15, id_batch="07").status_code, 201)
        self.assertRegex(Inspeccion.objects.get().id_batch, r"^L1-B07-[0-2][0-9][0-5][0-9]$")

    def test_acepta_el_codigo_completo_del_mismo_lote(self):
        self.assertEqual(self.medicion(15, id_batch="L1-07").status_code, 201)
        self.assertRegex(Inspeccion.objects.get().id_batch, r"^L1-B07-[0-9]{4}$")

    def test_codigo_extra_invalido_da_400(self):
        for malo in ("7", "123", "AB", "L0-07", "0 7", "x-07"):
            with self.subTest(malo=malo):
                self.assertEqual(self.medicion(15, id_batch=malo).status_code, 400)
        self.assertEqual(Inspeccion.objects.count(), 0)


class ConfiguracionLoginTests(Base):
    """Los intentos de login los define una tabla editable, no el código."""
    def _fallar(self, n, usuario="op"):
        return [self.client.post("/login/", {"username": usuario, "password": "mala"}).status_code for _ in range(n)]

    def test_por_defecto_5_intentos(self):
        self.assertEqual(ConfiguracionSeguridad.obtener().max_intentos_login, 5)

    def test_cambiar_la_tabla_cambia_el_bloqueo(self):
        c = ConfiguracionSeguridad.obtener()
        c.max_intentos_login = 2
        c.save()
        self._fallar(2)
        r = self.client.post("/login/", {"username": "op", "password": "x-Clave-123"})
        self.assertEqual(r.status_code, 429)           # bloqueado aunque la clave sea correcta

    def test_tabla_de_una_sola_fila(self):
        ConfiguracionSeguridad(max_intentos_login=3).save()
        ConfiguracionSeguridad(max_intentos_login=4).save()
        self.assertEqual(ConfiguracionSeguridad.objects.count(), 1)

    def test_admin_edita_la_tabla_y_queda_auditado(self):
        self.entrar("adm")
        self.assertEqual(self.client.get("/admin/trefilado/configuracionseguridad/").status_code, 200)
        r = self.client.post("/admin/trefilado/configuracionseguridad/1/change/",
                             {"max_intentos_login": 3, "minutos_bloqueo": 30, "captcha_tras_fallos": 2,
                              "rechazos_seguidos_alerta": 3})
        self.assertEqual(r.status_code, 302)
        c = ConfiguracionSeguridad.obtener()
        self.assertEqual((c.max_intentos_login, c.minutos_bloqueo), (3, 30))
        self.assertTrue(EventoAuditoria.objects.filter(evento="CONFIG_SEGURIDAD").exists())

    def test_valores_fuera_de_rango_se_rechazan(self):
        self.entrar("adm")
        self.client.post("/admin/trefilado/configuracionseguridad/1/change/",
                         {"max_intentos_login": 0, "minutos_bloqueo": 30, "rechazos_seguidos_alerta": 3})
        self.assertEqual(ConfiguracionSeguridad.obtener().max_intentos_login, 5)

    def test_operador_no_puede_editar_la_tabla(self):
        self.entrar("op")
        self.assertNotEqual(self.client.get("/admin/trefilado/configuracionseguridad/").status_code, 200)


class BloqueoNotificaAdminTests(Base):
    def test_bloqueo_crea_notificacion_y_correo_al_administrador(self):
        from django.core import mail
        User.objects.filter(username="adm").update(email="admin@aza.test")
        c = ConfiguracionSeguridad.obtener()
        c.max_intentos_login = 2
        c.save()
        for _ in range(2):
            self.client.post("/login/", {"username": "op", "password": "mala"})
        n = NotificacionBloqueo.objects.get()
        self.assertEqual(n.usuario, "op")
        self.assertEqual([m.to for m in mail.outbox], [["admin@aza.test"]])

    def test_supervisor_y_administrador_ven_y_leen_las_notificaciones(self):
        # Retroalimentación del cliente: el Supervisor de turno también recibe los avisos (y puede desbloquear).
        n = NotificacionBloqueo.objects.create(usuario="op", ip="10.0.0.5")
        self.entrar("op")
        self.assertEqual(self.client.get("/api/notificaciones/").status_code, 403)
        self.entrar("sup")
        self.assertEqual(self.client.get("/api/notificaciones/").json()["pendientes"], 1)
        self.entrar("adm")
        d = self.client.get("/api/notificaciones/").json()
        self.assertEqual(d["pendientes"], 1)
        self.assertEqual(self.client.post(f"/api/notificaciones/{n.id}/leer/").status_code, 200)
        self.assertEqual(self.client.get("/api/notificaciones/").json()["pendientes"], 0)
        n.refresh_from_db()
        self.assertEqual(n.leida_por.username, "adm")


class OperadoresTests(Base):
    """Dos operadores interactúan con el sistema y cada acción queda a su nombre."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        u = User.objects.create_user("op2", password="x-Clave-123")
        u.groups.add(Group.objects.get(name="Operador"))

    def _accion(self, insp, accion="ADELANTAR", comentario=""):
        return self.client.post(f"/api/inspecciones/{insp.id}/accion/", data=json.dumps(
            {"accion": accion, "comentario": comentario}), content_type="application/json")

    def test_dos_operadores_registran_acciones(self):
        self.medicion(30)
        insp = Inspeccion.objects.get()
        self.entrar("op")
        self.assertEqual(self._accion(insp, "ADELANTAR", "salió tarde").status_code, 201)
        self.entrar("op2")
        self.assertEqual(self._accion(insp, "RETRASAR").status_code, 201)
        self.assertEqual(sorted(AccionOperador.objects.values_list("operador__username", flat=True)), ["op", "op2"])
        insp.refresh_from_db()
        self.assertEqual(insp.operador.username, "op")            # el primero queda como operador del registro
        self.assertTrue(EventoAuditoria.objects.filter(evento="ACCION_OPERADOR", usuario="op2").exists())

    def test_accion_invalida_inexistente_y_sin_sesion(self):
        self.medicion(30)
        insp = Inspeccion.objects.get()
        self.assertEqual(self._accion(insp).status_code, 401)
        self.entrar("op")
        self.assertEqual(self._accion(insp, "BORRAR").status_code, 400)
        self.assertEqual(self.client.post("/api/inspecciones/9999/accion/", data="{\"accion\":\"ADELANTAR\"}",
                                          content_type="application/json").status_code, 404)

    def test_la_accion_aparece_en_el_dashboard_api_y_en_el_detalle(self):
        self.medicion(30)
        insp = Inspeccion.objects.get()
        self.entrar("op")
        self._accion(insp, "RETRASAR", "ok")
        d = self.client.get("/api/historico/").json()
        self.assertEqual(d["inspecciones"][0]["accion"]["operador"], "op")
        self.entrar("sup")
        self.assertContains(self.client.get(f"/inspecciones/{insp.id}/"), "Retrasar el siguiente batch")

    def test_nueva_accion_rompe_el_204_del_polling(self):
        self.medicion(15)
        insp = Inspeccion.objects.get()
        self.entrar("op")
        d = self.client.get("/api/historico/").json()
        url = f"/api/historico/?desde_id={d['ultimo_id']}&pend={d['alarmas_pendientes']}&acc={d['ultima_accion_id']}"
        self.assertEqual(self.client.get(url).status_code, 204)
        self._accion(insp)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_dashboard_muestra_el_formulario_solo_con_permiso(self):
        self.entrar("op")
        self.assertContains(self.client.get("/"), "acc-enviar")
        self.assertNotContains(self.client.get("/"), 'id="card-notifs"')
        self.entrar("adm")
        self.assertContains(self.client.get("/"), 'id="card-notifs"')


class InformeGestionTests(Base):
    """Informe de gestión: indicadores por trabajador/turno/receta, proyección y exportación."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from datetime import timedelta
        from django.utils import timezone
        cls.op2 = User.objects.create_user("op2", password="x-Clave-123")
        ahora = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        n = 0
        # 8 días: op hace 10 batches/día con rechazos crecientes; op2 hace 2/día sin rechazos
        for dia in range(8, 0, -1):
            for k in range(10):
                rechaza = k < (8 - dia)                               # 0,1,2..7 rechazos por día: tendencia al alza
                Inspeccion.objects.create(lote=cls.lote, id_batch=f"{n % 99 + 1:02d}", angulo_medido=25 if rechaza else 15,
                                          estado="RECHAZADO" if rechaza else "APROBADO", operador=User.objects.get(username="op"),
                                          fecha_hora=ahora - timedelta(days=dia, minutes=k))
                n += 1
            for k in range(2):
                Inspeccion.objects.create(lote=cls.lote, id_batch=f"{n % 99 + 1:02d}", angulo_medido=15, estado="APROBADO",
                                          operador=cls.op2, fecha_hora=ahora.replace(hour=23) - timedelta(days=dia, minutes=k))
                n += 1
        Inspeccion.objects.create(lote=cls.lote_sin, id_batch="50", angulo_medido=5, estado="SIN_RECETA", fecha_hora=ahora)

    def datos(self, **get):
        from . import informe
        d, h, _, _ = informe.resolver_periodo(get or {"dias": "todo"})
        return informe.construir_informe(d, h)

    def test_totales_y_tasas(self):
        r = self.datos()["resumen"]
        self.assertEqual(r["total"], 8 * 12 + 1)
        self.assertEqual(r["rechazados"], sum(range(8)))              # 28
        self.assertEqual(r["sin_receta"], 1)
        self.assertEqual(r["evaluados"], 96)
        self.assertEqual(r["tasa_error"], round(100 * 28 / 96, 1))
        self.assertEqual(r["tasa_exito"], round(100 * 68 / 96, 1))

    def test_ranking_de_trabajadores(self):
        d = self.datos()
        por = {o["nombre"]: o for o in d["operadores"]}
        self.assertEqual(por["op"]["total"], 80)
        self.assertEqual(por["op"]["rechazados"], 28)
        self.assertEqual(por["op2"]["tasa_error"], 0.0)
        self.assertEqual(d["mejor"]["nombre"], "op2")
        self.assertEqual(d["peor"]["nombre"], "op")
        self.assertIn("Sin operador asignado", por)                   # el batch sin receta no tiene operador

    def test_turnos_en_hora_local(self):
        turnos = {t["nombre"][:5]: t for t in self.datos()["turnos"]}
        self.assertEqual(turnos["Mañan"]["total"], 80 + 1)            # 09:00 -> mañana (+ el sin receta a las 09:00)
        self.assertEqual(turnos["Noche"]["total"], 16)                # 23:00 -> noche

    def test_proyeccion_detecta_tendencia_al_alza(self):
        p = self.datos()["proyeccion"]
        self.assertTrue(p["disponible"])
        self.assertEqual(p["tendencia"], "al alza")
        self.assertGreater(p["pendiente_pp_dia"], 0)
        self.assertEqual(len(p["dias"]), 7)
        self.assertTrue(all(0 <= x["tasa"] <= 100 for x in p["dias"]))
        self.assertGreater(p["tasa_final"], self.datos()["resumen"]["tasa_error"])

    def test_sin_datos_suficientes_no_proyecta(self):
        Inspeccion.objects.all().delete()
        self.medicion(15)
        d = self.datos()
        self.assertFalse(d["proyeccion"]["disponible"])
        self.assertIn("al menos", d["proyeccion"]["motivo"])

    def test_periodo_vacio(self):
        Inspeccion.objects.all().delete()
        self.assertTrue(self.datos()["vacio"])

    def test_recomienda_por_tendencia_y_trabajador(self):
        titulos = " | ".join(r["titulo"] for r in self.datos()["recomendaciones"])
        self.assertIn("rechazo", titulos.lower())
        self.assertIn("Operador con mayor tasa de error: op", titulos)

    def test_regresion_lineal(self):
        from .informe import _regresion
        a, b, r2 = _regresion([(0, 1), (1, 3), (2, 5), (3, 7)])
        self.assertAlmostEqual(b, 2)
        self.assertAlmostEqual(a, 1)
        self.assertAlmostEqual(r2, 1)
        self.assertIsNone(_regresion([(1, 2), (1, 5)]))

    def test_periodo_invalido_no_da_500(self):
        self.entrar("sup")
        r = self.client.get("/informe/?desde=no-es-fecha")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Fecha inválida")

    def test_vista_solo_supervisor_y_admin(self):
        self.assertEqual(self.client.get("/informe/").status_code, 302)          # sin sesión
        self.entrar("op")
        self.assertEqual(self.client.get("/informe/").status_code, 403)          # operador no
        self.assertEqual(self.client.get("/informe/exportar.csv").status_code, 403)
        for u in ("sup", "adm"):
            self.entrar(u)
            r = self.client.get("/informe/?dias=todo")
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, "Resumen ejecutivo")
            self.assertContains(r, "Decisiones sugeridas")
            self.assertContains(r, "<svg")

    def test_csv_exporta_y_neutraliza_formulas(self):
        Inspeccion.objects.filter(id_batch="50").update(observacion="=HYPERLINK(\"http://x\")")
        self.entrar("sup")
        r = self.client.get("/informe/exportar.csv?dias=todo")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/csv", r["Content-Type"])
        cuerpo = r.content.decode("utf-8-sig")
        self.assertEqual(len(cuerpo.strip().splitlines()), 1 + 8 * 12 + 1)
        self.assertIn("'=HYPERLINK", cuerpo)
        self.assertNotIn(";=HYPERLINK", cuerpo)
        self.assertTrue(EventoAuditoria.objects.filter(evento="EXPORTACION", usuario="sup").exists())

    def test_pagina_cumple_csp_sin_estilos_inline(self):
        self.entrar("sup")
        r = self.client.get("/informe/?dias=todo")
        self.assertNotIn(' style="', r.content.decode())


class NombresVisiblesTests(Base):
    """Las personas se muestran con nombre y apellido (si lo tienen), no con el nombre de usuario."""
    def test_informe_y_dashboard_usan_nombre_completo(self):
        User.objects.filter(username="op").update(first_name="Carlos", last_name="Muñoz")
        self.medicion(30)
        insp = Inspeccion.objects.get()
        self.entrar("op")
        self.client.post(f"/api/inspecciones/{insp.id}/accion/", data=json.dumps({"accion": "ADELANTAR"}),
                         content_type="application/json")
        self.assertContains(self.client.get("/"), "Carlos Muñoz")                       # cabecera
        self.assertEqual(self.client.get("/api/historico/").json()["inspecciones"][0]["accion"]["operador"], "Carlos Muñoz")
        self.entrar("sup")
        self.assertContains(self.client.get("/informe/?dias=todo"), "Carlos Muñoz")
        self.assertContains(self.client.get(f"/inspecciones/{insp.id}/"), "Carlos Muñoz")

    def test_sin_nombre_se_usa_el_usuario(self):
        self.medicion(30)
        insp = Inspeccion.objects.get()
        self.entrar("op")
        self.client.post(f"/api/inspecciones/{insp.id}/accion/", data=json.dumps({"accion": "RETRASAR"}),
                         content_type="application/json")
        self.assertEqual(self.client.get("/api/historico/").json()["inspecciones"][0]["accion"]["operador"], "op")

    def test_crear_demo_asigna_nombres_sin_pisar_los_editados(self):
        with override_settings(DEBUG=True):
            call_command("crear_demo")
            User.objects.filter(username="operador1").update(first_name="Pedro", last_name="Gómez")
            call_command("crear_demo")
        self.assertEqual(User.objects.get(username="operador1").get_full_name(), "Pedro Gómez")
        self.assertEqual(User.objects.get(username="operador2").get_full_name(), "Daniela Rojas")


class TurnosTests(Base):
    """Apertura/cierre de turno, vínculo con los batches y bitácora de entrega."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        u = User.objects.create_user("op2", password="x-Clave-123", first_name="Daniela", last_name="Rojas")
        u.groups.add(Group.objects.get(name="Operador"))

    def abrir(self, usuario):
        self.entrar(usuario)
        return self.client.post("/turno/", {"accion": "abrir"})

    def test_batches_quedan_ligados_al_turno_abierto(self):
        self.abrir("op")
        self.medicion(15)
        i = Inspeccion.objects.get()
        self.assertEqual(i.operador.username, "op")
        self.assertEqual(i.turno, Turno.objects.get(abierto=True))

    def test_sin_turno_el_batch_queda_sin_operador(self):
        self.medicion(15)
        i = Inspeccion.objects.get()
        self.assertIsNone(i.operador)
        self.assertIsNone(i.turno)

    def test_solo_un_turno_abierto_a_la_vez(self):
        self.abrir("op")
        r = self.abrir("op2")
        self.assertEqual(Turno.objects.filter(abierto=True).count(), 1)
        self.assertContains(self.client.get(r["Location"]), "Ya hay un turno abierto")

    def test_restriccion_en_la_base_de_datos(self):
        from django.db import IntegrityError, transaction
        Turno.objects.create(operador=User.objects.get(username="op"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Turno.objects.create(operador=User.objects.get(username="op2"))

    def test_cerrar_exige_bitacora(self):
        self.abrir("op")
        t = Turno.objects.get()
        self.client.post("/turno/", {"accion": "cerrar", "turno_id": t.id, "bitacora": "   "})
        t.refresh_from_db()
        self.assertTrue(t.abierto)
        self.client.post("/turno/", {"accion": "cerrar", "turno_id": t.id, "bitacora": "Rodillo 3 vibra; velocidad ajustada."})
        t.refresh_from_db()
        self.assertFalse(t.abierto)
        self.assertIsNotNone(t.fin)
        self.assertEqual(t.bitacora, "Rodillo 3 vibra; velocidad ajustada.")
        self.assertTrue(EventoAuditoria.objects.filter(evento="TURNO_CERRADO", usuario="op").exists())

    def test_el_siguiente_operador_ve_la_bitacora_anterior(self):
        self.abrir("op")
        t = Turno.objects.get()
        self.client.post("/turno/", {"accion": "cerrar", "turno_id": t.id, "bitacora": "Cámara limpiada a las 14:00"})
        self.entrar("op2")
        self.assertContains(self.client.get("/turno/"), "Cámara limpiada a las 14:00")

    def test_otro_operador_no_cierra_turno_ajeno_pero_el_supervisor_si(self):
        self.abrir("op")
        t = Turno.objects.get()
        self.entrar("op2")
        self.assertEqual(self.client.post("/turno/", {"accion": "cerrar", "turno_id": t.id, "bitacora": "x"}).status_code, 403)
        self.entrar("sup")
        self.client.post("/turno/", {"accion": "cerrar", "turno_id": t.id, "bitacora": "Cierre por supervisor"})
        t.refresh_from_db()
        self.assertFalse(t.abierto)

    def test_acceso_sin_sesion(self):
        self.assertEqual(self.client.get("/turno/").status_code, 302)

    def test_dashboard_informa_el_turno(self):
        self.abrir("op")
        d = self.client.get("/api/historico/").json()
        self.assertEqual(d["turno"]["operador"], "op")


class AcuseAlarmaTests(Base):
    """Racha de rechazos, acuse de recibo con motivo y acción correctiva."""
    def rechazos(self, n):
        for k in range(n):
            self.medicion(30, id_batch=f"{k + 1:02d}")

    def test_racha_se_activa_con_el_umbral(self):
        self.entrar("op")
        self.rechazos(2)
        self.assertIsNone(self.client.get("/api/historico/").json()["racha"])
        self.rechazos(1)
        r = self.client.get("/api/historico/").json()["racha"]
        self.assertEqual((r["seguidos"], r["umbral"], r["acusada"]), (3, 3, False))

    def test_un_aprobado_corta_la_racha(self):
        self.rechazos(3)
        self.medicion(15)
        self.entrar("op")
        self.assertIsNone(self.client.get("/api/historico/").json()["racha"])

    def test_umbral_configurable_en_la_tabla(self):
        c = ConfiguracionSeguridad.obtener()
        c.rechazos_seguidos_alerta = 2
        c.save()
        self.rechazos(2)
        self.entrar("op")
        self.assertEqual(self.client.get("/api/historico/").json()["racha"]["seguidos"], 2)

    def acusar(self, alarma, **extra):
        datos = {"motivo_id": MotivoFalla.objects.get(nombre="Desgaste de rodillo").id, **extra}
        return self.client.post(f"/api/alarmas/{alarma.id}/acuse/", data=json.dumps(datos), content_type="application/json")

    def test_motivos_predefinidos_existen(self):
        self.assertEqual(set(MotivoFalla.objects.values_list("nombre", flat=True)),
                         {"Desgaste de rodillo", "Temperatura baja", "Desajuste de guía", "Otro"})

    def test_acuse_registra_motivo_y_accion_correctiva(self):
        self.rechazos(3)
        alarma = Alarma.objects.order_by("-id").first()
        self.entrar("op")
        r = self.acusar(alarma, linea_detenida=True, velocidad_modificada=False, comentario="enredo en la guía")
        self.assertEqual(r.status_code, 201)
        a = AcuseAlarma.objects.get()
        self.assertEqual((a.operador.username, a.motivo.nombre, a.linea_detenida, a.velocidad_modificada),
                         ("op", "Desgaste de rodillo", True, False))
        self.assertTrue(EventoAuditoria.objects.filter(evento="ALARMA_ACUSADA").exists())
        self.assertTrue(self.client.get("/api/historico/").json()["racha"]["acusada"])

    def test_validaciones_del_acuse(self):
        self.rechazos(1)
        alarma = Alarma.objects.get()
        self.assertEqual(self.acusar(alarma).status_code, 401)                       # sin sesión
        self.entrar("op")
        self.assertEqual(self.client.post(f"/api/alarmas/{alarma.id}/acuse/", data="{}", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post(f"/api/alarmas/{alarma.id}/acuse/", data=json.dumps({"motivo_id": 99999}),
                                          content_type="application/json").status_code, 400)
        inactivo = MotivoFalla.objects.create(nombre="Obsoleto", activo=False)
        self.assertEqual(self.client.post(f"/api/alarmas/{alarma.id}/acuse/", data=json.dumps({"motivo_id": inactivo.id}),
                                          content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post("/api/alarmas/9999/acuse/", data=json.dumps({"motivo_id": MotivoFalla.objects.first().id}),
                                          content_type="application/json").status_code, 404)
        self.assertEqual(self.acusar(alarma).status_code, 201)
        self.assertEqual(self.acusar(alarma).status_code, 409)                       # ya acusada
        self.assertEqual(AcuseAlarma.objects.count(), 1)

    def test_el_acuse_refresca_el_polling(self):
        self.rechazos(1)
        alarma = Alarma.objects.get()
        self.entrar("op")
        d = self.client.get("/api/historico/").json()
        url = f"/api/historico/?desde_id={d['ultimo_id']}&pend={d['alarmas_pendientes']}&acc={d['ultima_accion_id']}"
        self.assertEqual(self.client.get(url).status_code, 204)
        self.acusar(alarma)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_el_acuse_aparece_en_la_lista_de_alarmas(self):
        self.rechazos(1)
        self.entrar("op")
        self.acusar(Alarma.objects.get())
        al = self.client.get("/api/historico/").json()["alarmas"][0]
        self.assertEqual(al["acuse"]["motivo"], "Desgaste de rodillo")

    def test_informe_muestra_pareto_de_causas(self):
        self.rechazos(4)
        self.entrar("op")
        motivos = [MotivoFalla.objects.get(nombre=n) for n in ("Desgaste de rodillo", "Desgaste de rodillo", "Desgaste de rodillo", "Temperatura baja")]
        for alarma, m in zip(Alarma.objects.order_by("id"), motivos):
            AcuseAlarma.objects.create(alarma=alarma, operador=User.objects.get(username="op"), motivo=m)
        from . import informe
        d, h, _, _ = informe.resolver_periodo({"dias": "todo"})
        inf = informe.construir_informe(d, h)
        self.assertEqual(inf["causas"][0]["nombre"], "Desgaste de rodillo")
        self.assertEqual(inf["causas"][0]["pct"], 75.0)
        self.assertEqual(inf["causas"][-1]["acumulado"], 100.0)
        self.assertIn("Causa principal de rechazos: Desgaste de rodillo", [r["titulo"] for r in inf["recomendaciones"]])
        self.entrar("sup")
        self.assertContains(self.client.get("/informe/?dias=todo"), "Causas de rechazo")

    def test_dashboard_muestra_formulario_de_acuse_con_permiso(self):
        self.entrar("op")
        self.assertContains(self.client.get("/"), 'id="card-acuse"')
        self.assertContains(self.client.get("/"), "Desgaste de rodillo")


class MantenimientoTests(Base):
    def test_operador_crea_solicitud_ligada_al_turno(self):
        self.entrar("op")
        self.client.post("/turno/", {"accion": "abrir"})
        r = self.client.post("/mantenimiento/", {"accion": "crear", "tipo": "CAMARA_SUCIA", "descripcion": "Lente con polvo"})
        self.assertEqual(r.status_code, 302)
        s = SolicitudMantenimiento.objects.get()
        self.assertEqual((s.tipo, s.estado, s.creada_por.username), ("CAMARA_SUCIA", "ABIERTA", "op"))
        self.assertEqual(s.turno, Turno.objects.get())
        self.assertContains(self.client.get("/mantenimiento/"), "Lente con polvo")

    def test_tipo_invalido_no_crea(self):
        self.entrar("op")
        self.client.post("/mantenimiento/", {"accion": "crear", "tipo": "HACK"})
        self.assertEqual(SolicitudMantenimiento.objects.count(), 0)

    def test_solo_el_supervisor_cambia_el_estado(self):
        s = SolicitudMantenimiento.objects.create(tipo="CAMARA_SIN_SENAL", creada_por=User.objects.get(username="op"))
        self.entrar("op")
        self.assertEqual(self.client.post("/mantenimiento/", {"accion": "estado", "id": s.id, "estado": "CERRADA"}).status_code, 403)
        self.entrar("sup")
        self.client.post("/mantenimiento/", {"accion": "estado", "id": s.id, "estado": "EN_PROCESO"})
        s.refresh_from_db()
        self.assertEqual(s.estado, "EN_PROCESO")
        self.client.post("/mantenimiento/", {"accion": "estado", "id": s.id, "estado": "CERRADA"})
        s.refresh_from_db()
        self.assertEqual((s.estado, s.resuelta_por.username), ("CERRADA", "sup"))
        self.client.post("/mantenimiento/", {"accion": "estado", "id": s.id, "estado": "INVENTADO"})
        s.refresh_from_db()
        self.assertEqual(s.estado, "CERRADA")

    def test_acceso_sin_sesion_y_enlaces_del_menu(self):
        self.assertEqual(self.client.get("/mantenimiento/").status_code, 302)
        self.entrar("op")
        home = self.client.get("/").content.decode()
        self.assertIn("/turno/", home)
        self.assertIn("/mantenimiento/", home)
