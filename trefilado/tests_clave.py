"""Pruebas de la recuperación de contraseña con aprobación del Supervisor o Administrador (ISO/IEC 27001, 5.17)."""
import re
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from .models import EventoAuditoria, SolicitudRestablecimiento as Sol

CLAVE = "Clave-Segura-123"
NUEVA = "Trefilado-Nueva-2026"


class BaseClave(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("crear_roles", verbosity=0)

        def usuario(nombre, grupo, **extra):
            u = User.objects.create_user(nombre, password=CLAVE, email=f"{nombre}@aza.cl", **extra)
            u.groups.add(Group.objects.get(name=grupo))
            return u
        cls.op = usuario("operador1", "Operador")
        cls.sup = usuario("supervisor", "Supervisor")
        cls.sup2 = usuario("supervisor2", "Supervisor")
        cls.adm = usuario("admin_aza", "Administrador", is_staff=True)

    def setUp(self):
        cache.clear()

    def resolver(self, url):
        """Abre el formulario y resuelve la suma del CAPTCHA como lo haría una persona."""
        r = self.client.get(url)
        a, b = map(int, re.search(r"(\d+) \+ (\d+)", r.context["pregunta_captcha"]).groups())
        return str(a + b)

    def solicitar(self, usuario="operador1", captcha=None):
        respuesta = self.resolver("/recuperar/")
        return self.client.post("/recuperar/", {"usuario": usuario, "captcha": captcha or respuesta})

    def aprobar(self, aprobador, solicitud):
        self.client.force_login(aprobador)
        r = self.client.post(f"/solicitudes-clave/{solicitud.pk}/aprobar/")
        self.client.logout()
        return r

    def usar(self, codigo, usuario="operador1", clave=NUEVA):
        respuesta = self.resolver("/recuperar/codigo/")
        return self.client.post("/recuperar/codigo/", {"usuario": usuario, "codigo": codigo, "clave1": clave,
                                                       "clave2": clave, "captcha": respuesta})


class SolicitudTests(BaseClave):
    def test_login_muestra_enlace(self):
        self.assertContains(self.client.get("/login/"), "¿Olvidaste tu contraseña?")

    def test_crea_solicitud_avisa_y_audita(self):
        r = self.solicitar()
        self.assertRedirects(r, "/recuperar/enviada/")
        s = Sol.objects.get(usuario=self.op)
        self.assertEqual(s.estado, Sol.PENDIENTE)
        self.assertTrue(EventoAuditoria.objects.filter(evento="CLAVE_SOLICITADA", usuario="operador1").exists())
        self.assertEqual(len(mail.outbox), 1)
        destinatarios = set(mail.outbox[0].to)
        self.assertTrue({"supervisor@aza.cl", "admin_aza@aza.cl"} <= destinatarios)
        self.assertNotIn("operador1@aza.cl", destinatarios)

    def test_usuario_inexistente_misma_respuesta_sin_solicitud(self):
        self.assertRedirects(self.solicitar("no-existe"), "/recuperar/enviada/")
        self.assertFalse(Sol.objects.exists())

    def test_captcha_incorrecto_no_crea(self):
        r = self.solicitar(captcha="999")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Sol.objects.exists())

    def test_no_duplica_solicitud_abierta(self):
        self.solicitar()
        self.solicitar()
        self.assertEqual(Sol.objects.filter(usuario=self.op).count(), 1)

    def test_limite_por_ip(self):
        for nombre in ["supervisor", "supervisor2", "admin_aza", "operador1", "x1", "x2", "x3"]:
            self.solicitar(nombre)
        self.assertLessEqual(Sol.objects.count(), 4)


