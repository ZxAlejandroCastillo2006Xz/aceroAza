from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from trefilado.views import LoginConCookie

admin.site.site_header = "Aceros AZA · Administración"
admin.site.site_title = "AZA Admin"
admin.site.index_title = "Panel de gestión"

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("login/", LoginConCookie.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", include("trefilado.urls")),
]
