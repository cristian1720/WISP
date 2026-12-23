"""Avisos de pago por WhatsApp: a quién le toca hoy y con qué texto.

Nada se envía solo: se arma el enlace que abre WhatsApp con el mensaje escrito.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import quote

from django.utils import timezone
from django.utils.formats import date_format

from ..models import Cliente, Configuracion, Factura, Recordatorio
from ..templatetags.formato import pesos
from .facturacion import mes_anterior, nombre_mes

INDICATIVO = "57"


@dataclass
class Aviso:
    """Un mensaje listo para enviar."""

    factura: Factura
    tipo: str
    texto: str
    numero: str  # vacío si el cliente no tiene un WhatsApp válido

    @property
    def tipo_texto(self):
        return Recordatorio.Tipo(self.tipo).label

    @property
    def enlace(self):
        return enlace_whatsapp(self.numero, self.texto)


def enlace_whatsapp(numero, texto):
    return f"https://wa.me/{numero}?text={quote(texto, safe='')}"


def numero_whatsapp(telefono):
    """Número con indicativo y sin signos, o vacío si no sirve para WhatsApp."""
    digitos = re.sub(r"\D", "", telefono)
    if telefono.strip().startswith("+"):
        return digitos if 8 <= len(digitos) <= 15 else ""
    if re.fullmatch(r"3\d{9}", digitos):
        return INDICATIVO + digitos
    return digitos if re.fullmatch(INDICATIVO + r"3\d{9}", digitos) else ""


def tipo_para_hoy(factura, configuracion):
    """El recordatorio reemplaza al primer aviso cuando se acerca la fecha límite."""
    desde = factura.vencimiento - timedelta(days=configuracion.dias_recordatorio)
    if timezone.localdate() >= desde:
        return Recordatorio.Tipo.RECORDATORIO
    return Recordatorio.Tipo.DISPONIBLE


def llenar(plantilla, cliente, configuracion, **datos):
    """Reemplaza los datos entre llaves de una plantilla."""
    datos |= {
        "nombre": cliente.nombre.title() if cliente.nombre.isupper() else cliente.nombre,
        "empresa": configuracion.nombre_empresa,
        "pago": configuracion.medios_pago,
    }
    lineas = plantilla.replace("\r\n", "\n").split("\n")
    if not configuracion.medios_pago:
        lineas = [linea for linea in lineas if "{pago}" not in linea]
    # Se reemplaza en una sola pasada para no alterar llaves que vengan en los datos.
    return re.sub(
        r"\{(\w+)\}", lambda m: datos.get(m[1], m[0]), "\n".join(lineas)
    ).strip()


def dia_y_mes(fecha):
    return date_format(fecha, "j \\d\\e F").lower()


def redactar(tipo, factura, configuracion):
    """Texto de una factura por vencer. La factura debe venir de con_saldo()."""
    plantilla = {
        Recordatorio.Tipo.DISPONIBLE: configuracion.texto_disponible,
        Recordatorio.Tipo.RECORDATORIO: configuracion.texto_recordatorio,
    }[tipo]
    return llenar(
        plantilla, factura.cliente, configuracion,
        mes=nombre_mes(factura.periodo),
        valor=pesos(factura.saldo),
        fecha=dia_y_mes(factura.vencimiento),
    )


def preparar(factura, configuracion):
    tipo = tipo_para_hoy(factura, configuracion)
    return Aviso(
        factura,
        tipo,
        redactar(tipo, factura, configuracion),
        numero_whatsapp(factura.cliente.telefono),
    )


def por_enviar():
    """Avisos que tocan hoy y aún no se han enviado, primero los más urgentes."""
    configuracion = Configuracion.actual()
    enviados = set(Recordatorio.objects.values_list("factura_id", "tipo"))
    facturas = (
        Factura.objects.con_saldo().por_estado(Factura.PENDIENTE).select_related("cliente")
    )
    avisos = [preparar(factura, configuracion) for factura in facturas]
    avisos = [a for a in avisos if (a.factura.pk, a.tipo) not in enviados]
    avisos.sort(key=lambda a: (a.factura.vencimiento, a.factura.cliente.nombre))
    return avisos


@dataclass
class Atraso:
    """Un cliente con varias facturas vencidas y su aviso de suspensión."""

    cliente: Cliente
    facturas: list  # de la más antigua a la más reciente
    configuracion: Configuracion
    avisado: Recordatorio | None = None

    @property
    def total(self):
        return sum(factura.saldo for factura in self.facturas)

    @property
    def numero(self):
        return numero_whatsapp(self.cliente.telefono)

    @property
    def limite(self):
        """Último día que se le dio para pagar, o None si no se ha avisado."""
        if self.avisado:
            dia = timezone.localtime(self.avisado.creado).date()
            return dia + timedelta(days=self.configuracion.plazo_suspension)

    @property
    def plazo_vencido(self):
        return self.limite is not None and self.limite < timezone.localdate()

    @property
    def texto(self):
        limite = timezone.localdate() + timedelta(days=self.configuracion.plazo_suspension)
        return llenar(
            self.configuracion.texto_suspension, self.cliente, self.configuracion,
            meses=nombrar_meses([factura.periodo for factura in self.facturas]),
            valor=pesos(self.total),
            fecha=dia_y_mes(limite),
        )

    @property
    def enlace(self):
        return enlace_whatsapp(self.numero, self.texto)


def nombrar_meses(periodos):
    """octubre, noviembre y diciembre de 2026"""
    partes = [
        date_format(mes, "F").lower()
        if siguiente and siguiente.year == mes.year
        else nombre_mes(mes)
        for mes, siguiente in zip(periodos, [*periodos[1:], None])
    ]
    return " y ".join(filter(None, [", ".join(partes[:-1]), partes[-1]]))


def atrasados():
    """Clientes activos que llegaron al límite de facturas vencidas, primero los que más deben.

    Quien no tiene pagos registrados ni meses revisados no aparece: no se sabe qué debe.
    """
    configuracion = Configuracion.actual()
    vencidas = (
        Factura.objects.con_saldo()
        .por_estado(Factura.VENCIDA)
        .filter(cliente__estado=Cliente.Estado.ACTIVO)
        .exclude(cliente__in=Cliente.objects.sin_deuda_conocida().order_by().values("pk"))
        .select_related("cliente")
        .order_by("periodo")
    )
    por_cliente = defaultdict(list)
    for factura in vencidas:
        por_cliente[factura.cliente].append(factura)
    avisos = {
        aviso.factura_id: aviso
        for aviso in Recordatorio.objects.filter(tipo=Recordatorio.Tipo.SUSPENSION)
    }
    lista = [
        # Si vence otra factura después del aviso, el cliente vuelve a quedar sin avisar.
        Atraso(cliente, facturas, configuracion, avisos.get(facturas[-1].pk))
        for cliente, facturas in por_cliente.items()
        if len(facturas) >= configuracion.meses_suspension
    ]
    return sorted(lista, key=lambda a: (a.avisado is not None, -a.total, a.cliente.nombre))


def ejemplos(configuracion):
    """Los textos con un cliente inventado, para revisarlos antes de usarlos."""
    hoy = timezone.localdate()
    cliente = Cliente(nombre="Ana Ruiz")
    mes = mes_anterior(hoy)
    vencimiento = hoy.replace(day=configuracion.dia_vencimiento)
    facturas = [
        Factura(cliente=cliente, periodo=periodo, vencimiento=vencimiento)
        for periodo in (mes_anterior(mes), mes)
    ]
    for factura in facturas:
        factura.saldo = 60000
    por_vencer = [Recordatorio.Tipo.DISPONIBLE, Recordatorio.Tipo.RECORDATORIO]
    return [
        *((tipo.label, redactar(tipo, facturas[-1], configuracion)) for tipo in por_vencer),
        (Recordatorio.Tipo.SUSPENSION.label, Atraso(cliente, facturas, configuracion).texto),
    ]
