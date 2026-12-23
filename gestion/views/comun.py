from django.core.paginator import Paginator


def paginar(request, consulta, por_pagina=50):
    return Paginator(consulta, por_pagina).get_page(request.GET.get("pagina"))
