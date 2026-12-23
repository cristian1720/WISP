import csv
import re

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from ..forms import ClienteForm, FiltroClientes, ImportarForm, PagoForm, PlanForm
from ..models import Cliente, Factura, Plan
from ..servicios import importacion, pagos
from ..servicios import planes as servicio_planes
from .calendario import Calendario, leer_meses
from .comun import paginar

SESION_IMPORTACION = "importacion"


@require_GET
def lista(request):
    filtro = FiltroClientes(request.GET)
    clientes = filtro.aplicar(Cliente.objects.select_related("plan"))
    return render(
        request,
        "gestion/clientes.html",
        {
            "filtro": filtro,
            "pagina": paginar(request, clientes),
            "hay_clientes": Cliente.objects.exists(),
        },
    )


@require_GET
def detalle(request, pk):
    cliente = get_object_or_404(Cliente.objects.select_related("plan"), pk=pk)
    facturas = Factura.objects.con_saldo().filter(cliente=cliente)
    deuda = sum(f.saldo for f in facturas.por_cobrar())
    por_revisar = Cliente.objects.por_revisar().filter(pk=pk).first()
    return render(
        request,
        "gestion/cliente.html",
        {"cliente": cliente, "facturas": facturas, "deuda": deuda, "por_revisar": por_revisar,
         "pagado_hasta": None if deuda else pagos.pagados_hasta([cliente.pk]).get(cliente.pk)},
    )


def pagar(request, pk):
    """Registra un pago de los meses marcados en el calendario, o de lo que debe el cliente."""
    cliente = get_object_or_404(Cliente.objects.select_related("plan"), pk=pk)
    calendario = Calendario(cliente)
    por_revisar = calendario.por_revisar
    # Con meses sin revisar no se supone cuál paga: se marca en el calendario.
    elegidos = [] if por_revisar else calendario.deudas or calendario.adelantos[:1]
    if request.method == "POST":
        form = PagoForm(request.POST)
        elegidos = request.POST.getlist("mes")
        if form.is_valid():
            datos = form.cleaned_data
            try:
                if por_revisar:
                    calendario.exigir_marcas(elegidos)
                reparto = pagos.registrar(
                    cliente, datos["valor"], datos["fecha"], datos["metodo"], datos["referencia"],
                    request.user, periodos=leer_meses(elegidos),
                    solo_marcados=por_revisar,
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, f"Pago registrado: {pagos.describir(reparto)}.")
                return redirect(cliente)
    else:
        form = PagoForm(
            initial={"valor": calendario.sumar(elegidos) or None, "fecha": timezone.localdate()}
        )
    return render(
        request,
        "gestion/pagar.html",
        {
            "cliente": cliente, "form": form, "debe": calendario.sumar(calendario.deudas),
            "por_revisar": por_revisar,
            **calendario.contexto(elegidos, solo_marcados=por_revisar),
        },
    )


def editar(request, pk=None):
    cliente = get_object_or_404(Cliente, pk=pk) if pk else None
    form = ClienteForm(request.POST or None, instance=cliente)
    if request.method == "POST" and form.is_valid():
        cliente = form.save()
        messages.success(request, "Cliente guardado.")
        return redirect(cliente)
    return render(
        request,
        "gestion/formulario.html",
        {
            "form": form,
            "titulo": "Editar cliente" if pk else "Nuevo cliente",
            "volver": cliente.get_absolute_url() if pk else "/clientes/",
            "sin_planes": not Plan.objects.exists(),
        },
    )


def importar(request):
    form = ImportarForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        archivo = form.cleaned_data["archivo"]
        try:
            filas = importacion.leer_archivo(archivo.name, archivo.read())
        except importacion.ErrorDeArchivo as error:
            form.add_error("archivo", str(error))
        else:
            request.session[SESION_IMPORTACION] = filas
            return redirect("importar_revisar")
    return render(request, "gestion/importar.html", {"form": form})


