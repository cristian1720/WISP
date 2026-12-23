"""Estado de pago de cada cliente e ingreso mes a mes, para verlos de un vistazo."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from django.db.models import Count, Min, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from ..models import Cliente, Factura, Pago
from . import facturacion, pagos
from .cuentas import REFERENCIA

AL_DIA, A_TIEMPO, POR_REVISAR, SIN_VALOR = "al-dia", "a-tiempo", "por-revisar", "sin-valor"
DEBE = "debe"  # reúne los tres grupos de atraso
GRUPOS = [
    (AL_DIA, "Al día"),
    (A_TIEMPO, "Pendiente, a tiempo"),
    ("debe-1", "Debe 1 mes"),
    ("debe-2", "Debe 2 meses"),
    ("debe-3", "Debe 3 meses o más"),
    (POR_REVISAR, "Por revisar"),
    (SIN_VALOR, "Sin valor"),
]


@dataclass
class Cuenta:
    """Un cliente activo con las facturas que no ha terminado de pagar."""

    cliente: Cliente
    facturas: list  # de la más antigua a la más reciente
    por_revisar: bool
    sin_deuda_conocida: bool
    pagado_hasta: date | None = None  # solo si adelantó el mes en curso o los siguientes

    @property
    def vencidas(self):
        return sum(factura.estado == Factura.VENCIDA for factura in self.facturas)

    @property
    def total(self):
        return sum(factura.saldo for factura in self.facturas)

    @property
    def grupo(self):
        # Sin valor va primero: mientras no lo tenga, tampoco se puede poner al día.
        if not self.facturas and not self.cliente.valor_mensual:
            return SIN_VALOR
        # Si ya tiene pagos, lo que debe después del último sí se conoce.
        if self.por_revisar and (self.sin_deuda_conocida or not self.facturas):
            return POR_REVISAR
        if self.vencidas:
            return f"{DEBE}-{min(self.vencidas, 3)}"
        return A_TIEMPO if self.facturas else AL_DIA

    @property
    def texto(self):
        if self.grupo.startswith(DEBE):
            return f"Debe {self.vencidas} mes{'es' if self.vencidas > 1 else ''}"
        return dict(GRUPOS)[self.grupo]


@dataclass
class Grupo:
    clave: str
    nombre: str
    cantidad: int = 0
    total: int = 0


def cuentas():
    """Los clientes activos, primero los que más meses deben."""
    por_revisar = dict(Cliente.objects.por_revisar().values_list("pk", "con_pagos"))
    facturas = defaultdict(list)
    sin_pagar = Factura.objects.con_saldo().por_cobrar().filter(
        cliente__estado=Cliente.Estado.ACTIVO
    )
    for factura in sin_pagar.order_by("periodo"):
        facturas[factura.cliente_id].append(factura)
    clientes = Cliente.objects.filter(estado=Cliente.Estado.ACTIVO)
    adelantos = pagos.pagados_hasta(clientes.order_by())
    lista = [
        Cuenta(
            cliente, facturas[cliente.pk], cliente.pk in por_revisar,
            por_revisar.get(cliente.pk) is False, adelantos.get(cliente.pk),
        )
        for cliente in clientes
    ]
    orden = ["debe-3", "debe-2", "debe-1", A_TIEMPO, POR_REVISAR, SIN_VALOR, AL_DIA]
    return sorted(
        lista, key=lambda c: (orden.index(c.grupo), -c.vencidas, -c.total, c.cliente.nombre)
    )


def agrupar(lista):
    grupos = {clave: Grupo(clave, nombre) for clave, nombre in GRUPOS}
    for cuenta in lista:
        grupos[cuenta.grupo].cantidad += 1
        grupos[cuenta.grupo].total += cuenta.total
    return list(grupos.values())


@dataclass
class MesDeIngreso:
    periodo: date
    total: int = 0
    cantidad: int = 0
    puesto_al_dia: int = 0  # pagos anteriores, sin fecha real
    alto: int = 0  # porcentaje de la gráfica

    @property
    def en_curso(self):
        return self.periodo == timezone.localdate().replace(day=1)


@dataclass
class Ingresos:
    meses: list
    marcas: list = field(default_factory=list)  # valores del eje, de arriba hacia abajo

    @property
    def total(self):
        return sum(mes.total for mes in self.meses)

    @property
    def puesto_al_dia(self):
        return sum(mes.puesto_al_dia for mes in self.meses)

    @property
    def mejor(self):
        mejor = max(self.meses, key=lambda mes: mes.total, default=None)
        return mejor if mejor and mejor.total else None


def _paso(maximo):
    """Separación redonda entre las líneas de la gráfica, para que sean máximo cuatro."""
    base = 1000
    while True:
        for factor in (1, 2, 5):
            if base * factor * 4 >= maximo:
                return base * factor
        base *= 10


def ingresos(desde, hasta):
    """Lo recibido en cada mes entre dos meses, incluidos los que no tuvieron pagos."""
    sumas = {
        fila["mes"]: fila
        for fila in Pago.objects.filter(
            anulado=False, fecha__gte=desde, fecha__lt=facturacion.mes_siguiente(hasta)
        )
        .annotate(mes=TruncMonth("fecha"))
        .order_by()
        .values("mes")
        .annotate(
            suma=Sum("valor"),
            cantidad=Count("pk"),
            anterior=Sum("valor", filter=Q(referencia=REFERENCIA)),
        )
    }
    meses, periodo = [], desde
    while periodo <= hasta:
        mes = MesDeIngreso(periodo)
        if fila := sumas.get(periodo):
            mes.total, mes.cantidad = fila["suma"], fila["cantidad"]
            mes.puesto_al_dia = fila["anterior"] or 0
        meses.append(mes)
        periodo = facturacion.mes_siguiente(periodo)

    maximo = max(mes.total for mes in meses)
    paso = _paso(maximo)
    lineas = max(1, -(-maximo // paso))
    for mes in meses:
        # Un mes con algún pago siempre se alcanza a ver.
        mes.alto = max(1, round(mes.total * 100 / (paso * lineas))) if mes.total else 0
    return Ingresos(meses, [paso * n for n in range(lineas, -1, -1)] if maximo else [])


def ultimos_meses(cantidad):
    hasta = desde = timezone.localdate().replace(day=1)
    for _ in range(cantidad - 1):
        desde = facturacion.mes_anterior(desde)
    return ingresos(desde, hasta)


def anios_con_pagos():
    """Del más reciente al más antiguo. Incluye siempre el actual."""
    actual = timezone.localdate().year
    primero = Pago.objects.filter(anulado=False).aggregate(fecha=Min("fecha"))["fecha"]
    return list(range(actual, (primero.year if primero else actual) - 1, -1))
