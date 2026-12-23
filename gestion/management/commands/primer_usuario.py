from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Pide crear el usuario de ingreso, solo si todavía no existe ninguno."

    def handle(self, *args, **options):
        if get_user_model().objects.exists():
            return
        self.stdout.write("Crea tu usuario. La contraseña no se ve mientras la escribes.")
        call_command("createsuperuser", email="")
