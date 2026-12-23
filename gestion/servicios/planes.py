"""Clientes cuyo plan o valor no coincide con los planes que se venden."""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction

from ..models import Cliente, Plan
from ..templatetags.formato import pesos

VALOR_MAXIMO = 100_000_000


@dataclass
class Revision:
    cliente: Cliente
    motivo: str
    sugerido: Plan | None = None  # solo si paga justo lo que vale un plan y nada lo contradice


def _revisar(cliente, por_valor):
    valor, plan = cliente.valor_mensual, cliente.plan
    if not valor:
        return Revision(cliente, "No tiene valor a pagar")
    if plan.vigente:
        return Revision(cliente, f"{plan} vale {pesos(plan.valor)}, pero paga {pesos(valor)}")
    iguales = por_valor.get(valor, [])
    if len(iguales) == 1:
        return Revision(cliente, f"Paga lo mismo que {iguales[0]}", iguales[0])
    return Revision(cliente, f"Paga {pesos(valor)} y ningún plan vale eso")


def por_revisar():
    """Primero los casos sin sugerencia, que son los que hay que decidir a mano."""
    por_valor = {}
    for plan in Plan.objects.filter(vigente=True):
        por_valor.setdefault(plan.valor, []).append(plan)
    clientes = Cliente.objects.plan_por_revisar().select_related("plan")
    lista = [_revisar(cliente, por_valor) for cliente in clientes]
    return sorted(lista, key=lambda r: r.sugerido is not None)


@transaction.atomic
def aplicar(cambios):
    """Guarda {cliente_id: (plan_id, valor)}. No toca las facturas que ya existen."""
    planes = Plan.objects.filter(vigente=True).in_bulk()
    clientes = Cliente.objects.plan_por_revisar().in_bulk(cambios)
    for pk, (plan_id, valor) in cambios.items():
        cliente, plan = clientes.get(pk), planes.get(plan_id)
        if cliente is None or plan is None:
            raise ValidationError("Algunos datos cambiaron mientras revisabas. Vuelve a revisar la lista.")
        if not 0 < valor <= VALOR_MAXIMO:
            raise ValidationError(f"Escribe cuánto paga {cliente} al mes.")
        cliente.plan, cliente.valor_mensual = plan, valor
        cliente.save(update_fields=["plan", "valor_mensual"])
    return len(cambios)
