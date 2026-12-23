"""Pagos de un cliente: cubren primero los meses elegidos, luego lo que debe, y lo que
sobra adelanta meses.

Un adelanto queda como factura del mes que cubre, con su fecha de emisión futura.
Así, cuando llegue ese mes no se vuelve a facturar, y lo que falte por pagar no se
cobra antes de tiempo. El dinero cuenta en el mes en que entró.
"""

import uuid
from dataclasses import dataclass
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import Cliente, Configuracion, Factura, Pago
from ..templatetags.formato import pesos
from . import cortes, facturacion

MAXIMO_ADELANTO = 24  # meses


def facturas_por_pagar(cliente):
    """De la más antigua a la más reciente, incluidas las adelantadas a medias."""
    return list(
        Factura.objects.con_saldo()
        .vigentes()
        .filter(cliente=cliente, saldo__gt=0)
        .order_by("periodo")
    )


def _sin_factura(cliente, desde, hasta):
    """Facturas, todavía sin guardar, de los meses que no tienen una."""
    if cliente.estado != Cliente.Estado.ACTIVO or not cliente.valor_mensual:
        return []
    existentes = set(cliente.facturas.values_list("periodo", flat=True))
    primer_mes = Configuracion.actual().primer_mes
    ultimo_completo = facturacion.mes_por_facturar()
    periodo = max(desde, cliente.fecha_instalacion.replace(day=1))
    lista = []
    while periodo < hasta:
        valor = facturacion.valor_del_mes(cliente, periodo, primer_mes)
        if valor and periodo not in existentes:
            anterior = periodo < ultimo_completo
            lista.append(
                Factura(
                    cliente=cliente,
                    periodo=periodo,
                    concepto=facturacion.concepto(cliente, periodo),
                    valor=valor,
                    emision=facturacion.mes_siguiente(periodo),
                    vencimiento=(
                        facturacion.vencimiento_normal(periodo) if anterior
                        else facturacion.vencimiento_sugerido(periodo)
                    ),
                )
            )
        periodo = facturacion.mes_siguiente(periodo)
    return lista


def meses_por_adelantar(cliente):
    """Desde el último mes completo o el de instalación, hasta MAXIMO_ADELANTO meses."""
    desde = max(facturacion.mes_por_facturar(), cliente.fecha_instalacion.replace(day=1))
    hasta = desde
    for _ in range(MAXIMO_ADELANTO):
        hasta = facturacion.mes_siguiente(hasta)
    return _sin_factura(cliente, desde, hasta)


def meses_sin_revisar(cliente):
    """Meses anteriores sin factura: no se sabe si se pagaron, así que no son deuda."""
    return _sin_factura(cliente, date.min, facturacion.mes_por_facturar())


@dataclass
class Casilla:
    """Un mes del calendario de pagos."""

    periodo: date
    tipo: str = "fuera"
    texto: str = "No aplica"
    valor: int = 0
    factura: Factura | None = None

    @property
    def clave(self):
        return f"{self.periodo:%Y-%m}"

    @property
    def se_paga(self):
        return self.tipo in ("debe", "adelanto", "revisar")


def calendario(cliente):
    """{año: [12 casillas]}, desde la instalación hasta el último mes que se puede adelantar."""
    ultimo_completo = facturacion.mes_por_facturar()
    por_revisar = Cliente.objects.por_revisar().filter(pk=cliente.pk).exists()
    casillas = {}
    for factura in Factura.objects.con_saldo().filter(cliente=cliente):
        if factura.anulada:
            dato = ("no", "No se cobró", 0)
        elif factura.saldo <= 0:
            dato = ("pagado", "Pagado", factura.valor)
        elif factura.estado == Factura.PROGRAMADA:
            dato = ("adelanto", "Falta", factura.saldo)
        else:
            dato = ("debe", "Debe", factura.saldo)
        casillas[factura.periodo] = Casilla(factura.periodo, *dato, factura)
    for factura in meses_sin_revisar(cliente):
        casillas[factura.periodo] = Casilla(factura.periodo, "revisar", "Sin revisar", factura.valor)
    for factura in meses_por_adelantar(cliente):
        if factura.periodo > ultimo_completo:
            dato = ("adelanto", "Adelantar")
        else:
            dato = ("revisar", "Sin revisar") if por_revisar else ("debe", "Debe")
        casillas[factura.periodo] = Casilla(factura.periodo, *dato, factura.valor)
    if not casillas:
        return {}
    return {
        anio: [
            casillas.get(periodo) or Casilla(periodo)
            for periodo in (date(anio, mes, 1) for mes in range(1, 13))
        ]
        for anio in range(min(casillas).year, max(casillas).year + 1)
    }


def _elegidas(cliente, periodos):
    """Las facturas de los meses marcados en el calendario, de la más antigua a la más reciente."""
    disponibles = {
        f.periodo: f
        for f in facturas_por_pagar(cliente)
        + meses_sin_revisar(cliente)
        + meses_por_adelantar(cliente)
    }
    for periodo in periodos:
        if periodo not in disponibles:
            raise ValidationError(
                f"{facturacion.nombre_mes(periodo).capitalize()} ya no está por pagar. "
                "Revisa el calendario."
            )
    return [disponibles[periodo] for periodo in sorted(set(periodos))]


def _repartir(cliente, valor, periodos, solo_marcados):
    """Devuelve [(factura, abono)] hasta agotar el valor."""
    # Con meses sin revisar, lo que sobra puede ser de un mes atrasado: no se adelanta solo.
    if solo_marcados or Cliente.objects.por_revisar().filter(pk=cliente.pk).exists():
        solo_marcados, otras = True, []
    else:
        otras = facturas_por_pagar(cliente) + meses_por_adelantar(cliente)
        otras = sorted((f for f in otras if f.periodo not in periodos), key=lambda f: f.periodo)
    reparto, resto = [], valor
    for factura in _elegidas(cliente, periodos) + otras:
        abono = min(resto, getattr(factura, "saldo", factura.valor))
        if abono:
            reparto.append((factura, abono))
        resto -= abono
    if resto and solo_marcados:
        raise ValidationError(
            f"Sobran {pesos(resto)}. Marca en el calendario más meses o revisa el valor."
        )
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
    cliente, valor, fecha, metodo, referencia, usuario, soporte=None,
    periodos=(), solo_marcados=False,
):
    """Registra un pago recibido, repartido entre facturas. Si algo falla, no guarda nada.

    Con `periodos` cubre primero esos meses, aunque haya otros más antiguos por pagar.
    Con `solo_marcados` no cubre ningún otro.
    """
    facturacion.exigir_referencia_nueva(metodo, referencia)
    # Bloquea al cliente para que dos pagos a la vez no adelanten el mismo mes.
    cliente = Cliente.objects.select_for_update().select_related("plan").get(pk=cliente.pk)
    reparto = _repartir(cliente, valor, periodos, solo_marcados)
    grupo = uuid.uuid4()
    for factura, abono in reparto:
        if factura.pk is None:
            factura.save()
        pago = Pago(
            valor=abono, fecha=fecha, metodo=metodo, referencia=referencia,
            registrado_por=usuario, soporte=soporte, grupo=grupo,
        )
        facturacion.guardar_pago(pago, factura.pk)
    cortes.al_cambiar_deuda(cliente)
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
