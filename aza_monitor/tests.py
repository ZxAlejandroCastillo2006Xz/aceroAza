from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings


@override_settings(SECURE_SSL_REDIRECT=False)
class TemaAdminTests(TestCase):
    def test_el_admin_carga_el_tema(self):
        self.assertIsNotNone(finders.find("trefilado/admin.css"))
        u = User.objects.create_superuser("root_t", password="x-Clave-123")
        self.client.force_login(u)
        html = self.client.get("/admin/").content.decode()
        self.assertIn("trefilado/admin.css", html)
        self.assertIn("aza-logo", html)
        self.assertIn("Aceros AZA", html)

    def test_la_pagina_de_login_del_admin_tambien(self):
        html = self.client.get("/admin/login/").content.decode()
        self.assertIn("trefilado/admin.css", html)
