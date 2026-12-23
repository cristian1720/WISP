"""Conexión con el router que da o quita el servicio.

Por ahora solo existe un router simulado: nada de lo que se haga aquí llega al MikroTik.

El real usará una lista de direcciones llamada LISTA. Una regla del firewall, creada una sola
vez, bloquea el tráfico de las IP que estén en ella, así que suspender es agregar la IP y
reactivar es quitarla. No se tocan las colas ni la configuración de los clientes.
"""

from dataclasses import dataclass

from ..models import Cliente

LISTA = "wisp-suspendidos"


class ErrorDeRouter(Exception):
    """El router no respondió o rechazó el cambio. El mensaje se le muestra a la persona."""


@dataclass
class Equipo:
    """Lo que hay hoy en una IP."""

    en_router: str = ""  # nombre de su cola de velocidad
    en_antena: str = ""  # nombre que responde la antena, vacío si está apagada


class RouterSimulado:
    simulado = True

    def consultar(self, ip):
        cliente = Cliente.objects.filter(ip=ip, estado=Cliente.Estado.ACTIVO).first()
        nombre = cliente.nombre if cliente else ""
        return Equipo(nombre, nombre)

    def suspender(self, ip, nombre):
        pass

    def reactivar(self, ip):
        pass


def conectar():
    return RouterSimulado()
