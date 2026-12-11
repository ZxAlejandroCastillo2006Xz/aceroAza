"""Pruebas del filtro mejorado del histórico y de la comparación de trabajadores en períodos distintos."""
from datetime import datetime

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from .models import EventoAuditoria, Inspeccion, Lote, Receta


class ComparacionTrabajadoresTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("crear_roles", verbosity=0)
        cls.sup = User.objects.create_user("sup", password="x-Clave-123", is_staff=True)
        cls.sup.groups.add(Group.objects.get(name="Supervisor"))
        cls.op = User.objects.create_user("op", password="x-Clave-123")
        cls.op.groups.add(Group.objects.get(name="Operador"))
        cls.receta = Receta.objects.create(nombre="R1", espesor_mm=5.5, materialidad="SAE 1008", limite_min=10, limite_max=20)
        cls.otra = Receta.objects.create(nombre="R2", espesor_mm=8, materialidad="SAE 1010", limite_min=30, limite_max=40)
        lote, lote2 = (Lote.objects.create(id_lote="L1", receta=cls.receta), Lote.objects.create(id_lote="L2", receta=cls.otra))
        cls.juan = User.objects.create_user("juan", first_name="Juan", is_active=False)   # extrabajador
        cls.pepe = User.objects.create_user("pepe", first_name="Pepe")

        def crear(op, anio, mes, aprobados, rechazados, lt=lote):
            for k in range(aprobados + rechazados):
                Inspeccion.objects.create(lote=lt, id_batch=f"{lt.id_lote}-{k:02d}", angulo_medido=15 if k < aprobados else 25,
                                          estado="APROBADO" if k < aprobados else "RECHAZADO", operador=op,
                                          fecha_hora=timezone.make_aware(datetime(anio, mes, 1 + k % 28, 10)))
        crear(cls.juan, 2019, 10, 6, 4)        # 40 % de error
        crear(cls.pepe, 2026, 6, 9, 1)         # 10 % de error
        crear(cls.pepe, 2026, 6, 2, 0, lote2)  # otra receta en el mismo período

    def setUp(self):
        self.client.force_login(self.sup)

    def url(self, **kw):
        base = {"a_op": self.juan.pk, "a_desde": "2019-10-01", "a_hasta": "2019-10-31",
                "b_op": self.pepe.pk, "b_desde": "2026-06-01", "b_hasta": "2026-06-30"}
        base.update(kw)
        return "/comparar/?" + "&".join(f"{k}={v}" for k, v in base.items())

    def test_compara_periodos_distintos(self):
        r = self.client.get(self.url())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["a"]["total"], 10)
        self.assertEqual(r.context["a"]["tasa_error"], 40.0)
        self.assertEqual(r.context["b"]["total"], 12)
        self.assertIn("Pepe", r.context["comp"]["conclusion"])

    def test_extrabajador_inactivo_aparece_en_la_lista(self):
        r = self.client.get("/comparar/")
        self.assertIn(self.juan, list(r.context["operadores"]))

    def test_filtro_por_receta_y_aviso_de_recetas_distintas(self):
        r = self.client.get(self.url())
        self.assertTrue(any("recetas distintas" in a for a in r.context["comp"]["avisos"]))
        r = self.client.get(self.url(receta=self.receta.pk))
        self.assertEqual(r.context["b"]["total"], 10)
        self.assertFalse(any("recetas distintas" in a for a in r.context["comp"]["avisos"]))

    def test_pocos_datos_no_concluye(self):
        r = self.client.get(self.url(a_desde="2019-10-01", a_hasta="2019-10-03"))
        self.assertIsNone(r.context["comp"]["conclusion"])

    def test_fechas_invertidas_e_invalidas_no_rompen(self):
        r = self.client.get(self.url(a_desde="2019-10-31", a_hasta="2019-10-01"))
        self.assertEqual(r.context["a"]["total"], 10)
        r = self.client.get(self.url(a_desde="no-es-fecha", b_op="99999"))
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context["comp"])

    def test_operador_sin_permiso_recibe_403(self):
        self.client.force_login(self.op)
        self.assertEqual(self.client.get(self.url()).status_code, 403)

    def test_historico_filtra_por_operador_y_receta(self):
        r = self.client.get(f"/historico/?operador={self.pepe.pk}")
        self.assertEqual(r.context["pagina"].paginator.count, 12)
        r = self.client.get(f"/historico/?operador={self.pepe.pk}&receta={self.otra.pk}")
        self.assertEqual(r.context["pagina"].paginator.count, 2)
        self.assertContains(r, "Pepe")                 # columna Operador
        r = self.client.get("/historico/?operador=abc&receta=xyz")
        self.assertEqual(r.status_code, 200)

    def test_exporta_csv_con_los_mismos_numeros(self):
        r = self.client.get("/comparar/exportar.csv?" + self.url().split("?", 1)[1])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8")
        texto = r.content.decode("utf-8-sig")
        self.assertIn("Tasa de error (rechazo);40;", texto)          # coma decimal y número sin comillas
        self.assertIn("Juan", texto)
        self.assertIn("Conclusión", texto)
        self.assertTrue(EventoAuditoria.objects.filter(evento="EXPORTACION").exists())

    def test_csv_sin_trabajadores_vuelve_a_la_pantalla(self):
        self.assertEqual(self.client.get("/comparar/exportar.csv").status_code, 302)

    def test_csv_operador_sin_permiso_403(self):
        self.client.force_login(self.op)
        self.assertEqual(self.client.get("/comparar/exportar.csv?" + self.url().split("?", 1)[1]).status_code, 403)

    def test_pantalla_ofrece_imprimir_y_csv(self):
        r = self.client.get(self.url())
        self.assertContains(r, "Imprimir / guardar PDF")
        self.assertContains(r, "/comparar/exportar.csv?")
