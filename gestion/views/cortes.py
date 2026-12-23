from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from ..models import Cliente
from ..servicios import cortes
from ..servicios.cuentas import deudas
from ..servicios.router import ErrorDeRouter, conectar
from .comun import paginar


@require_GET
def lista(request):
    pagina = paginar(request, cortes.en_curso())
    debe = deudas([corte.cliente_id for corte in pagina])
    for corte in pagina:
        corte.vencidas, corte.debe = debe.get(corte.cliente_id, (0, 0))
    return render(
        request, "gestion/cortes.html", {"pagina": pagina, "simulado": conectar().simulado}
    )


def suspender(request, pk):
    """Muestra lo que se comprobó; POST suspende, si se aceptaron las dudas."""
    cliente = get_object_or_404(Cliente, pk=pk)
    revision = cortes.revisar(cliente)
    if request.method == "POST":
        if revision.impedimentos:
            messages.error(request, revision.impedimentos[0])
        # Se comparan los textos por si apareció una duda después de abrir la página.
        elif set(revision.dudas) - set(request.POST.getlist("acepta")):
            messages.error(request, "Marca cada punto por revisar antes de suspender.")
        else:
            try:
                cortes.suspender(cliente, request.user)
            except ErrorDeRouter as error:
                messages.error(request, f"No se suspendió a {cliente}: {error}")
            else:
                messages.success(request, f"Servicio de {cliente} suspendido.")
                return redirect(cliente)
        return redirect("cortar", pk)
    return render(
        request,
        "gestion/cortar.html",
        {"cliente": cliente, "revision": revision, "simulado": conectar().simulado},
    )


@require_POST
def reactivar(request, pk):
    cliente = get_object_or_404(Cliente, pk=pk)
    corte = cliente.corte
    if not corte:
        messages.info(request, f"{cliente} ya tiene servicio.")
        return redirect(cliente)
    try:
        cortes.reactivar(corte)
    except ErrorDeRouter as error:
        messages.error(request, f"No se pudo reactivar a {cliente}: {error}")
    else:
        messages.success(request, f"Servicio de {cliente} reactivado.")
    return redirect(cliente)
