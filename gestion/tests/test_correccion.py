import uuid
from datetime import date

from gestion.models import Cliente, Factura, Pago
from gestion.servicios import correccion, facturacion

from .test_facturacion import Base


class CorreccionTest(Base):
    """Hoy es 5 de marzo de 2026. El dinero de meses atrasados quedó desde febrero en adelante."""

    def setUp(self):
        super().setUp()
        self.ana = self.crear_cliente("Ana", instalado=date(2025, 11, 1))
        self.url = "/pagos/corregir/"

    def adelantar(self, cliente, meses, valor=60000, **datos):
        """Como lo guardaba la versión 2: febrero y los meses siguientes."""
        grupo, periodo = uuid.uuid4(), date(2026, 2, 1)
        while Factura.objects.filter(cliente=cliente, periodo=periodo, pagos__anulado=False).exists():
            periodo = facturacion.mes_siguiente(periodo)
        for _ in range(meses):
            factura, _ = Factura.objects.get_or_create(
                cliente=cliente, periodo=periodo,
                defaults={"valor": 60000, "concepto": "x", "vencimiento": date(2026, 4, 10),
                          "emision": facturacion.mes_siguiente(periodo)},
            )
            datos = {"fecha": date(2026, 3, 5), "metodo": "nequi", "referencia": "M1", **datos}
            Pago.objects.create(factura=factura, valor=valor, grupo=grupo,
                                registrado_por=self.usuario, **datos)
            periodo = facturacion.mes_siguiente(periodo)

    def corregir(self, desde="2025-11", cliente=None, **datos):
        pk = (cliente or self.ana).pk
        return self.client.post(self.url, {"cliente": pk, f"desde_{pk}": desde, **datos}, follow=True)

    def cubre(self, cliente=None):
        facturas = Factura.objects.con_saldo().filter(cliente=cliente or self.ana)
        return {f"{f.periodo:%Y-%m}": f.pagado for f in facturas}

    def test_mueve_y_conserva_lo_digitado(self):
        self.adelantar(self.ana, 3)
        self.assertContains(self.client.get("/"), "corrígelos aquí")
        self.assertContains(self.client.get(self.url), "Ana")
        self.assertContains(self.corregir(), "Pagos corregidos de 1 cliente.")
        self.assertEqual(self.cubre(), {"2025-11": 60000, "2025-12": 60000, "2026-01": 60000, "2026-02": 0})
        self.assertEqual(
            set(Pago.objects.values_list("fecha", "metodo", "referencia", "anulado")),
            {(date(2026, 3, 5), "nequi", "M1", False)},
        )
        self.assertEqual(Pago.objects.values("grupo").distinct().count(), 1)
        self.assertEqual(correccion.pendientes(), [])

    def test_varios_pagos_separados(self):
        for _ in range(3):
            self.adelantar(self.ana, 1)
        self.corregir("2025-12")
        self.assertEqual(self.cubre(), {m: 60000 for m in ("2025-12", "2026-01", "2026-02")})
        self.assertEqual(Pago.objects.values("grupo").distinct().count(), 3)

    def test_reparte_si_los_valores_no_coinciden(self):
        self.adelantar(self.ana, 2, valor=45000)
        self.corregir()
        self.assertEqual(self.cubre(), {"2025-11": 60000, "2025-12": 30000, "2026-01": 0, "2026-02": 0})

    def test_fecha_limite(self):
        self.adelantar(self.ana, 2)
        self.corregir(fecha_limite="on")
        self.assertEqual(
            set(Pago.objects.values_list("fecha", flat=True)), {date(2025, 12, 10), date(2026, 1, 10)}
        )

    def test_no_pisa_otros_pagos_ni_borra_facturas_generadas(self):
        facturacion.generar(date(2026, 2, 1))
        self.adelantar(self.ana, 2)
        diciembre = Factura.objects.create(
            cliente=self.ana, periodo=date(2025, 12, 1), valor=60000, concepto="x",
            emision=date(2026, 1, 1), vencimiento=date(2026, 1, 10))
        Pago.objects.create(factura=diciembre, valor=60000, fecha=date(2026, 1, 5),
                            metodo="efectivo", registrado_por=self.usuario)
        self.corregir()
        self.assertEqual(
            self.cubre(), {"2025-11": 60000, "2025-12": 60000, "2026-01": 60000, "2026-02": 0})

    def test_adelanto_correcto_no_se_lista(self):
        Cliente.objects.update(pagos_revisados=date(2026, 3, 1))
        self.adelantar(self.ana, 3)
        self.assertEqual(correccion.pendientes(), [])
        self.assertContains(self.corregir(), "cambiaron mientras revisabas")
        self.assertEqual(len(self.cubre()), 3)

    def test_mes_sugerido(self):
        self.adelantar(self.ana, 2)
        sugerido = lambda: correccion.pendientes()[0].desde
        self.assertEqual(sugerido(), date(2026, 1, 1))
        Cliente.objects.update(ultimo_pago_anotado=date(2026, 1, 1))
        self.assertEqual(sugerido(), date(2026, 1, 1))  # desde febrero no cabría sin adelantar
        Pago.objects.first().delete()
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_todo_o_nada(self):
        eva = self.crear_cliente("Eva", instalado=date(2025, 11, 1))
        self.adelantar(self.ana, 2)
        self.adelantar(eva, 2)
        antes = self.cubre()
        r = self.client.post(self.url, {
            "cliente": [self.ana.pk, eva.pk], f"desde_{self.ana.pk}": "2025-11",
            f"desde_{eva.pk}": "2027-01"}, follow=True)
        self.assertContains(r, "cambiaron mientras revisabas")
        self.assertEqual(self.cubre(), antes)
        self.assertContains(self.client.post(self.url, {}, follow=True), "Marca al menos un cliente")