class AprobacionTests(BaseClave):
    def setUp(self):
        super().setUp()
        self.s = Sol.objects.create(usuario=self.op)

    def test_operador_no_ve_solicitudes(self):
        self.client.force_login(self.op)
        self.assertEqual(self.client.get("/solicitudes-clave/").status_code, 403)

    def test_supervisor_ve_pendientes_y_menu(self):
        self.client.force_login(self.sup)
        r = self.client.get("/solicitudes-clave/")
        self.assertContains(r, "operador1")
        self.assertContains(r, "Solicitudes de clave")

    def test_aprobar_muestra_codigo_una_vez_y_guarda_solo_hash(self):
        r = self.aprobar(self.sup, self.s)
        codigo = r.context["codigo"]
        self.assertRegex(codigo, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.s.refresh_from_db()
        self.assertEqual(self.s.estado, Sol.APROBADA)
        self.assertEqual(self.s.resuelta_por, self.sup)
        self.assertNotIn(codigo.replace("-", ""), self.s.codigo_hash)
        self.assertEqual(len(self.s.codigo_hash), 64)
        self.assertTrue(EventoAuditoria.objects.filter(evento="CLAVE_APROBADA", usuario="supervisor").exists())

    def test_no_aprueba_su_propia_solicitud(self):
        propia = Sol.objects.create(usuario=self.sup)
        self.assertEqual(self.aprobar(self.sup, propia).status_code, 403)

    def test_supervisor_no_aprueba_a_un_administrador(self):
        del_admin = Sol.objects.create(usuario=self.adm)
        self.assertEqual(self.aprobar(self.sup, del_admin).status_code, 403)
        self.assertEqual(self.aprobar(self.sup2, del_admin).status_code, 403)
        adm2 = User.objects.create_user("admin2", password=CLAVE, is_staff=True)
        adm2.groups.add(Group.objects.get(name="Administrador"))
        self.assertEqual(self.aprobar(adm2, del_admin).status_code, 200)

    def test_rechazar(self):
        self.client.force_login(self.sup)
        self.client.post(f"/solicitudes-clave/{self.s.pk}/rechazar/")
        self.s.refresh_from_db()
        self.assertEqual(self.s.estado, Sol.RECHAZADA)
        self.assertTrue(EventoAuditoria.objects.filter(evento="CLAVE_RECHAZADA").exists())

    def test_no_se_aprueba_dos_veces(self):
        self.aprobar(self.sup, self.s)
        r = self.aprobar(self.sup2, self.s)
        self.assertEqual(r.status_code, 302)


class UsoCodigoTests(BaseClave):
    def setUp(self):
        super().setUp()
        self.s = Sol.objects.create(usuario=self.op)
        self.codigo = self.aprobar(self.sup, self.s).context["codigo"]

    def test_restablece_y_permite_ingresar(self):
        r = self.usar(self.codigo.lower())          # acepta minúsculas y sin importar el guion
        self.assertRedirects(r, "/login/")
        self.s.refresh_from_db()
        self.assertEqual(self.s.estado, Sol.USADA)
        self.assertTrue(User.objects.get(pk=self.op.pk).check_password(NUEVA))
        self.assertTrue(EventoAuditoria.objects.filter(evento="CLAVE_RESTABLECIDA", usuario="operador1").exists())

    def test_codigo_de_un_solo_uso(self):
        self.usar(self.codigo)
        r = self.usar(self.codigo, clave="Otra-Clave-Segura-99")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(User.objects.get(pk=self.op.pk).check_password(NUEVA))

    def test_codigo_vencido(self):
        Sol.objects.filter(pk=self.s.pk).update(codigo_vence=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.usar(self.codigo).status_code, 200)
        self.assertTrue(User.objects.get(pk=self.op.pk).check_password(CLAVE))
        self.s.refresh_from_db()
        self.assertEqual(self.s.estado, Sol.VENCIDA)

    def test_cinco_codigos_errados_vencen_la_solicitud(self):
        for _ in range(5):
            self.usar("AAAA-AAAA")
        self.s.refresh_from_db()
        self.assertEqual(self.s.estado, Sol.VENCIDA)
        self.assertEqual(self.usar(self.codigo).status_code, 200)
        self.assertTrue(User.objects.get(pk=self.op.pk).check_password(CLAVE))

    def test_codigo_de_otro_usuario_no_sirve(self):
        self.assertEqual(self.usar(self.codigo, usuario="supervisor2").status_code, 200)
        self.assertTrue(User.objects.get(pk=self.sup2.pk).check_password(CLAVE))

    def test_clave_debil_rechazada(self):
        r = self.usar(self.codigo, clave="123")
        self.assertEqual(r.status_code, 200)
        self.s.refresh_from_db()
        self.assertEqual(self.s.estado, Sol.APROBADA)

    def test_requiere_captcha(self):
        self.client.get("/recuperar/codigo/")
        r = self.client.post("/recuperar/codigo/", {"usuario": "operador1", "codigo": self.codigo,
                                                    "clave1": NUEVA, "clave2": NUEVA, "captcha": "999"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(User.objects.get(pk=self.op.pk).check_password(CLAVE))

    def test_matriz_de_roles_muestra_la_capacidad(self):
        self.client.force_login(self.adm)
        self.assertContains(self.client.get("/roles/"), "Aprobar restablecimiento de contraseña")
