from datetime import date

from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from ..servicios import facturacion, panel


@require_GET
def estado(request):
    """Todos los clientes activos en una página, para filtrarlos sin recargar."""
    cuentas = panel.cuentas()
    grupos = panel.agrupar(cuentas)
    ver = request.GET.get("ver", "")
    if ver not in {panel.DEBE, *(grupo.clave for grupo in grupos)}:
        ver = ""
    morosos = [grupo for grupo in grupos if grupo.clave.startswith(panel.DEBE)]
    ultimo_mes = facturacion.mes_por_facturar()
    return render(
        request,
        "gestion/estado.html",
        {
            "cuentas": cuentas,
            "grupos": grupos,
            "ver": ver,
            "deben": {
                "cantidad": sum(grupo.cantidad for grupo in morosos),
                "total": sum(grupo.total for grupo in morosos),
            },
            "ultimo_mes": ultimo_mes,
            "sin_facturar": len(facturacion.proponer(ultimo_mes).facturas),
        },
    )


@require_GET
def ingresos(request):
    anios = panel.anios_con_pagos()
    pedido = request.GET.get("anio", "")
    anio = int(pedido) if pedido in map(str, anios) else anios[0]
    hasta = min(date(anio, 12, 1), timezone.localdate().replace(day=1))
    return render(
        request,
        "gestion/ingresos.html",
        {"anios": anios, "anio": anio, "ingresos": panel.ingresos(date(anio, 1, 1), hasta)},
    )
