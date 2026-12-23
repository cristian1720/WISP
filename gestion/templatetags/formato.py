from django import template

register = template.Library()


@register.filter
def pesos(valor):
    """60000 -> $ 60.000"""
    return f"$ {int(valor or 0):,}".replace(",", ".")


@register.filter
def fecha_iso(texto):
    """2025-03-05 -> 05/03/2025"""
    return "/".join(reversed(texto.split("-"))) if texto else ""
