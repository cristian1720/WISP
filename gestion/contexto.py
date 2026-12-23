from .models import Configuracion


def empresa(request):
    return {"empresa": Configuracion.actual().nombre_empresa}
