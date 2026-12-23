from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from gestion.models import Cliente, Configuracion, Factura, Pago, Plan
from gestion.servicios import facturacion

HOY = date(2026, 3, 5)


class Base(TestCase):
    def setUp(self):
        reloj = patch("django.utils.timezone.localdate", return_value=HOY)
        self.reloj = reloj.start()
        self.addCleanup(reloj.stop)
        self.usuario = get_user_model().objects.create_user("dueno")
        self.client.force_login(self.usuario)
        self.plan = Plan.objects.create(nombre="Básico", valor=60000)

    def crear_cliente(self, nombre="Ana", instalado=date(2025, 1, 1), **datos):
        datos = {"plan": self.plan, "valor_mensual": 60000, **datos}
        return Cliente.objects.create(nombre=nombre, fecha_instalacion=instalado, **datos)

    def factura(self):
        return Factura.objects.con_saldo().get()


class GenerarTest(Base):
    def test_no_duplica(self):
        self.crear_cliente()
        self.assertEqual(facturacion.generar(date(2026, 3, 1)), 1)
        self.assertEqual(facturacion.generar(date(2026, 3, 1)), 0)
        self.assertEqual(facturacion.generar(date(2026, 4, 1)), 1)

    def test_a_quien_no_se_factura(self):
        self.crear_cliente("Retirado", estado="retirado")
        self.crear_cliente("Cortesía", valor_mensual=0)
        self.crear_cliente("Futuro", instalado=date(2026, 4, 2))
        self.assertEqual(facturacion.generar(date(2026, 3, 1)), 0)

    def test_mes_de_instalacion(self):
        cliente = self.crear_cliente(instalado=date(2026, 3, 17))  # 15 de 31 días
        casos = {"proporcional": 29000, "completo": 60000, "gratis": 0}
        for modo, valor in casos.items():
            with self.subTest(modo=modo):
                self.assertEqual(
                    facturacion.valor_del_mes(cliente, date(2026, 3, 1), modo), valor
                )
        self.assertEqual(
            facturacion.valor_del_mes(cliente, date(2026, 4, 1), "proporcional"), 60000
        )

    def test_vencimiento(self):
        Configuracion(dia_vencimiento=10).save()
        self.assertEqual(facturacion.vencimiento_sugerido(date(2026, 3, 1)), date(2026, 4, 10))
        self.assertEqual(facturacion.vencimiento_sugerido(date(2026, 12, 1)), date(2027, 1, 10))
        self.reloj.return_value = date(2026, 4, 20)
        self.assertEqual(facturacion.vencimiento_sugerido(date(2026, 3, 1)), date(2026, 4, 25))

    def test_propone_el_mes_anterior(self):
        self.reloj.return_value = date(2027, 1, 1)
        self.assertEqual(facturacion.mes_por_facturar(), date(2026, 12, 1))

    def test_desde_la_web(self):
        self.crear_cliente()
        self.assertContains(self.client.get("/facturas/generar/?mes=2026-03"), "1 factura por")
        self.assertEqual(Factura.objects.count(), 0)
        self.client.post("/facturas/generar/", {"mes": "2026-03", "vencimiento": "2026-03-12"})
        self.assertEqual(self.factura().vencimiento, date(2026, 3, 12))


