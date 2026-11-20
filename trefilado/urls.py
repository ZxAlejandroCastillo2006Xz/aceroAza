from django.urls import path
from . import views_recetas

from . import views

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    path("historico/", views.historico_view, name="historico"),
    path("turno/", views.turno_view, name="turno"),
    path("mantenimiento/", views.mantenimiento_view, name="mantenimiento"),
    path("api/alarmas/<int:alarma_id>/acuse/", views.acusar_alarma_api, name="api_acuse"),
    path("informe/", views.informe_view, name="informe"),
    path("informe/exportar.csv", views.informe_csv, name="informe_csv"),
    path("inspecciones/<int:pk>/", views.inspeccion_detalle, name="inspeccion_detalle"),
    path("api/inspeccion/", views.registrar_inspeccion_api, name="api_inspeccion"),
    path("api/historico/", views.api_historico, name="api_historico"),
    path("api/alarmas/<int:alarma_id>/atender/", views.atender_alarma_api, name="api_atender_alarma"),
    path("api/inspecciones/<int:inspeccion_id>/accion/", views.registrar_accion_api, name="api_accion"),
    path("api/notificaciones/", views.api_notificaciones, name="api_notificaciones"),
    path("api/notificaciones/<int:notificacion_id>/leer/", views.leer_notificacion_api, name="api_leer_notificacion"),
    path("salud/", views.salud, name="salud"),
    path("recetas/", views_recetas.RecetaList.as_view(), name="receta_list"),
    path("recetas/nueva/", views_recetas.RecetaCreate.as_view(), name="receta_create"),
    path("recetas/<int:pk>/editar/", views_recetas.RecetaUpdate.as_view(), name="receta_update"),
    path("recetas/<int:pk>/borrar/", views_recetas.RecetaDelete.as_view(), name="receta_delete"),
]
