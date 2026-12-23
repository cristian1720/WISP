from .servicios import facturacion


class DeudasAlDia:
    """Antes de cada página, factura los meses terminados que siguen al último pagado.

    Se hace aquí y no al registrar el pago para que también cuente el mes que acaba de
    terminar y los clientes que ya tenían pagos de antes.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            facturacion.facturar_despues_del_ultimo_pago()
        return self.get_response(request)
