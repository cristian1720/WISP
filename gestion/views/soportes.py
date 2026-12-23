from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from ..forms import ConfirmarSoporteForm, SubirSoportesForm
from ..models import Cliente, Soporte
from ..servicios import facturacion, pagos, soportes
from .calendario import Calendario, leer_meses
from .comun import paginar


def lista(request):
    """Muestra los soportes de un estado y recibe fotos nuevas."""
    form = SubirSoportesForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        guardados = []
        for foto in form.cleaned_data["fotos"]:
            try:
                guardados.append(soportes.recibir(foto.read(), request.user))
            except soportes.SoporteRepetido:
                messages.warning(request, f"{foto.name}: esa foto ya se había subido.")
            except ValidationError as error:
                messages.error(request, f"{foto.name}: {error.messages[0]}")
        if guardados:
            messages.success(request, f"Soportes recibidos: {len(guardados)}. Falta confirmarlos.")
        if len(guardados) == 1:
            return redirect("soporte", guardados[0].pk)
        return redirect("soportes")

    estado = request.GET.get("estado")
    if estado not in dict(Soporte.ESTADOS):
        estado = Soporte.PENDIENTE
    pagina = paginar(request, Soporte.por_estado(estado), 20)
    filas = [
        {
            "soporte": soporte,
            "cliente": soportes.proponer_cliente(soporte)[0]
            if estado == Soporte.PENDIENTE
            else _cliente_del_pago(soporte),
        }
        for soporte in pagina
    ]
    return render(
        request,
        "gestion/soportes.html",
        {
            "form": form, "pagina": pagina, "filas": filas,
            "estado": estado, "estados": Soporte.ESTADOS,
        },
    )


def _cliente_del_pago(soporte):
    pago = soporte.pagos.filter(anulado=False).select_related("factura__cliente").first()
    return pago.factura.cliente if pago else None


def detalle(request, pk):
    """Revisa lo leído, elige el cliente y confirma el pago."""
    soporte = get_object_or_404(Soporte, pk=pk)
    contexto = {"soporte": soporte, "estado": soporte.estado}
    if soporte.estado != Soporte.PENDIENTE:
        contexto["pagos"] = soporte.pagos.select_related("factura__cliente")
        return render(request, "gestion/soporte.html", contexto)

    propuesto, motivo = soportes.proponer_cliente(soporte)
    if request.method == "POST":
        form = ConfirmarSoporteForm(request.POST)
        elegidos = request.POST.getlist("mes")
        valido = form.is_valid()
        cliente = form.cleaned_data.get("cliente")
        if valido:
            datos = form.cleaned_data
            try:
                Calendario(cliente).exigir_marcas(elegidos)
                reparto = soportes.confirmar(
                    pk, datos["cliente"], datos["valor"], datos["fecha"], datos["metodo"],
                    datos["referencia"], request.user, leer_meses(elegidos),
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(
                    request,
                    f"Pago de {datos['cliente']} registrado: {pagos.describir(reparto)}.",
                )
                siguiente = Soporte.por_estado(Soporte.PENDIENTE).last()
                return redirect("soporte", siguiente.pk) if siguiente else redirect("soportes")
    else:
        elegido = request.GET.get("cliente", "")
        cliente = Cliente.objects.filter(pk=elegido).first() if elegido.isdigit() else propuesto
        leido = {campo: getattr(soporte, campo) for campo in ("valor", "fecha", "metodo", "referencia")}
        # Al cambiar de cliente la página se recarga y trae lo que ya se había corregido.
        corregido = {campo: request.GET[campo] for campo in leido if campo in request.GET}
        form = ConfirmarSoporteForm(initial={**leido, **corregido, "cliente": cliente})
        elegidos = None
        try:
            facturacion.exigir_referencia_nueva(soporte.metodo, soporte.referencia)
        except ValidationError as error:
            contexto["alerta"] = error.messages[0]
    if cliente:
        calendario = Calendario(cliente)
        if elegidos is None:
            valor = str(form["valor"].value() or "")
            supuesto = int(valor) if valor.isdigit() else 0
            elegidos = [] if calendario.por_revisar else calendario.que_cubre(supuesto)
        contexto |= {
            "cliente": cliente,
            "motivo": motivo if cliente == propuesto else "",
            **calendario.contexto(elegidos, solo_marcados=True, valor_fijo=True),
        }
    contexto["form"] = form
    return render(request, "gestion/soporte.html", contexto)


@require_GET
def foto(request, pk):
    soporte = get_object_or_404(Soporte, pk=pk)
    respuesta = FileResponse(soporte.foto.open("rb"))
    respuesta["Cache-Control"] = "private, no-store"
    return respuesta


@require_POST
def descartar(request, pk):
    """Descarta el soporte, o lo recupera si ya estaba descartado."""
    soporte = get_object_or_404(Soporte, pk=pk)
    if soporte.estado == Soporte.CONFIRMADO:
        messages.error(request, "Primero anula el pago de este soporte.")
        return redirect("soporte", pk)
    soporte.descartado = not soporte.descartado
    soporte.save(update_fields=["descartado"])
    messages.success(
        request, "Soporte descartado." if soporte.descartado else "Soporte por confirmar otra vez."
    )
    return redirect("soportes")
