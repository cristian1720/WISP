from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from ..forms import TextosForm
from ..models import Cliente, Configuracion, Factura, Recordatorio, Soporte
from ..servicios import cortes, recordatorios
from ..servicios.router import conectar
from .comun import paginar


@require_GET
def lista(request):
    ver_enviados = request.GET.get("ver") == "enviados"
    if ver_enviados:
        consulta = Recordatorio.objects.select_related("factura__cliente", "enviado_por")
    else:
        consulta = recordatorios.por_enviar()
    configuracion = Configuracion.actual()
    return render(
        request,
        "gestion/recordatorios.html",
        {
            "pagina": paginar(request, consulta),
            "ver_enviados": ver_enviados,
            "sin_empresa": configuracion.nombre_empresa == Configuracion.EMPRESA_INICIAL,
            "sin_medios": not configuracion.medios_pago,
        },
    )


@require_POST
def enviar(request, pk):
    """Anota el aviso y abre WhatsApp con el mensaje escrito. La persona lo envía."""
    factura = (
        Factura.objects.con_saldo()
        .por_estado(Factura.PENDIENTE)
        .select_related("cliente")
        .filter(pk=pk)
        .first()
    )
    if not factura:
        messages.error(request, "Esa factura ya no necesita aviso: está pagada, vencida o anulada.")
        return redirect("recordatorios")
    aviso = recordatorios.preparar(factura, Configuracion.actual())
    if not aviso.numero:
        messages.error(request, f"{factura.cliente} no tiene un número de WhatsApp válido.")
        return redirect("recordatorios")
    Recordatorio.objects.get_or_create(
        factura=factura,
        tipo=aviso.tipo,
        defaults={"texto": aviso.texto, "enviado_por": request.user},
    )
    return redirect(aviso.enlace)


@require_GET
def suspension(request):
    return render(
        request,
        "gestion/suspension.html",
        {
            "pagina": paginar(request, recordatorios.atrasados()),
            "simulado": conectar().simulado,
            "suspendidos": set(cortes.en_curso().values_list("cliente", flat=True)),
            "por_revisar": Cliente.objects.por_revisar().count(),
            "meses": Configuracion.actual().meses_suspension,
        },
    )


def suspension_cliente(request, pk):
    """Muestra la deuda para revisarla; POST anota el aviso y abre WhatsApp."""
    atraso = next((a for a in recordatorios.atrasados() if a.cliente.pk == pk), None)
    if not atraso:
        messages.info(request, "Ese cliente ya no está en la lista de suspensión.")
        return redirect("suspension")
    if request.method == "POST":
        if not atraso.numero:
            messages.error(request, f"{atraso.cliente} no tiene un número de WhatsApp válido.")
            return redirect("suspension_cliente", pk)
        Recordatorio.objects.update_or_create(
            factura=atraso.facturas[-1],
            tipo=Recordatorio.Tipo.SUSPENSION,
            defaults={"texto": atraso.texto, "enviado_por": request.user},
        )
        return redirect(atraso.enlace)
    return render(
        request,
        "gestion/suspension_cliente.html",
        {"atraso": atraso, "soportes": Soporte.por_estado(Soporte.PENDIENTE).count()},
    )


@require_POST
def deshacer(request, pk):
    """El mensaje no se alcanzó a enviar: vuelve a la lista."""
    recordatorio = get_object_or_404(Recordatorio, pk=pk)
    recordatorio.delete()
    messages.success(request, "Listo, ese aviso ya no figura como enviado.")
    return redirect("recordatorios")


def textos(request):
    configuracion = Configuracion.actual()
    form = TextosForm(request.POST or None, instance=configuracion)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Textos guardados. Abajo ves cómo quedan.")
        return redirect("recordatorios_textos")
    return render(
        request,
        "gestion/recordatorios_textos.html",
        {"form": form, "ejemplos": recordatorios.ejemplos(Configuracion.actual())},
    )
