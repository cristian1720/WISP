from django.conf import settings

from .models import Configuracion


def empresa(request):
    return {"empresa": Configuracion.actual().nombre_empresa, "version": settings.VERSION}
