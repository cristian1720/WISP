from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase


@patch("gestion.management.commands.primer_usuario.call_command")
class PrimerUsuarioTest(TestCase):
    def test_solo_pide_usuario_si_no_hay(self, crear):
        call_command("primer_usuario", stdout=StringIO())
        crear.assert_called_once_with("createsuperuser", email="")
        crear.reset_mock()
        get_user_model().objects.create_user("dueno")
        call_command("primer_usuario")
        crear.assert_not_called()
