from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse


class RolCalidadTests(TestCase):
    """Perfil Calidad: audita (histórico, informe, recetas en lectura) sin operar la línea."""

    def setUp(self):
        call_command("crear_roles")
        self.u = User.objects.create_user("cal", password="x" * 12)
        self.u.groups.add(Group.objects.get(name="Calidad"))
        self.client.force_login(self.u)

    def test_ve_historico_e_informe(self):
        self.assertEqual(self.client.get(reverse("historico")).status_code, 200)
        self.assertEqual(self.client.get(reverse("informe")).status_code, 200)

    def test_no_puede_operar_ni_editar_recetas(self):
        self.assertEqual(self.client.get(reverse("receta_create")).status_code, 403)
        self.assertFalse(self.u.has_perm("trefilado.add_accionoperador"))
        self.assertFalse(self.u.has_perm("trefilado.add_turno"))
