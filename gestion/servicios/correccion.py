"""Mueve a meses atrasados los pagos que quedaron por error como adelantos.

Pasa cuando se registran pagos viejos de un cliente al que no se le habían revisado
los meses anteriores. Se conservan la fecha, el medio y la referencia de cada pago.
"""

import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone

from ..models import Cliente, Factura, Pago
from . import cortes, cuentas, facturacion, pagos


@dataclass
class Correccion:
    cliente: Cliente
    partes: list  # pagos que se mueven, del más antiguo al más reciente
    meses: dict  # {periodo: (factura, lo que ese mes puede recibir)}
    desde: date | None = field(init=False)

    def __post_init__(self):
        self.desde = self._sugerir()

    @property
    def total(self):
        return sum(parte.valor for parte in self.partes)

    @property
    def cubre(self):
        return sorted({parte.factura.periodo for parte in self.partes})

    @property
    def atrasados(self):
        ultimo = facturacion.mes_por_facturar()
        return [periodo for periodo in self.meses if periodo <= ultimo]

    def _termina(self, desde):
        """Último mes que alcanzaría a cubrir el dinero."""
        resto, periodo = self.total, desde
        for periodo, (_, libre) in self.meses.items():
            if periodo >= desde:
                resto -= libre
                if resto <= 0:
                    break
        return periodo

    def _sugerir(self):
        """El mes siguiente al último anotado en la hoja o, si no cabe, el primero del año."""
        ultimo = facturacion.mes_por_facturar()
        del_anio = [p for p in self.atrasados if p.year == ultimo.year] or self.atrasados
        anotado = self.cliente.ultimo_pago_anotado
        siguientes = [p for p in del_anio if anotado and p > anotado]
        if siguientes and self._termina(siguientes[0]) <= ultimo:
            return siguientes[0]
        return del_anio[0] if del_anio else None


def _de_clientes(clientes):
    """{cliente_id: pagos que llegan al último mes completo o más allá}, con todas sus partes."""
    ultimo = facturacion.mes_por_facturar()
    grupos = {}
    registrados = (
        Pago.objects.filter(anulado=False, factura__cliente__in=clientes)
        .exclude(referencia=cuentas.REFERENCIA)
        .select_related("factura")
        .order_by("fecha", "pk")
    )
    for pago in registrados:
        clave = (pago.factura.cliente_id, pago.soporte_id or pago.grupo or -pago.pk)
        grupos.setdefault(clave, []).append(pago)
    partes = {}
    for (cliente_id, _), grupo in grupos.items():
        if any(p.factura.periodo >= ultimo for p in grupo):
            partes.setdefault(cliente_id, []).extend(grupo)
    # Solo interesan los clientes con algún mes adelantado.
    return {
        pk: lista for pk, lista in partes.items()
        if any(p.factura.periodo > ultimo for p in lista)
    }


def _meses(cliente, partes):
    propios = Counter()
    for parte in partes:
        propios[parte.factura_id] += parte.valor
    meses = {}
    for factura in Factura.objects.con_saldo().vigentes().filter(cliente=cliente):
        libre = factura.saldo + propios[factura.pk]
        if libre > 0:
            meses[factura.periodo] = (factura, libre)
    for factura in pagos.meses_sin_revisar(cliente) + pagos.meses_por_adelantar(cliente):
        meses[factura.periodo] = (factura, factura.valor)
    return dict(sorted(meses.items()))


def pendientes(clientes=None):
    """Clientes con meses adelantados que todavía tienen meses atrasados sin pagar o revisar."""
    por_revisar = set(Cliente.objects.por_revisar().values_list("pk", flat=True))
    con_deuda = set(
        Factura.objects.con_saldo().por_estado(Factura.VENCIDA).values_list("cliente_id", flat=True)
    )
    ids = por_revisar | con_deuda
    if clientes is not None:
        ids &= set(clientes)
    partes = _de_clientes(ids)
    lista = []
    for cliente in Cliente.objects.select_related("plan").filter(pk__in=partes):
        correccion = Correccion(cliente, partes[cliente.pk], _meses(cliente, partes[cliente.pk]))
        adelantados = [p for p in correccion.cubre if p > facturacion.mes_por_facturar()]
        propios = set(correccion.cubre)
        if adelantados and any(p not in propios for p in correccion.atrasados):
            lista.append(correccion)
    return lista


def _mover(correccion, desde, usar_fecha_limite):
    destinos = [[factura, libre] for p, (factura, libre) in correccion.meses.items() if p >= desde]
    anteriores = {parte.factura_id for parte in correccion.partes}
    hoy = timezone.localdate()
    for parte in correccion.partes:
        resto, reutilizado = parte.valor, False
        while resto:
            if not destinos:
                raise ValidationError(
                    f"El dinero de {correccion.cliente} no cabe desde "
                    f"{facturacion.nombre_mes(desde)}. Elige un mes anterior."
                )
            factura, libre = destinos[0]
            if factura.pk is None:
                factura.save()
            abono = min(resto, libre)
            if reutilizado:
                parte.pk = None  # el mismo pago cubre otro mes: se guarda como otra parte
                parte._state.adding = True
            parte.factura, parte.valor, reutilizado = factura, abono, True
            if usar_fecha_limite:
                parte.fecha = min(facturacion.vencimiento_normal(factura.periodo), hoy)
            parte.save()
            resto -= abono
            destinos[0][1] -= abono
            if not destinos[0][1]:
                destinos.pop(0)
    # Las facturas que solo existían por el pago equivocado no deben quedar como deuda.
    # Se reconocen por su fecha de emisión: las del cobro mensual llevan el día en que se generaron.
    for factura in Factura.objects.filter(pk__in=anteriores, pagos=None, recordatorios=None):
        if factura.emision == facturacion.mes_siguiente(factura.periodo):
            factura.delete()


def respaldar():
    """Guarda una copia de los datos junto a la base antes de mover pagos."""
    base = Path(connection.settings_dict["NAME"])
    if not base.is_file():
        return None
    copia = base.with_name(f"{base.stem}-antes-de-corregir-{timezone.localtime():%Y%m%d-%H%M%S}.sqlite3")
    origen, destino = sqlite3.connect(base), sqlite3.connect(copia)
    try:
        origen.backup(destino)
    finally:
        origen.close()
        destino.close()
    return copia


@transaction.atomic
def aplicar(elegidos, usar_fecha_limite=False):
    """Mueve los pagos de {cliente_id: mes desde el que cubren}. O se mueven todos o ninguno."""
    correcciones = {c.cliente.pk: c for c in pendientes(elegidos)}
    for pk, desde in elegidos.items():
        correccion = correcciones.get(pk)
        if correccion is None or desde not in correccion.atrasados:
            raise ValidationError("Algunos pagos cambiaron mientras revisabas. Vuelve a revisar la lista.")
        _mover(correccion, desde, usar_fecha_limite)
        cortes.al_cambiar_deuda(correccion.cliente)
    return len(elegidos)
