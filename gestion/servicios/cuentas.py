"""Puesta al día: qué meses anteriores pagó, debe o no se le cobraron a un cliente.

Cada mes marcado queda como una factura normal de ese mes, con su fecha límite
original. Un mes sin revisar no crea nada, así que nunca cuenta como deuda.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import Cliente, Configuracion, Factura, Pago
from . import cortes, facturacion

SIN_REVISAR, PAGADO, DEBE, NO_SE_COBRO = "", "pagado", "debe", "no"
OPCIONES = [
    (SIN_REVISAR, "Sin revisar"),
    (PAGADO, "Pagado"),
    (DEBE, "Debe"),
    (NO_SE_COBRO, "No se cobró"),
]
REFERENCIA = "Puesta al día"
VALOR_MAXIMO = 100_000_000


@dataclass
class Mes:
    periodo: date
    factura: Factura | None
    estado: str
    valor: int  # lo que debe, o lo que se cobraría si aún no hay factura

    @property
    def clave(self):
        return f"{self.periodo:%Y-%m}"

    @property
    def fijo(self):
        """Un mes ya pagado se corrige anulando el pago desde la factura."""
        return self.factura is not None and self.estado == PAGADO

    @property
    def opciones(self):
        if self.factura is None:
            return OPCIONES
        # Con abonos registrados no se puede decir que ese mes no se cobró.
        return [
            opcion for opcion in OPCIONES[1:]
            if opcion[0] != NO_SE_COBRO or not self.factura.pagado
        ]


def _estado(factura):
    if factura.anulada:
        return NO_SE_COBRO
    return DEBE if factura.saldo > 0 else PAGADO


def meses(cliente, cantidad):
    """Los últimos meses completos del cliente, del más reciente al más antiguo."""
    facturas = {f.periodo: f for f in Factura.objects.con_saldo().filter(cliente=cliente)}
    primer_mes = Configuracion.actual().primer_mes
    periodo, lista = facturacion.mes_por_facturar(), []
    while len(lista) < cantidad and periodo >= cliente.fecha_instalacion.replace(day=1):
        factura = facturas.get(periodo)
        if factura is None:
            valor = facturacion.valor_del_mes(cliente, periodo, primer_mes)
            lista.append(Mes(periodo, None, SIN_REVISAR, valor))
        else:
            lista.append(Mes(periodo, factura, _estado(factura), factura.saldo or factura.valor))
        periodo = facturacion.mes_anterior(periodo)
    return lista


def _marcar(cliente, mes, estado, valor, usuario):
    factura = mes.factura
    if factura is None:
        factura = Factura(
            cliente=cliente,
            periodo=mes.periodo,
            concepto=facturacion.concepto(cliente, mes.periodo),
            valor=valor or cliente.valor_mensual or 1,
            emision=facturacion.mes_siguiente(mes.periodo),
            vencimiento=facturacion.vencimiento_normal(mes.periodo),
        )
        abonado = 0
    else:
        abonado = factura.pagado
        if valor:
            factura.valor = abonado + valor
    factura.anulada = estado == NO_SE_COBRO
    factura.save()
    if estado == PAGADO:
        facturacion.guardar_pago(
            Pago(
                valor=factura.valor - abonado,
                # Sin la fecha real, se usa la fecha límite para no inflar lo recibido hoy.
                fecha=min(factura.vencimiento, timezone.localdate()),
                metodo=Pago.Metodo.OTRO,
                referencia=REFERENCIA,
                registrado_por=usuario,
            ),
            factura.pk,
        )


@transaction.atomic
def guardar(cliente, cantidad, marcas, usuario):
    """Aplica las marcas {clave: (estado, valor)} y devuelve cuántos meses faltan."""
    faltan = 0
    for mes in meses(cliente, cantidad):
        estado, valor = marcas.get(mes.clave, (mes.estado, mes.valor))
        if mes.fijo:
            continue
        if estado not in dict(mes.opciones):
            raise ValidationError("Una de las marcas no es válida. Revisa los meses.")
        if estado == SIN_REVISAR:
            faltan += 1
            continue
        if estado in (PAGADO, DEBE) and not 0 < valor <= VALOR_MAXIMO:
            raise ValidationError(
                f"Escribe el valor de {facturacion.nombre_mes(mes.periodo)}, o márcalo como "
                "«No se cobró»."
            )
        if mes.factura is None or (estado, valor) != (mes.estado, mes.valor):
            _marcar(cliente, mes, estado, valor if estado != NO_SE_COBRO else 0, usuario)
    cliente.pagos_revisados = None if faltan else timezone.localdate()
    cliente.save(update_fields=["pagos_revisados"])
    cortes.al_cambiar_deuda(cliente)
    return faltan


def siguiente_por_revisar(cliente):
    pendientes = list(Cliente.objects.por_revisar())
    despues = [c for c in pendientes if (c.nombre, c.pk) > (cliente.nombre, cliente.pk)]
    return next(iter(despues or pendientes), None)


def deudas(clientes):
    """{cliente_id: (meses vencidos, total que debe)} de los clientes dados."""
    vencidos, total = Counter(), defaultdict(int)
    facturas = Factura.objects.con_saldo().por_cobrar().filter(cliente__in=clientes)
    for factura in facturas:
        total[factura.cliente_id] += factura.saldo
        vencidos[factura.cliente_id] += factura.estado == Factura.VENCIDA
    return {pk: (vencidos[pk], total[pk]) for pk in total}
