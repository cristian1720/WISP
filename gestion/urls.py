from django.urls import path

from .views import clientes, facturas, general, recordatorios, soportes

urlpatterns = [
    path("", general.inicio, name="inicio"),
    path("ajustes/", general.ajustes, name="ajustes"),
    path("clientes/", clientes.lista, name="clientes"),
    path("clientes/nuevo/", clientes.editar, name="cliente_nuevo"),
    path("clientes/importar/", clientes.importar, name="importar"),
    path("clientes/importar/revisar/", clientes.importar_revisar, name="importar_revisar"),
    path("clientes/importar/plantilla/", clientes.plantilla, name="importar_plantilla"),
    path("clientes/<int:pk>/", clientes.detalle, name="cliente"),
    path("clientes/<int:pk>/editar/", clientes.editar, name="cliente_editar"),
    path("planes/", clientes.planes, name="planes"),
    path("planes/nuevo/", clientes.editar_plan, name="plan_nuevo"),
    path("planes/<int:pk>/", clientes.editar_plan, name="plan_editar"),
    path("facturas/", facturas.lista, name="facturas"),
    path("facturas/generar/", facturas.generar, name="generar"),
    path("facturas/<int:pk>/", facturas.detalle, name="factura"),
    path("facturas/<int:pk>/editar/", facturas.editar, name="factura_editar"),
    path("facturas/<int:pk>/anular/", facturas.anular, name="factura_anular"),
    path("pagos/", facturas.pagos, name="pagos"),
    path("soportes/", soportes.lista, name="soportes"),
    path("soportes/<int:pk>/", soportes.detalle, name="soporte"),
    path("soportes/<int:pk>/foto/", soportes.foto, name="soporte_foto"),
    path("soportes/<int:pk>/descartar/", soportes.descartar, name="soporte_descartar"),
    path("recordatorios/", recordatorios.lista, name="recordatorios"),
    path("recordatorios/textos/", recordatorios.textos, name="recordatorios_textos"),
    path("recordatorios/suspension/", recordatorios.suspension, name="suspension"),
    path(
        "recordatorios/suspension/<int:pk>/",
        recordatorios.suspension_cliente,
        name="suspension_cliente",
    ),
    path("recordatorios/factura/<int:pk>/", recordatorios.enviar, name="recordatorio_enviar"),
    path("recordatorios/<int:pk>/deshacer/", recordatorios.deshacer, name="recordatorio_deshacer"),
    path("pagos/<int:pk>/anular/", facturas.anular_pago, name="pago_anular"),
]
