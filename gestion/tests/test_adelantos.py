from datetime import date

from django.core.exceptions import ValidationError

from gestion.models import Cliente, Factura, Pago, Soporte
from gestion.servicios import cuentas, facturacion, pagos, panel, recordatorios, soportes

from .test_facturacion import Base


class AdelantosTest(Base):
    """Hoy es 5 de marzo de 2026: toca facturar febrero, y marzo es el mes en curso."""

    def setUp(self):
        super().setUp()
        self.ana = self.crear_cliente("Ana", pagos_revisados=date(2026, 3, 1), telefono="3000000001")

    def pagar(self, valor, **datos):
        datos = {"valor": valor, "fecha": "2026-03-05", "metodo": "nequi", **datos}
        return self.client.post(f"/clientes/{self.ana.pk}/pago/", datos, follow=True)

    def facturas(self):
        return {f"{f.periodo:%Y-%m}": (f.estado, f.saldo) for f in Factura.objects.con_saldo()}

    def cuenta(self):
        return next(c for c in panel.cuentas() if c.cliente == self.ana)

    def test_paga_la_deuda_y_adelanta(self):
        facturacion.generar(date(2026, 2, 1))
        r = self.pagar(180000)
        self.assertContains(r, "febrero de 2026, marzo de 2026, abril de 2026")
        self.assertContains(r, "Pagado hasta")
        self.assertEqual(self.facturas(), {m: ("pagada", 0) for m in ("2026-02", "2026-03", "2026-04")})
        self.assertEqual((self.cuenta().grupo, self.cuenta().pagado_hasta), ("al-dia", date(2026, 4, 1)))
        self.assertContains(self.client.get("/estado/"), "pagado hasta abril 2026")

    def test_ingresos_en_el_mes_en_que_entro(self):
        self.pagar(240000)
        meses = panel.ingresos(date(2026, 1, 1), date(2026, 6, 1)).meses
        self.assertEqual([m.total for m in meses], [0, 0, 240000, 0, 0, 0])
        self.assertContains(self.client.get("/pagos/?mes=2026-03"), "$ 240.000")

    def test_no_se_vuelve_a_facturar(self):
        self.pagar(120000)  # febrero y marzo
        self.reloj.return_value = date(2026, 4, 1)
        self.assertEqual(facturacion.generar(date(2026, 3, 1)), 0)
        self.assertEqual(facturacion.generar(date(2026, 4, 1)), 1)

    def test_adelanto_a_medias_no_se_cobra_antes(self):
        self.pagar(80000)  # febrero y 20.000 de marzo
        self.assertEqual(self.facturas()["2026-03"], ("programada", 40000))
        self.assertEqual(self.cuenta().grupo, "al-dia")
        self.assertEqual(cuentas.deudas([self.ana.pk]), {})
        self.assertEqual(recordatorios.por_enviar(), [])
        self.assertContains(self.client.get("/facturas/?estado=programada"), "Programada")
        self.reloj.return_value = date(2026, 4, 1)
        self.assertEqual(self.facturas()["2026-03"], ("pendiente", 40000))
        self.assertEqual((self.cuenta().grupo, self.cuenta().total), ("a-tiempo", 40000))
        self.assertEqual(len(recordatorios.por_enviar()), 1)
        # El siguiente pago completa ese mes antes de adelantar otro.
        self.pagar(100000, fecha="2026-04-01")
        self.assertEqual(self.facturas()["2026-03"][0], "pagada")
        self.assertEqual(self.facturas()["2026-04"][0], "pagada")

    def test_anular_deshace_el_pago_completo(self):
        self.pagar(180000)
        r = self.client.post(f"/pagos/{Pago.objects.first().pk}/anular/", follow=True)
        self.assertContains(r, "en las 3 facturas")
        self.assertEqual(Pago.objects.filter(anulado=False).count(), 0)
        self.assertIsNone(self.cuenta().pagado_hasta)
        self.assertEqual(self.cuenta().total, 60000)  # solo febrero, que ya se cobra
        self.pagar(180000)
        self.assertEqual(Factura.objects.count(), 3)

    def test_un_adelanto_no_saca_de_por_revisar(self):
        Cliente.objects.update(pagos_revisados=None)
        self.assertContains(self.client.get(f"/clientes/{self.ana.pk}/pago/"), "sin revisar")
        self.assertContains(self.pagar(120000), "Marca en el calendario")
        self.pagar(120000, mes=["2026-02", "2026-03"])
        self.assertIn(self.ana, Cliente.objects.por_revisar())
        self.assertEqual(self.cuenta().grupo, "por-revisar")

    def test_limites(self):
        self.assertContains(self.pagar(60000 * 25), "más de 24 meses")
        Cliente.objects.update(estado="retirado")
        self.assertContains(self.pagar(60000), "no se pueden adelantar")
        Cliente.objects.update(estado="activo", valor_mensual=0)
        self.assertContains(self.pagar(60000), "no se pueden adelantar")
        self.assertEqual((Factura.objects.count(), Pago.objects.count()), (0, 0))

    def test_referencia_repetida(self):
        self.pagar(120000, referencia="M123")
        self.assertContains(self.pagar(60000, referencia="m123"), "ya se usó")

    def test_cliente_nuevo_paga_el_mes_en_que_llega(self):
        eva = self.crear_cliente("Eva", instalado=date(2026, 3, 17))
        pagos.registrar(eva, 89000, date(2026, 3, 5), "efectivo", "", self.usuario)
        self.assertEqual(self.facturas(), {"2026-03": ("pagada", 0), "2026-04": ("pagada", 0)})

    def test_soporte_solo_adelanta_los_meses_marcados(self):
        soporte = Soporte.objects.create(foto="x.png", huella="x", subido_por=self.usuario)
        facturacion.generar(date(2026, 2, 1))
        datos = (soporte.pk, self.ana, 120000, date(2026, 3, 5), "nequi", "M1", self.usuario)
        with self.assertRaisesMessage(ValidationError, "Sobran $ 60.000"):
            soportes.confirmar(*datos, [date(2026, 2, 1)])
        self.assertEqual(Pago.objects.count(), 0)
        soportes.confirmar(*datos, [date(2026, 2, 1), date(2026, 3, 1)])
        self.assertEqual(self.facturas()["2026-03"], ("pagada", 0))
        self.assertEqual(soporte.estado, "confirmado")
