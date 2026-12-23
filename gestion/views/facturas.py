from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from ..forms import FacturaForm, FiltroFacturas, FiltroPagos, GenerarForm, MesForm, PagoForm
from ..models import Factura, Pago
from ..servicios import facturacion
from .comun import paginar


def _factura(pk):
    return get_object_or_404(
        Factura.objects.con_saldo().select_related("cliente", "cliente__plan"), pk=pk
    )


@require_GET
def lista(request):
    filtro = FiltroFacturas(request.GET)
    facturas = filtro.aplicar(Factura.objects.con_saldo().select_related("cliente"))
    return render(
        request, "gestion/facturas.html", {"filtro": filtro, "pagina": paginar(request, facturas)}
    )


def generar(request):
    """GET muestra qué se facturaría en el mes elegido; POST lo guarda."""
    if request.method == "POST":
        form = GenerarForm(request.POST)
        if form.is_valid():
            mes = form.cleaned_data["mes"]
            creadas = facturacion.generar(mes, form.cleaned_data["vencimiento"])
            messages.success(
                request, f"Facturas creadas para {facturacion.nombre_mes(mes)}: {creadas}."
            )
            return redirect(f"/facturas/?mes={mes:%Y-%m}")
    else:
        eleccion = MesForm(request.GET)
        if eleccion.is_valid():
            mes = eleccion.cleaned_data["mes"]
        else:
            mes = facturacion.mes_por_facturar()
        form = GenerarForm(
            {"mes": f"{mes:%Y-%m}", "vencimiento": facturacion.vencimiento_sugerido(mes)}
        )

    form.is_valid()
    mes = form.cleaned_data.get("mes")
    propuesta = facturacion.proponer(mes) if mes else None
    return render(request, "gestion/generar.html", {"form": form, "propuesta": propuesta})


def detalle(request, pk):
    """Muestra la factura y registra pagos."""
    factura = _factura(pk)
    if request.method == "POST":
        form = PagoForm(request.POST)
        if form.is_valid():
            pago = form.save(commit=False)
            pago.registrado_por = request.user
            try:
                facturacion.registrar_pago(pago, pk)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, "Pago registrado.")
                return redirect(factura)
    else:
        form = PagoForm(initial={"valor": factura.saldo, "fecha": timezone.localdate()})
    return render(
        request,
        "gestion/factura.html",
        {
            "factura": factura,
            "form": form,
            "pagos": factura.pagos.select_related("registrado_por"),
            "recibe_pagos": not factura.anulada and factura.saldo > 0,
        },
    )


def editar(request, pk):
    factura = _factura(pk)
    form = FacturaForm(request.POST or None, instance=factura)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Factura guardada.")
        return redirect(factura)
    return render(
        request,
        "gestion/formulario.html",
        {
            "form": form,
            "titulo": f"Editar factura {factura.numero}",
            "volver": factura.get_absolute_url(),
        },
    )


@require_POST
@transaction.atomic
def anular(request, pk):
    """Anula la factura, o la reactiva si ya estaba anulada."""
    get_object_or_404(Factura.objects.select_for_update(), pk=pk)
    factura = _factura(pk)
    if not factura.anulada and factura.pagado:
        messages.error(request, "Primero anula los pagos de esta factura.")
    else:
        factura.anulada = not factura.anulada
        factura.save(update_fields=["anulada"])
        messages.success(
            request, "Factura anulada." if factura.anulada else "Factura reactivada."
        )
    return redirect(factura)


@require_GET
def pagos(request):
    datos = request.GET if request.GET else {"mes": f"{timezone.localdate():%Y-%m}"}
    filtro = FiltroPagos(datos)
    consulta = filtro.aplicar(Pago.objects.select_related("factura__cliente"))
    total = consulta.filter(anulado=False).aggregate(total=Sum("valor"))["total"]
    return render(
        request,
        "gestion/pagos.html",
        {"filtro": filtro, "pagina": paginar(request, consulta), "total": total},
    )


@require_POST
def anular_pago(request, pk):
    pago = get_object_or_404(Pago, pk=pk)
    if pago.soporte_id:
        # Un soporte puede cubrir varias facturas y se anula completo.
        pago.soporte.pagos.update(anulado=True)
        messages.success(request, "Pago anulado. Su soporte vuelve a quedar por confirmar.")
    else:
        Pago.objects.filter(pk=pk).update(anulado=True)
        messages.success(request, "Pago anulado. El valor vuelve a quedar pendiente.")
    return redirect(pago.factura)
