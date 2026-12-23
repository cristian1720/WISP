from datetime import date

from gestion.models import Cliente, Configuracion, Factura, Pago
from gestion.servicios import cuentas, facturacion, panel, recordatorios

from .test_facturacion import Base


class DeudaDespuesDelUltimoPagoTest(Base):
    """Un 22 de diciembre de 2026, con pagos registrados hasta septiembre."""

    def setUp(self):
        super().setUp()
        self.reloj.return_value = date(2026, 12, 22)
        self.ana = self.crear_cliente(
            "Ana", instalado=date(2020, 12, 5), valor_mensual=50000, telefono="3000000001")
        self.url = f"/clientes/{self.ana.pk}/"

    def pagar(self, desde, hasta):
        """Como quedaban en la versión 4: solo las facturas pagadas."""
        for mes in range(desde, hasta + 1):
            periodo = date(2026, mes, 1)
            factura = Factura.objects.create(
                cliente=self.ana, periodo=periodo, valor=50000, concepto="x",
                emision=facturacion.mes_siguiente(periodo),
                vencimiento=facturacion.vencimiento_normal(periodo))
            Pago.objects.create(factura=factura, valor=50000, fecha=date(2026, 12, 22),
                                metodo="efectivo", registrado_por=self.usuario)

    def cuenta(self):
        return next(c for c in panel.cuentas() if c.cliente == self.ana)

    def deudas(self):
        return [f"{p:%Y-%m}" for p in Factura.objects.con_saldo().filter(saldo__gt=0)
                .order_by("periodo").values_list("periodo", flat=True)]

    def test_debe_los_meses_terminados(self):
        self.pagar(1, 9)
        self.assertContains(self.client.get(self.url), "<strong>$ 100.000</strong>", html=True)
        self.assertEqual(self.deudas(), ["2026-10", "2026-11"])  # diciembre no ha terminado
        self.assertEqual((self.cuenta().grupo, self.cuenta().total), ("debe-2", 100000))
        self.assertEqual([a.total for a in recordatorios.atrasados()], [100000])
        self.assertContains(
            self.client.get(f"/recordatorios/suspension/{self.ana.pk}/"),
            "octubre y noviembre de 2026")
        self.assertEqual(cuentas.deudas([self.ana.pk]), {self.ana.pk: (2, 100000)})
        self.assertNotIn(self.ana, Cliente.objects.por_revisar())
        self.client.get("/")
        self.assertEqual(Factura.objects.count(), 11)

    def test_al_terminar_el_mes_se_suma(self):
        self.pagar(1, 11)
        self.client.get("/")
        self.assertEqual((self.deudas(), self.cuenta().grupo), ([], "al-dia"))
        self.reloj.return_value = date(2027, 1, 1)
        self.client.get("/")
        self.assertEqual((self.deudas(), self.cuenta().grupo), (["2026-12"], "a-tiempo"))

    def test_sin_pagos_no_es_deuda(self):
        self.assertContains(self.client.get(self.url), "no se sabe qué meses debe")
        self.assertEqual(Factura.objects.count(), 0)
        self.assertEqual(self.cuenta().grupo, "por-revisar")

    def test_meses_anteriores_sin_revisar(self):
        self.pagar(9, 9)
        self.assertContains(self.client.get(self.url), "meses de este año sin revisar")
        self.assertEqual((self.cuenta().grupo, self.cuenta().total), ("debe-2", 100000))
        self.assertEqual(len(recordatorios.atrasados()), 1)
        self.assertIn(self.ana, Cliente.objects.por_revisar())

    def test_no_afirma_que_esta_al_dia_si_hay_huecos(self):
        self.pagar(11, 11)
        self.client.get("/")
        self.assertEqual(self.cuenta().grupo, "por-revisar")

    def test_respeta_no_se_cobro_retirados_y_sin_valor(self):
        self.pagar(1, 9)
        Factura.objects.create(
            cliente=self.ana, periodo=date(2026, 10, 1), valor=50000, concepto="x", anulada=True,
            emision=date(2026, 11, 1), vencimiento=date(2026, 11, 10))
        Cliente.objects.update(estado="retirado")
        self.client.get("/")
        Cliente.objects.update(estado="activo", valor_mensual=0)
        self.client.get("/")
        self.assertEqual(Factura.objects.count(), 10)
        Cliente.objects.update(valor_mensual=50000)
        self.client.get(self.url)
        self.assertEqual(Factura.objects.vigentes().count(), 10)
        self.assertEqual(self.cuenta().total, 50000)

    def test_primer_mes_gratis_no_queda_como_hueco(self):
        Configuracion(primer_mes="gratis").save()
        Cliente.objects.update(fecha_instalacion=date(2026, 8, 15))
        self.pagar(9, 11)
        self.assertEqual(list(Cliente.objects.por_revisar()), [])

    def test_sin_sesion_no_toca_los_datos(self):
        self.pagar(1, 9)
        self.client.logout()
        self.client.get("/")
        self.assertEqual(Factura.objects.count(), 9)
