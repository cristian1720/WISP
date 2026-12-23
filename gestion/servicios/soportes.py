"""Soportes de pago: desde que se sube la foto hasta que se confirma el pago."""

import hashlib
import io
import re

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image

from ..models import Cliente, Factura, Pago, Soporte
from . import facturacion, lectura
from .importacion import normalizar

FORMATOS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
MAX_PIXELES = 40_000_000


class SoporteRepetido(Exception):
    def __init__(self, soporte):
        self.soporte = soporte


def _formato(contenido):
    """Comprueba que sea una imagen de verdad, sin confiar en el nombre del archivo."""
    try:
        with Image.open(io.BytesIO(contenido)) as imagen:
            formato, (ancho, alto) = imagen.format, imagen.size
            if formato not in FORMATOS or ancho * alto > MAX_PIXELES:
                raise ValidationError("Usa fotos JPG, PNG o WEBP de tamaño normal.")
            imagen.verify()
    except ValidationError:
        raise
    except Exception as error:  # Pillow lanza tipos muy distintos con archivos dañados
        raise ValidationError("No es una imagen o está dañada.") from error
    return FORMATOS[formato]


def recibir(contenido, usuario):
    """Guarda la foto y lo que se pudo leer de ella. No registra ningún pago."""
    extension = _formato(contenido)
    huella = hashlib.sha256(contenido).hexdigest()
    repetido = Soporte.objects.filter(huella=huella).first()
    if repetido:
        raise SoporteRepetido(repetido)
    texto = lectura.leer_texto(contenido)
    soporte = Soporte(huella=huella, texto=texto, subido_por=usuario, **lectura.interpretar(texto))
    soporte.foto.save(f"{huella[:32]}.{extension}", ContentFile(contenido), save=False)
    soporte.save()
    return soporte


def proponer_cliente(soporte):
    """Devuelve (cliente, motivo), o (None, "") si hay dudas.

    Solo propone cuando el nombre o el teléfono señalan a un único cliente. El valor
    no basta, porque muchos clientes pagan lo mismo.
    """
    palabras = set(normalizar(soporte.texto).split())
    numeros = re.sub(r"[^\d\n]", "", soporte.texto).split("\n")
    por_telefono, por_nombre = [], []
    for cliente in Cliente.objects.exclude(estado=Cliente.Estado.RETIRADO):
        telefono = re.sub(r"\D", "", cliente.telefono)[-10:]
        if len(telefono) == 10 and any(numero.endswith(telefono) for numero in numeros):
            por_telefono.append(cliente)
        # «Ana Ruiz - Luis Mora» es un servicio a nombre de dos personas.
        coincidencias = 0
        for persona in re.split(r"[-/()]", cliente.nombre):
            partes = {parte for parte in normalizar(persona).split() if len(parte) > 2}
            coincidencias = max(coincidencias, len(partes & palabras))
        if coincidencias >= 2:
            por_nombre.append((coincidencias, cliente))
    if len(por_telefono) == 1:
        return por_telefono[0], "Su teléfono aparece en el soporte."
    if por_nombre:
        mejor = max(coincidencias for coincidencias, _ in por_nombre)
        mejores = [cliente for coincidencias, cliente in por_nombre if coincidencias == mejor]
        if len(mejores) == 1:
            return mejores[0], "Su nombre aparece en el soporte."
    return None, ""


def facturas_por_pagar(cliente):
    return list(
        Factura.objects.con_saldo()
        .vigentes()
        .filter(cliente=cliente, saldo__gt=0)
        .order_by("periodo")
    )


def repartir(cliente, valor):
    """Aplica el valor a las facturas pendientes, primero las más antiguas."""
    reparto, resto = [], valor
    for factura in facturas_por_pagar(cliente):
        if resto <= 0:
            break
        abono = min(resto, factura.saldo)
        reparto.append((factura, abono))
        resto -= abono
    return reparto, resto


@transaction.atomic
def confirmar(soporte_id, cliente, valor, fecha, metodo, referencia, usuario):
    """Registra los pagos del soporte. Si algo falla, no guarda nada."""
    soporte = Soporte.objects.select_for_update().get(pk=soporte_id)
    if soporte.estado != Soporte.PENDIENTE:
        raise ValidationError("Este soporte ya no está por confirmar.")
    facturacion.exigir_referencia_nueva(metodo, referencia)
    reparto, resto = repartir(cliente, valor)
    if not reparto:
        raise ValidationError(f"{cliente} no tiene facturas pendientes.")
    if resto:
        raise ValidationError(
            f"El pago supera lo que debe {cliente}. Si adelantó un mes, primero genera esa factura."
        )
    for factura, abono in reparto:
        pago = Pago(
            valor=abono, fecha=fecha, metodo=metodo, referencia=referencia,
            registrado_por=usuario, soporte=soporte,
        )
        facturacion.guardar_pago(pago, factura.pk)
    return reparto
