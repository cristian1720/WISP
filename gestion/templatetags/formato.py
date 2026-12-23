from django import template

register = template.Library()


@register.filter
def pesos(valor):
    """60000 -> $ 60.000"""
    return f"$ {int(valor or 0):,}".replace(",", ".")


@register.filter
def pesos_corto(valor):
    """1500000 -> $ 1,5 M y 60000 -> $ 60 mil. Para los ejes de las gráficas."""
    if valor >= 1_000_000:
        return f"$ {valor / 1_000_000:g} M".replace(".", ",")
    return f"$ {valor // 1000} mil" if valor else "$ 0"


@register.filter
def fecha_iso(texto):
    """2025-03-05 -> 05/03/2025"""
    return "/".join(reversed(texto.split("-"))) if texto else ""
