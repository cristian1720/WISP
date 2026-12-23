from django.contrib.auth import views as auth
from django.urls import include, path

urlpatterns = [
    path("cuenta/entrar/", auth.LoginView.as_view(redirect_authenticated_user=True), name="login"),
    path("cuenta/salir/", auth.LogoutView.as_view(), name="logout"),
    path(
        "cuenta/clave/",
        auth.PasswordChangeView.as_view(
            template_name="registration/clave.html", success_url="/ajustes/"
        ),
        name="clave",
    ),
    path("", include("gestion.urls")),
]
