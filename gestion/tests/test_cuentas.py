from datetime import date

from gestion.models import Cliente, Factura, Pago
from gestion.servicios import cuentas, facturacion
from gestion.servicios import importacion as imp

from .test_facturacion import Base


class PonerAlDiaTest(Base):
    """Hoy es 5 de marzo de 2026: el último mes completo es febrero."""

    def setUp(self):
        super().setUp()
        self.ana = self.crear_cliente("Ana", instalado=date(2025, 11, 1))
        self.url = f"/cuentas/{self.ana.pk}/"

    def guardar(self, **estados):
        datos = {}
        for clave, dato in estados.items():
            estado, valor = dato if isinstance(dato, tuple) else (dato, 60000)
            mes = clave[1:].replace("_", "-")
            datos |= {f"estado_{mes}": estado, f"valor_{mes}": valor}
        return self.client.post(self.url, datos, follow=True)

    def facturas(self):
        return {f"{f.periodo:%Y-%m}": f for f in Factura.objects.con_saldo()}

    def test_sin_revisar_no_es_deuda(self):
        self.assertEqual([m.clave for m in cuentas.meses(self.ana, 12)],
                         ["2026-02", "2026-01", "2025-12", "2025-11"])
        self.guardar(m2026_02="", m2026_01="")
        self.assertEqual(Factura.objects.count(), 0)
        self.assertIn(self.ana, Cliente.objects.por_revisar())

    def test_marcar_cada_estado(self):
        self.guardar(m2025_11="pagado", m2025_12="no", m2026_01=("debe", "20.000"), m2026_02="debe")
        f = self.facturas()
        self.assertEqual(
            {mes: (x.estado, x.saldo) for mes, x in f.items() if not x.anulada},
            {"2025-11": ("pagada", 0), "2026-01": ("vencida", 20000), "2026-02": ("pendiente", 60000)},
        )
        self.assertTrue(f["2025-12"].anulada)
        self.assertEqual(f["2026-01"].vencimiento, date(2026, 2, 10))
        # El pago viejo no aparece como recibido este mes.
        self.assertEqual(Pago.objects.get().fecha, date(2025, 12, 10))
        self.assertNotIn(self.ana, Cliente.objects.por_revisar())
        self.assertEqual(cuentas.deudas([self.ana.pk]), {self.ana.pk: (1, 80000)})
        # Ningún mes revisado se vuelve a facturar.
        self.assertEqual(facturacion.generar(date(2025, 12, 1)), 0)

    def test_corregir_una_factura_con_abono(self):
        facturacion.generar(date(2026, 2, 1))
        factura = Factura.objects.get()
        facturacion.guardar_pago(
            Pago(valor=10000, fecha=date(2026, 3, 1), metodo="efectivo",
                 registrado_por=self.usuario), factura.pk)
        self.guardar(m2026_02="no")
        self.assertFalse(self.facturas()["2026-02"].anulada)
        self.guardar(m2026_02=("debe", 30000))
        self.assertEqual((self.facturas()["2026-02"].valor, self.facturas()["2026-02"].saldo),
                         (40000, 30000))
        self.guardar(m2026_02=("pagado", 30000))
        self.assertEqual(self.facturas()["2026-02"].estado, "pagada")
        # Ya pagado no se cambia desde aquí.
        self.guardar(m2026_02="debe")
        self.assertEqual(self.facturas()["2026-02"].estado, "pagada")

    def test_reactivar_y_no_repetir(self):
        self.guardar(m2026_02="no")
        self.guardar(m2026_02="debe")
        self.guardar(m2026_02="debe")
        self.assertEqual(self.facturas()["2026-02"].saldo, 60000)

    def test_error_no_guarda_nada(self):
        respuesta = self.guardar(m2026_02="debe", m2026_01=("debe", "abc"))
        self.assertContains(respuesta, "Escribe el valor de enero de 2026")
        self.assertEqual(Factura.objects.count(), 0)

    def test_quien_falta_por_revisar(self):
        self.crear_cliente("Nuevo", instalado=date(2026, 3, 2))
        reciente = self.crear_cliente("Reciente", instalado=date(2026, 2, 10))
        self.crear_cliente("Retirado", estado="retirado")
        facturacion.generar(date(2026, 2, 1))
        # A Reciente se le ha facturado desde que llegó; a Ana le faltan meses.
        self.assertEqual(list(Cliente.objects.por_revisar()), [self.ana])
        self.assertContains(self.client.get("/cuentas/"), "Por revisar (1)")
        self.assertContains(self.client.get("/"), "poner al día los pagos anteriores")
        respuesta = self.guardar(m2025_11="pagado", m2025_12="pagado", m2026_01="pagado")
        self.assertContains(respuesta, "No hay clientes por revisar")
        self.assertContains(self.client.get("/cuentas/?ver=revisados"), "Ana")
        self.assertEqual(self.client.get(f"/cuentas/{reciente.pk}/?meses=24").status_code, 200)

    def test_importar_ultimo_pago(self):
        hoja = "Nombre;Plan;Valor;Fecha instalación;Último pago anotado\n"
        filas = imp.leer_archivo("c.csv", (hoja + (
            "Eva;Básico;60000;01/01/2024;08/2025\nLeo;Básico;60000;01/01/2024;Ninguno\n"
            "Sol;Básico;60000;01/01/2024;ayer\n")).encode())
        self.assertEqual(imp.importar(filas)["crear"], 3)
        self.assertEqual(
            list(Cliente.objects.filter(nombre__in=["Eva", "Leo", "Sol"])
                 .values_list("ultimo_pago_anotado", flat=True)),
            [date(2025, 8, 1), None, None],
        )
        self.assertEqual(Factura.objects.count(), 0)
        self.assertEqual(imp.importar(filas)["igual"], 3)
