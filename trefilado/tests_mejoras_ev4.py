"""Pruebas de las mejoras de la Evaluación 4 (retroalimentación del cliente):
versión y autoría, bloqueo parametrizado, desbloqueo por el Supervisor, captura del alambrón,
receta completa y códigos que hablan."""
import base64
import io
import json


from axes.models import AccessAttempt
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from .models import (CapturaInspeccion, ConfiguracionSeguridad, DispositivoToken, EventoAuditoria, Inspeccion, Lote,
                     NotificacionBloqueo, Receta, rendimiento_teorico_m)
from .seguridad import generar_token, hash_token


def imagen_b64(fmt="JPEG", tam=(320, 240)):
    buf = io.BytesIO()
    Image.new("RGB", tam, (200, 90, 20)).save(buf, fmt)
    return base64.b64encode(buf.getvalue()).decode()


class BaseEv4(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("crear_roles", verbosity=0)
        cls.receta = Receta.objects.create(nombre="5.5 SAE 1008", espesor_mm="5.50", materialidad="SAE 1008",
                                           limite_min=10, limite_max=20)
        cls.lote = Lote.objects.create(receta=cls.receta)
        cls.token = generar_token()
        DispositivoToken.objects.create(nombre="cam", token_hash=hash_token(cls.token))

        def usuario(nombre, grupo, staff=False):
            u = User.objects.create_user(nombre, password="Clave-Segura-123", is_staff=staff)
            u.groups.add(Group.objects.get(name=grupo))
            return u
        cls.op = usuario("op", "Operador")
        cls.sup = usuario("sup", "Supervisor", staff=True)

    def medir(self, **extra):
        cuerpo = {"id_lote": self.lote.id_lote, "id_batch": "07", "angulo": 15.5}
        cuerpo.update(extra)
        return self.client.post("/api/inspeccion/", json.dumps(cuerpo), content_type="application/json",
                                HTTP_AUTHORIZATION="Bearer " + self.token)


class VersionYAutoriaTests(BaseEv4):
    def test_pie_con_version_y_equipo_en_cada_pantalla(self):
        self.client.force_login(self.op)
        for url in ("/", "/turno/", "/acerca/"):
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertContains(r, "v1.5.0")
                self.assertContains(r, "Elaborado por")

    def test_acerca_de_es_publica_y_lista_al_equipo(self):
        r = self.client.get("/acerca/")
        self.assertEqual(r.status_code, 200)
        for nombre in ("José Vallejos", "Bastián Vergara", "Alejandro Castillo"):
            self.assertContains(r, nombre)


class BloqueoYDesbloqueoTests(BaseEv4):
    def bloquear(self, usuario="op"):
        n = ConfiguracionSeguridad.obtener().max_intentos_login
        for _ in range(n + 1):
            r = self.client.post("/login/", {"username": usuario, "password": "mala"})
        return r

    def test_pantalla_de_bloqueo_usa_los_minutos_configurados(self):
        cfg = ConfiguracionSeguridad.obtener()
        cfg.minutos_bloqueo = 7
        cfg.save()
        r = self.bloquear()
        self.assertContains(r, "Espera 7 minutos", status_code=r.status_code)
        self.assertNotContains(r, "15 minutos", status_code=r.status_code)

    def test_supervisor_desbloquea_y_el_operador_vuelve_a_entrar(self):
        self.bloquear()
        n = NotificacionBloqueo.objects.filter(usuario="op").first()
        self.client.force_login(self.sup)
        self.assertEqual(self.client.get("/api/notificaciones/").json()["pendientes"], 1)
        r = self.client.post(f"/api/notificaciones/{n.pk}/desbloquear/")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(AccessAttempt.objects.filter(username="op").exists())
        n.refresh_from_db()
        self.assertTrue(n.leida)
        self.assertEqual(n.desbloqueado_por, self.sup)
        self.assertTrue(EventoAuditoria.objects.filter(evento="DESBLOQUEO", usuario="sup").exists())
        self.client.logout()
        r = self.client.post("/login/", {"username": "op", "password": "Clave-Segura-123"})
        self.assertEqual(r.status_code, 302)

    def test_operador_no_puede_desbloquear(self):
        n = NotificacionBloqueo.objects.create(usuario="otro")
        self.client.force_login(self.op)
        self.assertEqual(self.client.post(f"/api/notificaciones/{n.pk}/desbloquear/").status_code, 403)

    def test_el_correo_de_bloqueo_llega_al_supervisor(self):
        from django.core import mail
        self.sup.email = "sup@aza.cl"
        self.sup.save()
        self.bloquear()
        self.assertTrue(any("sup@aza.cl" in m.to for m in mail.outbox))


class CapturaTests(BaseEv4):
    def test_medicion_con_captura_se_guarda_recodificada(self):
        r = self.medir(captura_b64=imagen_b64("PNG"))
        self.assertEqual(r.status_code, 201)
        c = CapturaInspeccion.objects.get()
        self.assertEqual(bytes(c.imagen)[:3], b"\xff\xd8\xff")            # siempre JPEG
        self.assertEqual((c.ancho, c.alto), (320, 240))
        self.assertEqual(len(c.sha256), 64)

    def test_captura_invalida_da_400_y_no_guarda_nada(self):
        for mala in ("no-es-base64!!", base64.b64encode(b"texto plano").decode(), imagen_b64("GIF")):
            with self.subTest(mala=mala[:12]):
                self.assertEqual(self.medir(captura_b64=mala).status_code, 400)
        self.assertEqual(Inspeccion.objects.count(), 0)

    @override_settings(CAPTURA_MAX_BYTES=2048, API_MAX_CUERPO=4096)
    def test_captura_demasiado_grande(self):
        self.assertIn(self.medir(captura_b64=imagen_b64(tam=(900, 900))).status_code, (400, 413))

    def test_imagen_solo_con_sesion_y_permiso(self):
        self.medir(captura_b64=imagen_b64())
        i = Inspeccion.objects.get()
        url = f"/inspecciones/{i.pk}/captura.jpg"
        self.assertEqual(self.client.get(url).status_code, 302)          # sin sesión -> login
        self.client.force_login(self.op)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/jpeg")
        self.assertIn(f"/inspecciones/{i.pk}/captura.jpg", self.client.get("/api/historico/").content.decode())

    def test_medicion_sin_captura_sigue_funcionando(self):
        self.assertEqual(self.medir().status_code, 201)
        self.assertEqual(CapturaInspeccion.objects.count(), 0)


class RecetaYCodigosTests(BaseEv4):
    def test_receta_completa_valores_por_defecto(self):
        self.assertEqual(self.receta.angulo_ideal, 15)
        self.assertEqual(self.receta.codigo, "R55S1008")
        self.assertAlmostEqual(self.receta.rendimiento_palanquilla_m, 8535, delta=5)   # ~8 km, como dice el caso
        self.assertAlmostEqual(rendimiento_teorico_m("5.5"), 8535, delta=5)

    def test_angulo_ideal_fuera_de_limites_es_invalido(self):
        from django.core.exceptions import ValidationError
        r = Receta(codigo="X1", nombre="x", espesor_mm=6, materialidad="SAE", limite_min=10, limite_max=20, angulo_ideal=25)
        with self.assertRaises(ValidationError):
            r.full_clean()

    def test_codigo_de_lote_habla(self):
        hoy = timezone.localdate()
        self.assertEqual(self.lote.id_lote, f"{hoy:%Y%m%d}-R55S1008-01")
        otro = Lote.objects.create(receta=self.receta)
        self.assertEqual(otro.id_lote, f"{hoy:%Y%m%d}-R55S1008-02")
        self.assertTrue(Lote.objects.create(receta=None).id_lote.endswith("-SR-01"))

    def test_codigo_de_batch_habla_y_la_evaluacion_guarda_el_ideal(self):
        self.medir(angulo=17.5)
        i = Inspeccion.objects.get()
        self.assertRegex(i.id_batch, rf"^{self.lote.id_lote}-B07-[0-9]{{4}}$")
        ev = i.receta_evaluada
        self.assertEqual((ev["receta_codigo"], ev["angulo_ideal"], ev["desvio_ideal"]), ("R55S1008", 15, 2.5))

    def test_solo_el_administrador_gestiona_recetas(self):
        self.client.force_login(self.sup)
        self.assertEqual(self.client.get("/recetas/nueva/").status_code, 403)


class CaptchaTests(BaseEv4):
    def fallar(self, n):
        for _ in range(n):
            r = self.client.post("/login/", {"username": "op", "password": "mala"})
        return r

    def respuesta(self):
        """Lee la suma que muestra el formulario (como lo haría una persona)."""
        import re
        html = self.client.get("/login/").content.decode()
        a, b = map(int, re.search(r"¿Cuánto es (\d+) \+ (\d+)\?", html).groups())
        return a + b

    def test_sin_fallos_no_se_pide(self):
        self.assertNotContains(self.client.get("/login/"), "Verificación de seguridad")

    def test_tras_los_fallos_configurados_se_pide_y_bloquea_sin_respuesta(self):
        self.fallar(2)
        self.assertContains(self.client.get("/login/"), "Verificación de seguridad")
        r = self.client.post("/login/", {"username": "op", "password": "Clave-Segura-123"})   # clave correcta, sin CAPTCHA
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_con_la_respuesta_correcta_entra(self):
        self.fallar(2)
        r = self.client.post("/login/", {"username": "op", "password": "Clave-Segura-123", "captcha": self.respuesta()})
        self.assertEqual(r.status_code, 302)

    def test_desactivado_con_cero(self):
        cfg = ConfiguracionSeguridad.obtener()
        cfg.captcha_tras_fallos = 0
        cfg.save()
        self.fallar(3)
        self.assertNotContains(self.client.get("/login/"), "Verificación de seguridad")

    def test_umbral_debe_ser_menor_que_los_intentos(self):
        from django.core.exceptions import ValidationError
        cfg = ConfiguracionSeguridad.obtener()
        cfg.captcha_tras_fallos = cfg.max_intentos_login
        with self.assertRaises(ValidationError):
            cfg.full_clean()

    def test_el_captcha_fallido_cuenta_para_el_bloqueo(self):
        n = ConfiguracionSeguridad.obtener().max_intentos_login
        self.fallar(2)
        for _ in range(n):
            self.client.get("/login/")
            self.client.post("/login/", {"username": "op", "password": "x", "captcha": "0"})
        self.assertTrue(NotificacionBloqueo.objects.filter(usuario="op").exists())


class PaginaAccesoDenegadoTests(BaseEv4):
    def test_403_propio_explica_el_rol(self):
        self.client.force_login(self.op)
        r = self.client.get("/comparar/")
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "Acceso denegado", status_code=403)
        self.assertContains(r, "Operador", status_code=403)
        self.assertContains(r, "v1.5.0", status_code=403)          # misma plantilla base: pie con versión


