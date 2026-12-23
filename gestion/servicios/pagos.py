"""Pagos de un cliente: cubren primero lo que debe y lo que sobra adelanta meses.

Un adelanto queda como factura del mes que cubre, con su fecha de emisión futura.
Así, cuando llegue ese mes no se vuelve a facturar, y lo que falte por pagar no se
cobra antes de tiempo. El dinero cuenta en el mes en que entró.
"""

import uuid

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import Cliente, Configuracion, Factura, Pago
from ..templatetags.formato import pesos
from . import facturacion

MAXIMO_ADELANTO = 24  # meses


def facturas_por_pagar(cliente):
    """De la más antigua a la más reciente, incluidas las adelantadas a medias."""
    return list(
        Factura.objects.con_saldo()
        .vigentes()
        .filter(cliente=cliente, saldo__gt=0)
        .order_by("periodo")
    )


def meses_por_adelantar(cliente):
    """Facturas, todavía sin guardar, de los próximos meses que no tienen una."""
    if cliente.estado != Cliente.Estado.ACTIVO or not cliente.valor_mensual:
        return []
    existentes = set(cliente.facturas.values_list("periodo", flat=True))
    primer_mes = Configuracion.actual().primer_mes
    periodo = max(facturacion.mes_por_facturar(), cliente.fecha_instalacion.replace(day=1))
    lista = []
    for _ in range(MAXIMO_ADELANTO):
        valor = facturacion.valor_del_mes(cliente, periodo, primer_mes)
        if valor and periodo not in existentes:
            lista.append(
                Factura(
                    cliente=cliente,
                    periodo=periodo,
                    concepto=facturacion.concepto(cliente, periodo),
                    valor=valor,
                    emision=facturacion.mes_siguiente(periodo),
                    vencimiento=facturacion.vencimiento_sugerido(periodo),
                )
            )
        periodo = facturacion.mes_siguiente(periodo)
    return lista


def _repartir(cliente, valor, adelantar):
    """Devuelve [(factura, abono)] hasta agotar el valor."""
    reparto, resto = [], valor
    for factura in facturas_por_pagar(cliente):
        abono = min(resto, factura.saldo)
        if abono:
            reparto.append((factura, abono))
        resto -= abono
    if resto and not adelantar:
        raise ValidationError(
            f"Sobran {pesos(resto)} después de pagar lo que debe {cliente}. Si es un adelanto, "
            "marca la casilla para guardarlo en los próximos meses."
        )
    if resto:
        for factura in meses_por_adelantar(cliente):
            abono = min(resto, factura.valor)
            if abono:
                reparto.append((factura, abono))
            resto -= abono
    if resto:
        if not cliente.valor_mensual or cliente.estado != Cliente.Estado.ACTIVO:
            raise ValidationError(
                f"Sobran {pesos(resto)} y no se pueden adelantar meses: {cliente} está retirado "
                "o no tiene valor mensual."
            )
        raise ValidationError(
            f"El pago cubre más de {MAXIMO_ADELANTO} meses por adelantado. Revisa el valor."
        )
    return reparto


@transaction.atomic
def registrar(
    cliente, valor, fecha, metodo, referencia, usuario, soporte=None, adelantar=False
):
    """Registra un pago recibido, repartido entre facturas. Si algo falla, no guarda nada."""
    facturacion.exigir_referencia_nueva(metodo, referencia)
    # Bloquea al cliente para que dos pagos a la vez no adelanten el mismo mes.
    cliente = Cliente.objects.select_for_update().select_related("plan").get(pk=cliente.pk)
    reparto = _repartir(cliente, valor, adelantar)
    grupo = uuid.uuid4()
    for factura, abono in reparto:
        if factura.pk is None:
            factura.save()
        pago = Pago(
            valor=abono, fecha=fecha, metodo=metodo, referencia=referencia,
            registrado_por=usuario, soporte=soporte, grupo=grupo,
        )
        facturacion.guardar_pago(pago, factura.pk)
    return reparto


def anular(pago):
    """Anula el pago completo, aunque se haya repartido entre varias facturas."""
    if pago.soporte_id:
        partes = Pago.objects.filter(soporte=pago.soporte_id)
    elif pago.grupo:
        partes = Pago.objects.filter(grupo=pago.grupo)
    else:
        partes = Pago.objects.filter(pk=pago.pk)
    return partes.filter(anulado=False).update(anulado=True)


def describir(reparto):
    """noviembre de 2026, diciembre de 2026 (abono de $ 20.000)"""
    partes = []
    for factura, abono in reparto:
        saldo = getattr(factura, "saldo", factura.valor)
        nota = f" (abono de {pesos(abono)})" if abono < saldo else ""
        partes.append(facturacion.nombre_mes(factura.periodo) + nota)
    return ", ".join(partes)


def pagados_hasta(clientes):
    """{cliente_id: último mes pagado} de quienes ya pagaron el mes en curso o los siguientes."""
    return dict(
        Factura.objects.con_saldo()
        .vigentes()
        .filter(
            cliente__in=clientes,
            saldo__lte=0,
            periodo__gte=timezone.localdate().replace(day=1),
        )
        .order_by("periodo")  # el último de cada cliente reemplaza a los anteriores
        .values_list("cliente_id", "periodo")
    )
