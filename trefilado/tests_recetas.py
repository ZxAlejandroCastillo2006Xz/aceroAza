"""Pruebas del CRUD de recetas (permisos por rol, validación, integridad y auditoría)."""
from .models import EventoAuditoria, Lote, Receta
from .tests import Base

DATOS = {"nombre": "Alambrón 6 mm", "espesor_mm": "6.00", "materialidad": "SAE 1010", "limite_min": "8", "limite_max": "18"}


class RecetaCrudTests(Base):
    def test_sin_sesion_va_al_login(self):
        r = self.client.get("/recetas/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])

    def test_operador_no_entra(self):
        self.entrar("op")
        self.assertEqual(self.client.get("/recetas/").status_code, 403)

    def test_supervisor_solo_ve(self):
        self.entrar("sup")
        r = self.client.get("/recetas/")
        self.assertContains(r, "R1")
        self.assertNotContains(r, "Nueva receta")
        self.assertEqual(self.client.get("/recetas/nueva/").status_code, 403)
        self.assertEqual(self.client.post("/recetas/nueva/", DATOS).status_code, 403)
        self.assertEqual(self.client.post(f"/recetas/{self.receta.pk}/borrar/").status_code, 403)

    def test_administrador_crea_edita_y_borra_con_auditoria(self):
        self.entrar("adm")
        self.assertEqual(self.client.post("/recetas/nueva/", DATOS).status_code, 302)
        nueva = Receta.objects.get(nombre="Alambrón 6 mm")
        self.assertTrue(EventoAuditoria.objects.filter(evento="RECETA_CREADA").exists())
        self.client.post(f"/recetas/{nueva.pk}/editar/", {**DATOS, "limite_max": "19"})
        nueva.refresh_from_db()
        self.assertEqual(nueva.limite_max, 19)
        self.assertTrue(EventoAuditoria.objects.filter(evento="RECETA_EDITADA", detalle__contains="limite_max").exists())
        self.client.post(f"/recetas/{nueva.pk}/borrar/")
        self.assertFalse(Receta.objects.filter(pk=nueva.pk).exists())
        self.assertTrue(EventoAuditoria.objects.filter(evento="RECETA_BORRADA").exists())

    def test_limites_invertidos_se_rechazan(self):
        self.entrar("adm")
        r = self.client.post("/recetas/nueva/", {**DATOS, "limite_min": "20", "limite_max": "10"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "El límite mínimo debe ser menor")
        self.assertFalse(Receta.objects.filter(nombre="Alambrón 6 mm").exists())

    def test_nombre_duplicado_se_rechaza(self):
        self.entrar("adm")
        r = self.client.post("/recetas/nueva/", {**DATOS, "nombre": "R1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Receta.objects.filter(nombre="R1").count(), 1)

    def test_no_borra_receta_con_lotes(self):
        self.entrar("adm")
        r = self.client.post(f"/recetas/{self.receta.pk}/borrar/", follow=True)
        self.assertEqual(r.status_code, 200)                        # nunca 500
        self.assertContains(r, "hay lotes que la usan")
        self.assertTrue(Receta.objects.filter(pk=self.receta.pk).exists())
        self.assertTrue(Lote.objects.filter(pk=self.lote.pk).exists())
