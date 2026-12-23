from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import redirect, render
from django.utils import timezone

from ..forms import ConfiguracionForm
from ..models import Cliente, Configuracion, Factura, Pago, Soporte
from ..servicios import correccion, cortes, panel, recordatorios


def inicio(request):
    hoy = timezone.localdate()
    mes = hoy.replace(day=1)
    facturas = Factura.objects.con_saldo()
    vencidas = facturas.por_estado(Factura.VENCIDA).select_related("cliente")
    pendientes = facturas.por_estado(Factura.PENDIENTE)

    def resumen(consulta):
        # aggregate no puede sumar sobre una anotación que ya es una suma.
        saldos = list(consulta.values_list("saldo", flat=True))
        return {"total": sum(saldos), "cantidad": len(saldos)}

    contexto = {
        "grupos": panel.agrupar(panel.cuentas()),
        "ingresos": panel.ultimos_meses(6),
        "mes": mes,
        "facturado": Factura.objects.vigentes()
        .filter(emision__year=mes.year, emision__month=mes.month)
        .aggregate(total=Sum("valor"), cantidad=Count("pk")),
        "recaudado": Pago.objects.filter(
            anulado=False, fecha__year=mes.year, fecha__month=mes.month
        ).aggregate(total=Sum("valor"), cantidad=Count("pk")),
        "pendiente": resumen(pendientes),
        "vencido": resumen(vencidas),
        "clientes": Cliente.objects.aggregate(
            activos=Count("pk", filter=Q(estado=Cliente.Estado.ACTIVO)), total=Count("pk")
        ),
        "sin_telefono": Cliente.objects.filter(
            estado=Cliente.Estado.ACTIVO, telefono=""
        ).count(),
        "soportes": Soporte.por_estado(Soporte.PENDIENTE).count(),
        "recordatorios": len(recordatorios.por_enviar()),
        "atrasados": sum(not a.avisado for a in recordatorios.atrasados()),
        "sin_reactivar": cortes.en_curso().exclude(error="").count(),
        "por_corregir": len(correccion.pendientes()),
        "por_revisar": Cliente.objects.por_revisar().count(),
        "vencidas": vencidas.order_by("vencimiento", "cliente__nombre")[:10],
    }
    return render(request, "gestion/inicio.html", contexto)


def ajustes(request):
    form = ConfiguracionForm(request.POST or None, instance=Configuracion.actual())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Ajustes guardados.")
        return redirect("ajustes")
    return render(request, "gestion/ajustes.html", {"form": form})
