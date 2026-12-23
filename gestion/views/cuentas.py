import re

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET

from ..models import Cliente
from ..servicios import cuentas
from .comun import paginar

CANTIDADES = [12, 24, 36]


@require_GET
def lista(request):
    por_revisar = Cliente.objects.por_revisar()
    revisados = request.GET.get("ver") == "revisados"
    if revisados:
        clientes = Cliente.objects.exclude(pagos_revisados=None)
    else:
        clientes = por_revisar
    pagina = paginar(request, clientes)
    deudas = cuentas.deudas([cliente.pk for cliente in pagina])
    return render(
        request,
        "gestion/cuentas.html",
        {
            "revisados": revisados,
            "pagina": pagina,
            "filas": [(cliente, *deudas.get(cliente.pk, (0, 0))) for cliente in pagina],
            "faltan": por_revisar.count(),
        },
    )


def _leer_marcas(datos):
    marcas = {}
    for campo, estado in datos.items():
        if campo.startswith("estado_"):
            clave = campo.removeprefix("estado_")
            # Acepta 40000, 40.000 y $ 40.000.
            digitos = re.sub(r"[.,$\s]", "", datos.get(f"valor_{clave}", ""))
            marcas[clave] = (estado, int(digitos) if re.fullmatch(r"[0-9]{1,9}", digitos) else 0)
    return marcas


def cliente(request, pk):
    cliente = get_object_or_404(Cliente, pk=pk)
    pedida = request.GET.get("meses", "")
    cantidad = int(pedida) if pedida in map(str, CANTIDADES) else CANTIDADES[0]
    meses = cuentas.meses(cliente, cantidad)
    if request.method == "POST":
        marcas = _leer_marcas(request.POST)
        try:
            faltan = cuentas.guardar(cliente, cantidad, marcas, request.user)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            for mes in meses:  # se conserva lo que ya se había marcado
                if not mes.fijo and mes.clave in marcas:
                    mes.estado, mes.valor = marcas[mes.clave]
        else:
            if faltan:
                messages.warning(
                    request, f"{cliente}: guardado. Meses sin revisar todavía: {faltan}."
                )
                return redirect(request.get_full_path())
            messages.success(request, f"{cliente}: pagos al día en la app.")
            siguiente = cuentas.siguiente_por_revisar(cliente)
            return redirect("cuenta", siguiente.pk) if siguiente else redirect("cuentas")
    return render(
        request,
        "gestion/cuenta.html",
        {
            "cliente": cliente, "meses": meses[::-1], "cantidad": cantidad, "cantidades": CANTIDADES,
            "hay_editables": any(not mes.fijo for mes in meses),
        },
    )