class UsuariosYRolesTests(BaseEv4):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.adm = User.objects.create_user("adm", password="Clave-Segura-123", is_staff=True)
        cls.adm.groups.add(Group.objects.get(name="Administrador"))

    def test_solo_el_administrador_ve_la_pantalla(self):
        for u in (self.op, self.sup):
            self.client.force_login(u)
            self.assertEqual(self.client.get("/roles/").status_code, 403)
        self.client.force_login(self.adm)
        self.assertEqual(self.client.get("/roles/").status_code, 200)

    def test_matriz_sale_de_los_permisos_reales(self):
        self.client.force_login(self.adm)
        r = self.client.get("/roles/")
        fila = {f["codigo"]: f["celdas"] for g in r.context["matriz"] for f in g["filas"]}
        # columnas: Operador, Supervisor, Calidad, Administrador
        self.assertEqual(fila["trefilado.desbloquear_usuario"], [False, True, False, True])
        self.assertEqual(fila["trefilado.ver_historico_completo"], [False, True, True, True])
        self.assertEqual(fila["trefilado.change_receta"], [False, False, False, True])
        self.assertEqual(fila["trefilado.add_accionoperador"], [True, True, False, True])

    def test_un_cambio_de_permiso_se_refleja_al_instante(self):
        from django.contrib.auth.models import Permission
        g = Group.objects.get(name="Calidad")
        g.permissions.add(Permission.objects.get(codename="desbloquear_usuario"))
        self.client.force_login(self.adm)
        r = self.client.get("/roles/")
        fila = {f["codigo"]: f["celdas"] for gr in r.context["matriz"] for f in gr["filas"]}
        self.assertTrue(fila["trefilado.desbloquear_usuario"][2])

    def test_lista_usuarios_con_su_rol_y_menu(self):
        self.client.force_login(self.adm)
        r = self.client.get("/roles/")
        self.assertContains(r, "Usuarios y roles")
        self.assertContains(r, "Supervisor")
        self.assertIn(self.op, r.context["usuarios"])

    def test_enlace_administracion_usa_la_ruta_configurada(self):
        self.client.force_login(self.adm)
        from django.urls import reverse
        self.assertContains(self.client.get("/roles/"), f'href="{reverse("admin:index")}"')
