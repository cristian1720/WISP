from django.core.management.base import BaseCommand
from django.utils import timezone

from gestion.servicios import facturacion


class Command(BaseCommand):
    help = "Genera las facturas que falten del mes actual. Se puede repetir sin duplicar."

    def handle(self, *args, **options):
        periodo = timezone.localdate().replace(day=1)
        creadas = facturacion.generar(periodo)
        self.stdout.write(f"{facturacion.nombre_mes(periodo)}: {creadas} facturas nuevas")
