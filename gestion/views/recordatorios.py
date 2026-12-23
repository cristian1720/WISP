from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from ..forms import TextosForm
from ..models import Configuracion, Factura, Recordatorio
from ..servicios import recordatorios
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
