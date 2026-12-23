"""Avisos de pago por WhatsApp: a quién le toca hoy y con qué texto.

Nada se envía solo: se arma el enlace que abre WhatsApp con el mensaje escrito.
"""

import re
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import quote

from django.utils import timezone
from django.utils.formats import date_format

from ..models import Cliente, Configuracion, Factura, Recordatorio
from ..templatetags.formato import pesos
from .facturacion import nombre_mes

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
        return f"https://wa.me/{self.numero}?text={quote(self.texto, safe='')}"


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


def redactar(tipo, factura, configuracion):
    """Llena el texto. La factura debe venir de con_saldo()."""
    plantilla = {
        Recordatorio.Tipo.DISPONIBLE: configuracion.texto_disponible,
        Recordatorio.Tipo.RECORDATORIO: configuracion.texto_recordatorio,
    }[tipo]
    nombre = factura.cliente.nombre
    datos = {
        "nombre": nombre.title() if nombre.isupper() else nombre,
        "empresa": configuracion.nombre_empresa,
        "mes": nombre_mes(factura.periodo),
        "valor": pesos(factura.saldo),
        "fecha": date_format(factura.vencimiento, "j \\d\\e F").lower(),
        "pago": configuracion.medios_pago,
    }
    lineas = plantilla.replace("\r\n", "\n").split("\n")
    if not configuracion.medios_pago:
        lineas = [linea for linea in lineas if "{pago}" not in linea]
    # Se reemplaza en una sola pasada para no alterar llaves que vengan en los datos.
    return re.sub(
        r"\{(\w+)\}", lambda m: datos.get(m[1], m[0]), "\n".join(lineas)
    ).strip()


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


def ejemplos(configuracion):
    """Los dos textos con un cliente inventado, para revisarlos antes de usarlos."""
    hoy = timezone.localdate()
    factura = Factura(
        cliente=Cliente(nombre="Ana Ruiz"),
        periodo=(hoy.replace(day=1) - timedelta(days=1)).replace(day=1),
        vencimiento=hoy.replace(day=configuracion.dia_vencimiento),
    )
    factura.saldo = 60000
    return [(tipo.label, redactar(tipo, factura, configuracion)) for tipo in Recordatorio.Tipo]
