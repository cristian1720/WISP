from datetime import date, datetime, timedelta
from unittest.mock import patch

from django.utils import timezone

from gestion.models import Configuracion, Corte, Recordatorio
from gestion.servicios import cortes, facturacion, importacion, pagos
from gestion.servicios.router import Equipo, ErrorDeRouter, RouterSimulado

from .test_facturacion import HOY, Base


class CortesTest(Base):
    def setUp(self):
        super().setUp()
        self.ana = self.crear_cliente(
            "ANA RUIZ", telefono="3000000001", ip="10.0.0.5", pagos_revisados=HOY,
            instalado=date(2025, 11, 1),
        )
        for mes, vence in ((date(2025, 11, 1), date(2025, 12, 10)), (date(2025, 12, 1), date(2026, 1, 10))):
            facturacion.generar(mes, vence)
        self.url = f"/cortes/{self.ana.pk}/"

    def avisar(self, dias=4):
        aviso = Recordatorio.objects.create(
            factura=self.ana.facturas.first(), tipo="suspension", enviado_por=self.usuario
        )
        creado = timezone.make_aware(datetime.combine(HOY - timedelta(days=dias), datetime.min.time()))
        Recordatorio.objects.filter(pk=aviso.pk).update(creado=creado)

    def dudas(self):
        return cortes.revisar(self.ana).dudas

    def equipo(self, **datos):
        return patch.object(RouterSimulado, "consultar", return_value=Equipo(**datos))

    def pagar(self, valor):
        with self.captureOnCommitCallbacks(execute=True):
            pagos.registrar(self.ana, valor, HOY, "efectivo", "", self.usuario)

    def test_suspende_y_vuelve_al_pagar_todo_lo_vencido(self):
        self.avisar()
        self.assertEqual(self.dudas(), [])
        self.assertRedirects(self.client.post(self.url), self.ana.get_absolute_url())
        self.assertEqual(self.ana.corte.ip, "10.0.0.5")
        self.assertContains(self.client.get("/cortes/"), "$ 120.000")
        self.pagar(60000)
        self.assertTrue(self.ana.corte)
        self.pagar(60000)
        self.assertIsNone(self.ana.corte)

    def test_el_aviso_y_su_plazo(self):
        self.assertIn("No se le ha enviado el aviso de suspensión.", self.dudas())
        self.avisar(dias=3)  # hoy es el último día
        self.assertIn("Tiene plazo para pagar hasta el 5 de marzo.", self.dudas())
        self.assertNotContains(self.client.get("/recordatorios/suspension/"), self.url)
        self.reloj.return_value = HOY + timedelta(days=1)
        self.assertEqual(self.dudas(), [])
        self.assertContains(self.client.get("/recordatorios/suspension/"), self.url)

    def test_hay_que_aceptar_cada_duda(self):
        self.client.post(self.url)
        self.client.post(self.url, {"acepta": ["otra"]})
        self.assertIsNone(self.ana.corte)
        self.client.post(self.url, {"acepta": self.dudas()})
        self.assertTrue(self.ana.corte)

    def test_la_ip_la_usa_otro_equipo(self):
        self.avisar()
        with self.equipo(en_router="ANA RUIZ PROVIDENCIA", en_antena="AP NORTE"):
            self.assertEqual(self.dudas(), ["La antena de 10.0.0.5 dice «AP NORTE», no «ANA RUIZ»."])
        with self.equipo(en_router="Ana Ruíz 12-12-23"):
            self.assertIn("no respondió", self.dudas()[0])

    def test_nunca_suspende_equipos_de_red(self):
        Configuracion(equipos_red="10.0.0.1\r\n10.0.0.5").save()
        self.client.post(self.url, {"acepta": self.dudas()})
        self.assertIsNone(self.ana.corte)
        self.assertContains(self.client.get(self.url), "nunca se suspenden")

    def test_sin_ip_o_retirado(self):
        for cambio in ({"ip": None}, {"estado": "retirado"}):
            with self.subTest(cambio):
                cliente = self.crear_cliente("Luis", **{"ip": "10.0.0.6", **cambio})
                self.assertTrue(cortes.revisar(cliente).impedimentos)

    def test_el_router_falla_al_suspender(self):
        with patch.object(RouterSimulado, "suspender", side_effect=ErrorDeRouter("sin red")):
            respuesta = self.client.post(self.url, {"acepta": self.dudas()}, follow=True)
        self.assertContains(respuesta, "sin red")
        self.assertFalse(Corte.objects.exists())

    def test_el_router_falla_al_reactivar(self):
        cortes.suspender(self.ana, self.usuario)
        with patch.object(RouterSimulado, "reactivar", side_effect=ErrorDeRouter("sin red")):
            self.pagar(120000)
        self.assertEqual(self.ana.corte.error, "sin red")
        self.assertContains(self.client.get("/"), "1 cliente ya pagó y sigue sin servicio")
        self.client.post(f"{self.url}reactivar/")
        self.assertIsNone(self.ana.corte)

    def test_suspendido_no_cambia_de_ip(self):
        cortes.suspender(self.ana, self.usuario)
        datos = {
            "nombre": "ANA RUIZ", "plan": self.plan.pk, "valor_mensual": 60000,
            "fecha_instalacion": "2025-11-01", "ip": "10.0.0.5", "estado": "activo",
        }
        editar = f"{self.ana.get_absolute_url()}editar/"
        for cambio in ({"ip": "10.0.0.9"}, {"estado": "retirado"}):
            self.assertContains(self.client.post(editar, datos | cambio), "Reactívalo antes")
        self.assertRedirects(self.client.post(editar, datos), self.ana.get_absolute_url())
        fila = {"nombre": "ANA RUIZ", "ip": "10.0.0.9", "errores": []}
        self.assertEqual(importacion.analizar([fila])[0]["accion"], "error")
        self.assertEqual(importacion.analizar([fila | {"ip": "10.0.0.5"}])[0]["accion"], "igual")

    def test_mismo_nombre(self):
        for cliente, equipo, igual in (
            ("Marleny Taimal", "Marleny Taimal cuaspud rosal", True),
            ("José Muñoz", "JOSE MUNOZ", True),
            ("Fernando Narváez", "FERNANDO PEREZ", False),
            ("Ana", "ANA RUIZ", True),
        ):
            with self.subTest(cliente):
                self.assertEqual(cortes.mismo_nombre(cliente, equipo), igual)