class PagosTest(Base):
    def setUp(self):
        super().setUp()
        self.crear_cliente()
        facturacion.generar(date(2026, 3, 1))
        self.url = self.factura().get_absolute_url()

    def pagar(self, valor, fecha="2026-03-05"):
        return self.client.post(self.url, {"valor": valor, "fecha": fecha, "metodo": "nequi"})

    def test_estados(self):
        self.assertEqual(self.factura().estado, "pendiente")
        self.reloj.return_value = date(2026, 4, 10)
        self.assertEqual(self.factura().estado, "pendiente")
        self.reloj.return_value = date(2026, 4, 11)
        self.assertEqual(self.factura().estado, "vencida")
        self.pagar(20000)
        self.assertEqual((self.factura().estado, self.factura().saldo), ("vencida", 40000))
        self.pagar(40000)
        self.assertEqual(self.factura().estado, "pagada")

    def test_filtros_coinciden_con_estado(self):
        for hoy, estado in ((HOY, "pendiente"), (date(2026, 5, 1), "vencida")):
            self.reloj.return_value = hoy
            for opcion, _ in Factura.ESTADOS:
                with self.subTest(estado=estado, opcion=opcion):
                    hay = Factura.objects.con_saldo().por_estado(opcion).exists()
                    self.assertEqual(hay, opcion == estado)

    def test_rechaza_pagos_invalidos(self):
        for valor, fecha in ((60001, "2026-03-05"), (0, "2026-03-05"), (100, "2026-03-06")):
            with self.subTest(valor=valor, fecha=fecha):
                self.assertEqual(self.pagar(valor, fecha).status_code, 200)
        self.assertEqual(Pago.objects.count(), 0)

    def test_anular_pago_devuelve_saldo(self):
        self.pagar(60000)
        self.client.post(f"/pagos/{Pago.objects.get().pk}/anular/")
        self.assertEqual(self.factura().saldo, 60000)
        self.assertEqual(Pago.objects.count(), 1)

    def test_anular_factura(self):
        self.pagar(1000)
        self.client.post(self.url + "anular/")
        self.assertFalse(self.factura().anulada)
        self.client.post(f"/pagos/{Pago.objects.get().pk}/anular/")
        self.client.post(self.url + "anular/")
        self.assertEqual(self.factura().estado, "anulada")
        self.assertEqual(self.pagar(1000).status_code, 200)
        self.assertEqual(Pago.objects.filter(anulado=False).count(), 0)
        # No se vuelve a facturar un mes anulado a propósito.
        self.assertEqual(facturacion.generar(date(2026, 3, 1)), 0)

    def test_no_baja_de_lo_pagado(self):
        self.pagar(30000)
        datos = {"concepto": "x", "valor": 20000, "vencimiento": "2026-03-10"}
        self.assertEqual(self.client.post(self.url + "editar/", datos).status_code, 200)
        self.assertEqual(self.factura().valor, 60000)


class PaginasTest(Base):
    def test_todas_exigen_sesion_y_abren(self):
        cliente = self.crear_cliente()
        facturacion.generar(date(2026, 3, 1))
        factura = self.factura()
        rutas = [
            "/", "/ajustes/", "/clientes/", "/clientes/?q=ana&estado=activo", "/clientes/nuevo/",
            "/clientes/importar/", "/clientes/importar/plantilla/", f"/clientes/{cliente.pk}/",
            f"/clientes/{cliente.pk}/editar/", "/planes/", "/planes/nuevo/",
            f"/planes/{self.plan.pk}/", "/facturas/", "/facturas/?estado=vencida&mes=2026-03",
            "/facturas/generar/", "/facturas/generar/?mes=nada", f"/facturas/{factura.pk}/",
            f"/facturas/{factura.pk}/editar/", "/pagos/", "/cuenta/clave/",
        ]
        for ruta in rutas:
            with self.subTest(ruta=ruta):
                self.assertEqual(self.client.get(ruta).status_code, 200)
        self.client.logout()
        for ruta in rutas:
            with self.subTest(ruta=ruta, sesion=False):
                self.assertIn("/cuenta/entrar/", self.client.get(ruta).url)

    def test_cambiar_valor_del_plan(self):
        normal = self.crear_cliente()
        especial = self.crear_cliente("Eva", valor_mensual=45000)
        self.client.post(
            f"/planes/{self.plan.pk}/",
            {"nombre": "Básico", "valor": 65000, "actualizar_clientes": "on"},
        )
        normal.refresh_from_db()
        especial.refresh_from_db()
        self.assertEqual((normal.valor_mensual, especial.valor_mensual), (65000, 45000))

    def test_ip_repetida_en_formulario(self):
        self.crear_cliente(ip="10.0.0.1")
        datos = {"nombre": "Eva", "plan": self.plan.pk, "fecha_instalacion": "2026-01-01",
                 "ip": "10.0.0.1", "estado": "activo"}
        self.assertContains(self.client.post("/clientes/nuevo/", datos), "ya usa esta dirección IP")
        self.client.post("/clientes/nuevo/", {**datos, "ip": ""})
        self.assertEqual(Cliente.objects.get(nombre="Eva").valor_mensual, 60000)
