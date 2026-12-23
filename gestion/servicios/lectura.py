"""Lectura de las fotos de soportes de pago.

El reconocimiento de texto corre en este mismo equipo: las fotos no se envían a
ningún servicio externo y no tiene costo por uso.
"""

import logging
import re
from datetime import date
from functools import lru_cache

from django.utils import timezone

from ..models import Pago
from .importacion import leer_valor, normalizar

registro = logging.getLogger(__name__)

MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
MONTO = re.compile(r"\$\s*(\d[\d.,]*\d|\d)")
FECHA_TEXTO = re.compile(
    r"(\d{1,2})\s*(?:de)?\s*(" + "|".join(MESES) + r")[a-z]*\.?\s*(?:de|del)?\s*,?\s*(\d{4})"
)
FECHA_NUMEROS = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")
CODIGO = re.compile(r"\b([A-Z]{0,4}\d{5,20})\b")


@lru_cache(maxsize=1)
def _motor():
    from rapidocr import RapidOCR

    return RapidOCR()


def leer_texto(contenido):
    """Devuelve las líneas de texto de la foto, o vacío si no se pudo leer."""
    try:
        resultado = _motor()(contenido)
    except Exception:  # sin lectura automática el soporte se completa a mano
        registro.exception("No se pudo leer un soporte")
        return ""
    return "\n".join(resultado.txts or [])


def _buscar_valor(lineas):
    montos = []
    for numero, linea in enumerate(lineas):
        for encontrado in MONTO.findall(linea):
            try:
                valor = leer_valor(encontrado)
            except ValueError:
                continue
            if valor:
                titulo = normalizar(" ".join(lineas[max(0, numero - 1) : numero + 1]))
                montos.append((bool(re.search(r"cuanto|valor|monto|total", titulo)), valor))
    # Se prefiere el monto rotulado como valor antes que cualquier otro.
    montos.sort(key=lambda monto: not monto[0])
    return montos[0][1] if montos else None


def _buscar_fecha(lineas):
    texto = "\n".join(lineas).lower()
    candidatas = [
        (int(ano), MESES.index(mes) + 1, int(dia)) for dia, mes, ano in FECHA_TEXTO.findall(texto)
    ] + [(int(ano), int(mes), int(dia)) for dia, mes, ano in FECHA_NUMEROS.findall(texto)]
    for candidata in candidatas:
        try:
            fecha = date(*candidata)
        except ValueError:
            continue
        if fecha <= timezone.localdate():
            return fecha
    return None


def _buscar_referencia(lineas):
    for numero, linea in enumerate(lineas):
        if re.search(r"referencia|comprobante|aprobacion|transaccion", normalizar(linea)):
            for siguiente in lineas[numero : numero + 2]:
                encontrado = CODIGO.search(siguiente.upper())
                if encontrado:
                    return encontrado[1]
    return ""


def _buscar_metodo(texto):
    if "daviplata" in texto:
        return Pago.Metodo.DAVIPLATA
    # Un envío de Nequi a un banco también menciona al banco: manda Nequi.
    if "nequi" in texto or "de donde salio la plata" in texto:
        return Pago.Metodo.NEQUI
    if re.search(r"bancolombia|davivienda|banco|bre b", texto):
        return Pago.Metodo.TRANSFERENCIA
    return Pago.Metodo.NEQUI


def interpretar(texto):
    """Saca valor, fecha, referencia y medio de pago del texto de un soporte."""
    lineas = [linea.strip() for linea in texto.splitlines() if linea.strip()]
    return {
        "valor": _buscar_valor(lineas),
        "fecha": _buscar_fecha(lineas),
        "referencia": _buscar_referencia(lineas),
        "metodo": _buscar_metodo(normalizar(texto)),
    }
