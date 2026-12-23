from datetime import datetime

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from ..forms import FacturaForm, FiltroFacturas, FiltroPagos, GenerarForm, MesForm, PagoForm
from ..models import Factura, Pago
from ..servicios import correccion, cortes, facturacion
from ..servicios import pagos as servicio_pagos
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
                cortes.al_cambiar_deuda(factura.cliente)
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
        cortes.al_cambiar_deuda(factura.cliente)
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
        cortes.al_cambiar_deuda(factura.cliente)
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
        {"filtro": filtro, "pagina": paginar(request, consulta), "total": total,
         "por_corregir": len(correccion.pendientes())},
    )


def corregir_pagos(request):
    """Lista los pagos que quedaron como adelantos por error y los mueve a meses atrasados."""
    if request.method == "POST":
        try:
            elegidos = {
                int(pk): datetime.strptime(request.POST.get(f"desde_{pk}", ""), "%Y-%m").date()
                for pk in request.POST.getlist("cliente")
            }
        except ValueError:
            elegidos = {}
        if not elegidos:
            messages.error(request, "Marca al menos un cliente para corregir.")
            return redirect("pagos_corregir")
        copia = correccion.respaldar()
        try:
            corregidos = correccion.aplicar(elegidos, "fecha_limite" in request.POST)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            mensaje = f"Pagos corregidos de {corregidos} cliente{'s' if corregidos != 1 else ''}."
            if copia:
                mensaje += f" Antes se guardó una copia de tus datos: {copia.name}."
            messages.success(request, mensaje)
        return redirect("pagos_corregir")
    lista = correccion.pendientes()
    return render(
        request,
        "gestion/pagos_corregir.html",
        {
            "correcciones": lista,
            "ultimo": f"{facturacion.mes_por_facturar():%Y-%m}",
            "datos": {
                c.cliente.pk: {
                    "total": c.total,
                    "meses": [[f"{p:%Y-%m}", libre] for p, (_, libre) in c.meses.items()],
                }
                for c in lista
            },
        },
    )


@require_POST
def anular_pago(request, pk):
    pago = get_object_or_404(Pago, pk=pk)
    partes = servicio_pagos.anular(pago)
    mensaje = "Pago anulado."
    if partes > 1:
        mensaje = f"Pago anulado completo, en las {partes} facturas que cubría."
    if pago.soporte_id:
        mensaje += " Su soporte vuelve a quedar por confirmar."
    messages.success(request, mensaje)
    return redirect(pago.factura)
