"""Calendario para marcar qué meses cubre un pago, en Registrar pago y en Soportes."""

from datetime import datetime

from django.core.exceptions import ValidationError
from django.utils import timezone

from ..models import Cliente
from ..servicios import facturacion, pagos


def leer_meses(claves):
    try:
        return [datetime.strptime(clave, "%Y-%m").date() for clave in claves]
    except ValueError:
        raise ValidationError("Uno de los meses marcados no es válido. Revisa el calendario.")


class Calendario:
    def __init__(self, cliente):
        self.cliente = cliente
        self.por_revisar = Cliente.objects.por_revisar().filter(pk=cliente.pk).exists()
        self.anios = pagos.calendario(cliente)
        self.por_pagar = {
            c.clave: c for casillas in self.anios.values() for c in casillas if c.se_paga
        }

    def _de_tipo(self, tipo):
        return [clave for clave, c in self.por_pagar.items() if c.tipo == tipo]

    @property
    def deudas(self):
        return self._de_tipo("debe")

    @property
    def adelantos(self):
        return self._de_tipo("adelanto")

    def sumar(self, claves):
        return sum(self.por_pagar[clave].valor for clave in claves)

    def que_cubre(self, valor):
        """Los meses que debe, del más antiguo en adelante, hasta donde alcance el valor."""
        claves, resto = [], valor or 0
        for clave in self.deudas:
            if resto <= 0:
                break
            claves.append(clave)
            resto -= self.por_pagar[clave].valor
        return claves

    def exigir_marcas(self, claves):
        if not self.por_pagar:
            raise ValidationError(
                f"{self.cliente} no tiene meses por pagar. Revisa su estado y su valor mensual."
            )
        if not claves:
            raise ValidationError("Marca en el calendario los meses que cubre este pago.")

    def contexto(self, elegidos, solo_marcados=False, valor_fijo=False):
        visibles = [int(clave[:4]) for clave in elegidos if clave in self.por_pagar]
        actual = facturacion.mes_por_facturar().year if self.por_revisar else timezone.localdate().year
        return {
            "elegidos": elegidos,
            "anios": [
                (anio, casillas, sum(c.tipo == "debe" for c in casillas))
                for anio, casillas in self.anios.items()
            ],
            "anio": min(visibles) if visibles else min(actual, max(self.anios, default=actual)),
            "calendario": {
                "porRevisar": self.por_revisar,
                "soloMarcados": solo_marcados,
                "valorFijo": valor_fijo,
                "ultimoMes": f"{facturacion.mes_por_facturar():%Y-%m}",
                "meses": [
                    {"clave": clave, "mes": facturacion.nombre_mes(c.periodo), "valor": c.valor,
                     "tipo": c.tipo}
                    for clave, c in self.por_pagar.items()
                ],
            },
        }
