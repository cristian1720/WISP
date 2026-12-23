"""Suspender y reactivar el servicio de un cliente.

Antes de suspender se comprueba que la IP siga siendo suya: en el router puede haber
nombres viejos, y cortar una antena principal dejaría sin servicio a muchos clientes.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import Cliente, Configuracion, Corte, Factura, Soporte
from . import recordatorios
from .router import Equipo, ErrorDeRouter, conectar


@dataclass
class Revision:
    """Lo que se sabe de un cliente antes de suspenderlo."""

    vencidas: list
    equipo: Equipo | None = None
    impedimentos: list = field(default_factory=list)  # no se puede suspender
    dudas: list = field(default_factory=list)  # se puede, si la persona las acepta

    @property
    def total(self):
        return sum(factura.saldo for factura in self.vencidas)


def en_curso():
    return Corte.objects.filter(reactivado=None).select_related("cliente")


def facturas_vencidas(cliente):
    return list(
        Factura.objects.con_saldo()
        .por_estado(Factura.VENCIDA)
        .filter(cliente=cliente)
        .order_by("periodo")
    )


def _palabras(nombre):
    sin_tildes = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
    return set(re.findall(r"[a-z]{3,}", sin_tildes.lower()))


def mismo_nombre(cliente, equipo):
    """Los equipos suelen agregar la vereda o la fecha, o traer solo un apellido."""
    del_cliente = _palabras(cliente)
    return len(del_cliente & _palabras(equipo)) >= min(2, max(1, len(del_cliente)))


def _comprobar_equipo(revision, cliente):
    try:
        equipo = revision.equipo = conectar().consultar(cliente.ip)
    except ErrorDeRouter as error:
        revision.impedimentos.append(f"No se pudo consultar el router: {error}")
        return
    # Manda la antena: el nombre del router puede ser de alguien que ya no usa esa IP.
    if not equipo.en_antena:
        revision.dudas.append(
            f"La antena de {cliente.ip} no respondió, así que no se pudo comprobar de quién es."
        )
    elif not mismo_nombre(cliente.nombre, equipo.en_antena):
        revision.dudas.append(
            f"La antena de {cliente.ip} dice «{equipo.en_antena}», no «{cliente.nombre}»."
        )
    if equipo.en_router and not mismo_nombre(cliente.nombre, equipo.en_router):
        revision.dudas.append(
            f"En el router, {cliente.ip} está a nombre de «{equipo.en_router}»."
        )


def revisar(cliente):
    revision = Revision(facturas_vencidas(cliente))
    if cliente.estado != Cliente.Estado.ACTIVO:
        revision.impedimentos.append("El cliente está retirado.")
    elif cliente.corte:
        revision.impedimentos.append("Su servicio ya está suspendido.")
    elif not cliente.ip:
        revision.impedimentos.append("No tiene dirección IP guardada.")
    elif cliente.ip in Configuracion.actual().equipos_red.split():
        revision.impedimentos.append(
            f"{cliente.ip} está en Ajustes entre los equipos que nunca se suspenden."
        )
    else:
        _comprobar_equipo(revision, cliente)

    if not revision.vencidas:
        revision.dudas.append("No tiene facturas vencidas.")
    else:
        atraso = next((a for a in recordatorios.atrasados() if a.cliente == cliente), None)
        if not atraso:
            revision.dudas.append("Todavía no llega al atraso para avisarle suspensión.")
        elif not atraso.avisado:
            revision.dudas.append("No se le ha enviado el aviso de suspensión.")
        elif not atraso.plazo_vencido:
            revision.dudas.append(
                f"Tiene plazo para pagar hasta el {recordatorios.dia_y_mes(atraso.limite)}."
            )
    if Cliente.objects.por_revisar().filter(pk=cliente.pk).exists():
        revision.dudas.append("Tiene meses sin revisar: su deuda puede estar incompleta.")
    if soportes := Soporte.por_estado(Soporte.PENDIENTE).count():
        revision.dudas.append(
            f"Hay {soportes} soporte{'s' if soportes > 1 else ''} de pago por confirmar. "
            "Revisa que ninguno sea suyo."
        )
    return revision


def suspender(cliente, usuario):
    """Lanza ErrorDeRouter si no se pudo; en ese caso no queda anotado como suspendido."""
    try:
        with transaction.atomic():
            corte = Corte.objects.create(cliente=cliente, ip=cliente.ip, suspendido_por=usuario)
            conectar().suspender(corte.ip, cliente.nombre)
    except IntegrityError:
        raise ErrorDeRouter("ese cliente o esa IP ya están suspendidos.")
    return corte


def reactivar(corte):
    """Si el router falla, el corte sigue en curso con el motivo anotado."""
    try:
        conectar().reactivar(corte.ip)
    except ErrorDeRouter as error:
        corte.error = str(error)[:200]
        corte.save(update_fields=["error"])
        raise
    corte.reactivado, corte.error = timezone.now(), ""
    corte.save(update_fields=["reactivado", "error"])


def al_cambiar_deuda(cliente):
    """Se llama una vez por cada operación que pueda quitarle deuda a un cliente.

    Espera a que todo quede guardado: si el router no responde, el pago no se pierde.
    """
    transaction.on_commit(lambda: _reactivar_si_no_debe(cliente))


def _reactivar_si_no_debe(cliente):
    corte = cliente.corte
    if corte and not facturas_vencidas(cliente):
        try:
            reactivar(corte)
        except ErrorDeRouter:
            pass  # Queda anotado en el corte y se avisa en Inicio.