def importar_revisar(request):
    filas = request.session.get(SESION_IMPORTACION)
    if not filas:
        return redirect("importar")
    if request.method == "POST":
        conteo = importacion.importar(filas)
        # Los datos personales no se dejan guardados en la sesión.
        del request.session[SESION_IMPORTACION]
        messages.success(
            request,
            f"Importación lista. Nuevos: {conteo['crear']}. "
            f"Actualizados: {conteo['actualizar']}. Omitidos por error: {conteo['error']}.",
        )
        return redirect("clientes")

    analisis = importacion.analizar(filas)
    orden = {"error": 0, "actualizar": 1, "crear": 2, "igual": 3}
    analisis.sort(key=lambda item: orden[item["accion"]])
    conteo = {accion: 0 for accion in orden}
    for item in analisis:
        conteo[item["accion"]] += 1
    return render(
        request,
        "gestion/importar_revisar.html",
        {"analisis": analisis, "conteo": conteo, "guardables": conteo["crear"] + conteo["actualizar"]},
    )


@require_GET
def plantilla(request):
    respuesta = HttpResponse(content_type="text/csv; charset=utf-8")
    respuesta["Content-Disposition"] = 'attachment; filename="plantilla_clientes.csv"'
    respuesta.write("\ufeff")  # para que Excel muestre bien las tildes
    escritor = csv.writer(respuesta, delimiter=";")
    escritor.writerow(
        ["Nombre", "WhatsApp", "Dirección", "Plan", "Valor a pagar", "Fecha de instalación", "Dirección IP"]
    )
    escritor.writerow(
        ["Cliente de ejemplo", "3000000000", "Vereda El Rosal", "10 Megas", "60000", "15/03/2025", "192.168.10.20"]
    )
    return respuesta


@require_GET
def planes(request):
    planes = Plan.objects.en_uso().annotate(
        activos=Count("clientes", filter=Q(clientes__estado=Cliente.Estado.ACTIVO))
    )
    return render(
        request,
        "gestion/planes.html",
        {
            "planes": planes.order_by("-vigente", "valor", "nombre"),
            "por_revisar": Cliente.objects.plan_por_revisar().count(),
        },
    )


def revisar_planes(request):
    """Marca a quien no coincide con un plan que se vende y corrige varios a la vez."""
    enviado = request.POST if request.method == "POST" else {}
    if request.method == "POST":
        cambios = {}
        for campo, plan in enviado.items():
            if campo.startswith("plan_") and plan.isdigit():
                pk = campo.removeprefix("plan_")
                digitos = re.sub(r"[.,$\s]", "", enviado.get(f"valor_{pk}", ""))
                valor = int(digitos) if re.fullmatch(r"[0-9]{1,9}", digitos) else 0
                cambios[int(pk)] = (int(plan), valor)
        try:
            if not cambios:
                raise ValidationError("Elige el plan de al menos un cliente.")
            guardados = servicio_planes.aplicar(cambios)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            messages.success(request, f"Clientes corregidos: {guardados}.")
            return redirect("planes_revisar")
    lista = servicio_planes.por_revisar()
    filas = []
    for revision in lista:
        pk = revision.cliente.pk
        sugerido = str(revision.sugerido.pk) if revision.sugerido else ""
        filas.append({
            "revision": revision,
            "plan": enviado.get(f"plan_{pk}", sugerido),
            "valor": enviado.get(f"valor_{pk}", revision.cliente.valor_mensual or ""),
        })
    return render(
        request,
        "gestion/planes_revisar.html",
        {
            "filas": filas,
            "vigentes": Plan.objects.filter(vigente=True),
            "excepciones": sum(r.sugerido is None for r in lista),
            "sugeridos": sum(r.sugerido is not None for r in lista),
        },
    )


@transaction.atomic
def editar_plan(request, pk=None):
    plan = get_object_or_404(Plan, pk=pk) if pk else None
    valor_anterior = plan.valor if plan else None
    form = PlanForm(request.POST or None, instance=plan)
    if request.method == "POST" and form.is_valid():
        plan = form.save()
        mensaje = "Plan guardado."
        if form.cleaned_data.get("actualizar_clientes") and plan.valor != valor_anterior:
            cambiados = plan.clientes.filter(valor_mensual=valor_anterior).update(
                valor_mensual=plan.valor
            )
            mensaje += f" Clientes con el nuevo valor: {cambiados}."
        messages.success(request, mensaje)
        return redirect("planes")
    return render(
        request,
        "gestion/formulario.html",
        {"form": form, "titulo": "Editar plan" if pk else "Nuevo plan", "volver": "/planes/"},
    )
