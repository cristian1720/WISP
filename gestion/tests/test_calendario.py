from datetime import date

from gestion.models import Cliente, Factura, Pago
from gestion.servicios import facturacion, pagos

from .test_facturacion import Base


class CalendarioTest(Base):
    """Hoy es 5 de marzo de 2026 y el cliente se instaló en noviembre de 2025."""

    def setUp(self):
        super().setUp()
        self.ana = self.crear_cliente("Ana", instalado=date(2025, 11, 1))
        self.url = f"/clientes/{self.ana.pk}/pago/"

    def pagar(self, meses, valor, **datos):
        datos = {"mes": meses, "valor": valor, "fecha": "2026-03-05", "metodo": "nequi", **datos}
        return self.client.post(self.url, datos, follow=True)

    def saldos(self):
        return {f"{f.periodo:%Y-%m}": f.saldo for f in Factura.objects.con_saldo()}

    def tipos(self):
        return {c.clave: c.tipo for casillas in pagos.calendario(self.ana).values() for c in casillas}

    def revisar(self):
        Cliente.objects.update(pagos_revisados=date(2026, 3, 1))

    def test_estado_de_cada_mes(self):
        facturacion.generar(date(2026, 1, 1))
        self.pagar(["2026-01"], 60000)
        facturacion.generar(date(2025, 12, 1))
        Factura.objects.filter(periodo=date(2025, 12, 1)).update(anulada=True)
        tipos = self.tipos()
        self.assertEqual(
            [tipos[m] for m in ("2025-10", "2025-11", "2025-12", "2026-01", "2026-02", "2026-03")],
            ["fuera", "revisar", "no", "pagado", "debe", "adelanto"],
        )
        self.assertEqual(len(tipos) % 12, 0)
        self.revisar()
        r = self.client.get(self.url)
        self.assertContains(r, "2026 (debe 1)")
        self.assertContains(r, 'value="2026-02" checked')

    def test_paga_solo_los_meses_marcados(self):
        facturacion.generar(date(2026, 1, 1))
        facturacion.generar(date(2026, 2, 1))
        self.pagar(["2026-04", "2026-02"], 120000)
        self.assertEqual(self.saldos(), {"2026-01": 60000, "2026-02": 0, "2026-04": 0})

    def test_si_sobra_cubre_la_deuda_y_luego_adelanta(self):
        self.revisar()
        facturacion.generar(date(2026, 1, 1))
        self.pagar(["2026-03"], 200000)
        self.assertEqual(self.saldos(), {"2026-01": 0, "2026-02": 0, "2026-03": 0, "2026-04": 40000})

    def test_si_no_alcanza_abona_al_ultimo(self):
        self.pagar(["2026-02", "2026-03"], 80000)
        self.assertEqual(self.saldos(), {"2026-02": 0, "2026-03": 40000})

    def test_sin_revisar_el_dinero_solo_va_a_los_meses_marcados(self):
        facturacion.generar(date(2026, 2, 1))
        r = self.client.get(self.url)
        self.assertNotContains(r, " checked>")
        self.assertContains(self.pagar([], 180000), "Marca en el calendario los meses")
        self.assertContains(self.pagar(["2026-01"], 180000), "Sobran $ 120.000")
        self.assertEqual(Pago.objects.count(), 0)
        self.pagar(["2025-12", "2026-01"], 120000)
        self.assertEqual(self.saldos(), {"2025-12": 0, "2026-01": 0, "2026-02": 60000})

    def test_una_referencia_para_varios_meses_vencidos(self):
        meses = ["2025-11", "2025-12", "2026-01", "2026-02"]
        self.pagar(meses, 240000, referencia="M77")
        self.assertEqual(self.saldos(), dict.fromkeys(meses, 0))
        self.assertEqual(set(Pago.objects.values_list("referencia", flat=True)), {"M77"})
        self.assertContains(self.pagar(["2026-03"], 60000, referencia="M77"), "ya se usó")

    def test_mes_sin_revisar(self):
        self.pagar(["2025-11"], 60000)
        factura = Factura.objects.get(periodo=date(2025, 11, 1))
        self.assertEqual(factura.vencimiento, date(2025, 12, 10))
        self.assertEqual(Pago.objects.get().fecha, date(2026, 3, 5))
        # Los meses que siguen al pagado ya son deuda, hasta el último completo.
        tipos = self.tipos()
        self.assertEqual([tipos[m] for m in ("2025-12", "2026-01", "2026-02", "2026-03")],
                         ["debe", "debe", "debe", "adelanto"])
        self.assertNotIn(self.ana, Cliente.objects.por_revisar())

    def test_rechaza_meses_que_no_se_pueden_pagar(self):
        self.pagar(["2026-02"], 60000)
        self.assertContains(self.pagar(["2026-02"], 60000), "Febrero de 2026 ya no está por pagar")
        self.assertContains(self.pagar(["2025-10"], 60000), "ya no está por pagar")
        self.assertContains(self.pagar(["x"], 60000), "no es válido")
        self.assertEqual(Pago.objects.count(), 1)

    def test_error_conserva_lo_marcado(self):
        r = self.pagar(["2026-05"], 60000, fecha="2027-01-01")
        self.assertContains(r, 'value="2026-05" checked')
        self.assertNotContains(r, 'value="2026-02" checked')

    def test_sin_valor_o_retirado(self):
        Cliente.objects.update(valor_mensual=0)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        Cliente.objects.update(valor_mensual=60000)
        facturacion.generar(date(2026, 2, 1))
        Cliente.objects.update(estado="retirado")
        self.assertContains(self.client.get(self.url), 'value="2026-02" checked')
