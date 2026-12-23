"""Generación de facturas mensuales y registro de pagos."""

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.formats import date_format

from ..models import Cliente, Configuracion, Factura, Pago

DIAS_DE_GRACIA = 5


@dataclass
class Propuesta:
    """Lo que se facturaría en un mes, antes de guardarlo."""

    periodo: date
    vencimiento: date
    facturas: list = field(default_factory=list)
    omitidos: list = field(default_factory=list)  # (cliente, motivo)

    @property
    def total(self):
        return sum(f.valor for f in self.facturas)


def nombre_mes(periodo):
    return date_format(periodo, "F \\d\\e Y").lower()


def mes_anterior(periodo):
    return (periodo.replace(day=1) - timedelta(days=1)).replace(day=1)


def mes_siguiente(periodo):
    return (periodo.replace(day=28) + timedelta(days=4)).replace(day=1)


def mes_por_facturar():
    """Se cobra mes vencido: lo que toca facturar es el último mes completo."""
    return mes_anterior(timezone.localdate())


def vencimiento_normal(periodo):
    """El día configurado del mes siguiente."""
    return mes_siguiente(periodo).replace(day=Configuracion.actual().dia_vencimiento)


def concepto(cliente, periodo):
    return f"Internet {cliente.plan.nombre}, {nombre_mes(periodo)}"


def vencimiento_sugerido(periodo):
    """El vencimiento normal; si ya pasó, unos días a partir de hoy."""
    previsto = vencimiento_normal(periodo)
    hoy = timezone.localdate()
    return previsto if previsto >= hoy else hoy + timedelta(days=DIAS_DE_GRACIA)


def valor_del_mes(cliente, periodo, primer_mes):
    """Valor a cobrar, teniendo en cuenta si el cliente se instaló ese mismo mes."""
    instalado = cliente.fecha_instalacion
    if instalado.replace(day=1) != periodo or primer_mes == Configuracion.PrimerMes.COMPLETO:
        return cliente.valor_mensual
    if primer_mes == Configuracion.PrimerMes.GRATIS:
        return 0
    dias_mes = calendar.monthrange(periodo.year, periodo.month)[1]
    dias_usados = dias_mes - instalado.day + 1
    proporcional = cliente.valor_mensual * dias_usados / dias_mes
    # Se redondea a centenas para que sea fácil de pagar en efectivo.
    return max(100, round(proporcional / 100) * 100)


def proponer(periodo, vencimiento=None):
    periodo = periodo.replace(day=1)
    vencimiento = vencimiento or vencimiento_sugerido(periodo)
    propuesta = Propuesta(periodo, vencimiento)
    primer_mes = Configuracion.actual().primer_mes
    fin_de_mes = periodo.replace(day=calendar.monthrange(periodo.year, periodo.month)[1])
    existentes = dict(
        Factura.objects.filter(periodo=periodo).values_list("cliente_id", "anulada")
    )

    clientes = Cliente.objects.filter(estado=Cliente.Estado.ACTIVO).select_related("plan")
    for cliente in clientes:
        if cliente.pk in existentes:
            motivo = "Factura anulada" if existentes[cliente.pk] else "Ya tiene factura"
            propuesta.omitidos.append((cliente, motivo))
            continue
        if cliente.fecha_instalacion > fin_de_mes:
            propuesta.omitidos.append((cliente, "Se instaló después de este mes"))
            continue
        if cliente.valor_mensual == 0:
            propuesta.omitidos.append((cliente, "Su valor mensual es 0"))
            continue
        valor = valor_del_mes(cliente, periodo, primer_mes)
        if valor == 0:
            propuesta.omitidos.append((cliente, "Mes de instalación sin cobro"))
            continue
        propuesta.facturas.append(
            Factura(
                cliente=cliente,
                periodo=periodo,
                concepto=concepto(cliente, periodo),
                valor=valor,
                emision=timezone.localdate(),
                # Nadie debe quedar vencido antes de alcanzar a usar el servicio.
                vencimiento=max(
                    vencimiento, cliente.fecha_instalacion + timedelta(days=DIAS_DE_GRACIA)
                ),
            )
        )
    return propuesta


@transaction.atomic
def generar(periodo, vencimiento=None):
    """Crea las facturas que falten. Repetirlo no duplica ninguna."""
    propuesta = proponer(periodo, vencimiento)
    antes = Factura.objects.count()
    # Si dos personas generan a la vez, la restricción única descarta las repetidas.
    Factura.objects.bulk_create(propuesta.facturas, ignore_conflicts=True)
    return Factura.objects.count() - antes


def exigir_referencia_nueva(metodo, referencia):
    """Una transferencia solo se puede registrar una vez."""
    if not referencia or metodo in (Pago.Metodo.EFECTIVO, Pago.Metodo.OTRO):
        return
    usado = (
        Pago.objects.filter(referencia__iexact=referencia, anulado=False)
        .select_related("factura__cliente")
        .first()
    )
    if usado:
        raise ValidationError(
            f"La referencia {referencia} ya se usó en la factura {usado.factura.numero} "
            f"de {usado.factura.cliente}. Si con ese comprobante pagó varios meses, anula ese pago "
            "y regístralo una sola vez, marcando todos los meses."
        )


@transaction.atomic
def registrar_pago(pago, factura_id):
    """Registra un pago escrito a mano."""
    exigir_referencia_nueva(pago.metodo, pago.referencia)
    return guardar_pago(pago, factura_id)


@transaction.atomic
def guardar_pago(pago, factura_id):
    """Guarda el pago si no supera el saldo de la factura."""
    Factura.objects.select_for_update().get(pk=factura_id)
    factura = Factura.objects.con_saldo().get(pk=factura_id)
    if factura.anulada:
        raise ValidationError("La factura está anulada y no recibe pagos.")
    if pago.valor > factura.saldo:
        raise ValidationError("El valor supera el saldo de la factura.")
    pago.factura = factura
    pago.save()
    return pago
