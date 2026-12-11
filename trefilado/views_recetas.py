"""CRUD de recetas (límites de ángulo por tipo de alambrón) sobre la base de datos en la nube.

Reglas:
  * Cada operación exige su permiso de Django (view/add/change/delete_receta). El rol Administrador los
    tiene todos; el Supervisor solo ve (ver crear_roles).
  * No se puede borrar una receta que ya usan lotes (on_delete=PROTECT): se informa en vez de dar error 500.
  * Cada alta, cambio o baja queda en la bitácora de auditoría.
"""
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db.models import Count
from django.db.models.deletion import ProtectedError
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from .models import Receta
from .seguridad import ip_cliente, registrar_evento

CAMPOS = ["codigo", "nombre", "espesor_mm", "materialidad", "rendimiento_palanquilla_m",
          "limite_min", "angulo_ideal", "limite_max"]


class _Permiso(PermissionRequiredMixin):
    """Sin sesión -> pantalla de login; con sesión pero sin permiso -> 403."""

    def handle_no_permission(self):
        self.raise_exception = self.request.user.is_authenticated
        return super().handle_no_permission()


class RecetaList(_Permiso, ListView):
    permission_required = "trefilado.view_receta"
    template_name = "trefilado/receta_list.html"

    def get_queryset(self):
        return Receta.objects.annotate(n_lotes=Count("lotes"))

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        u = self.request.user
        ctx.update(puede_crear=u.has_perm("trefilado.add_receta"), puede_editar=u.has_perm("trefilado.change_receta"),
                   puede_borrar=u.has_perm("trefilado.delete_receta"))
        return ctx


class RecetaCreate(_Permiso, CreateView):
    permission_required = "trefilado.add_receta"
    model = Receta
    fields = CAMPOS
    template_name = "trefilado/receta_form.html"
    success_url = reverse_lazy("receta_list")

    def form_valid(self, form):
        resp = super().form_valid(form)
        registrar_evento("RECETA_CREADA", self.request.user.get_username(), ip_cliente(self.request), f"receta={self.object.pk} {self.object.nombre}")
        messages.success(self.request, f"Receta «{self.object.nombre}» creada.")
        return resp


class RecetaUpdate(_Permiso, UpdateView):
    permission_required = "trefilado.change_receta"
    model = Receta
    fields = CAMPOS
    template_name = "trefilado/receta_form.html"
    success_url = reverse_lazy("receta_list")

    def form_valid(self, form):
        resp = super().form_valid(form)
        registrar_evento("RECETA_EDITADA", self.request.user.get_username(), ip_cliente(self.request),
                         f"receta={self.object.pk} campos={','.join(form.changed_data)}")
        messages.success(self.request, f"Receta «{self.object.nombre}» actualizada.")
        return resp


class RecetaDelete(_Permiso, DeleteView):
    permission_required = "trefilado.delete_receta"
    model = Receta
    template_name = "trefilado/receta_confirm_delete.html"
    success_url = reverse_lazy("receta_list")

    def form_valid(self, form):
        receta = self.get_object()
        try:
            resp = super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, f"No se puede borrar «{receta.nombre}»: hay lotes que la usan.")
            return redirect("receta_list")
        registrar_evento("RECETA_BORRADA", self.request.user.get_username(), ip_cliente(self.request), f"receta={receta.pk} {receta.nombre}")
        messages.success(self.request, f"Receta «{receta.nombre}» borrada.")
        return resp
