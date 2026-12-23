from django.core.management.base import BaseCommand

from gestion.servicios import facturacion


class Command(BaseCommand):
    help = "Genera las facturas que falten del último mes completo. Se puede repetir sin duplicar."

    def handle(self, *args, **options):
        periodo = facturacion.mes_por_facturar()
        creadas = facturacion.generar(periodo)
        self.stdout.write(f"{facturacion.nombre_mes(periodo)}: {creadas} facturas nuevas")
