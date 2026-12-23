from datetime import date

from gestion.models import Cliente, Factura, Pago
from gestion.servicios import facturacion, panel

from .test_facturacion import Base


class EstadoTest(Base):
    """Hoy es 5 de marzo de 2026: febrero se puede pagar hasta el 10 de marzo."""

    def con_facturas(self, nombre, *meses, **datos):
        cliente = self.crear_cliente(nombre, pagos_revisados=date(2026, 3, 1), **datos)
        for mes in meses:
            periodo = date(2026, mes, 1) if mes < 3 else date(2025, mes, 1)
            Factura.objects.create(
                cliente=cliente, periodo=periodo, concepto="Internet", valor=60000,
                emision=periodo, vencimiento=facturacion.vencimiento_normal(periodo),
            )
        return cliente

    def grupos(self):
        return {c.cliente.nombre: (c.grupo, c.texto, c.total) for c in panel.cuentas()}

    def test_cada_estado(self):
        self.con_facturas("Al día")
        self.con_facturas("A tiempo", 2)
        self.con_facturas("Uno", 1, 2)
        self.con_facturas("Cuatro", 10, 11, 12, 1)
        self.crear_cliente("Sin revisar")
        self.crear_cliente("Cortesía", valor_mensual=0)
        self.con_facturas("Retirado", 1, estado="retirado")
        self.assertEqual(self.grupos(), {
            "Al día": ("al-dia", "Al día", 0),
            "A tiempo": ("a-tiempo", "Pendiente, a tiempo", 60000),
            "Uno": ("debe-1", "Debe 1 mes", 120000),
            "Cuatro": ("debe-3", "Debe 4 meses", 240000),
            "Sin revisar": ("por-revisar", "Por revisar", 0),
            "Cortesía": ("sin-valor", "Sin valor", 0),
        })
        self.assertEqual(panel.cuentas()[0].cliente.nombre, "Cuatro")

    def test_deuda_conocida_de_quien_falta_por_revisar(self):
        cliente = self.con_facturas("Ana", 1)
        Cliente.objects.filter(pk=cliente.pk).update(pagos_revisados=None)
        self.assertEqual(self.grupos()["Ana"], ("por-revisar", "Por revisar", 60000))

    def test_pagar_deja_al_dia(self):
        self.con_facturas("Ana", 1)
        facturacion.guardar_pago(
            Pago(valor=60000, fecha=date(2026, 3, 1), metodo="efectivo",
                 registrado_por=self.usuario), Factura.objects.get().pk)
        self.assertEqual(self.grupos()["Ana"][0], "al-dia")

    def test_pagina(self):
        self.assertContains(self.client.get("/estado/"), "Aún no hay clientes activos")
        self.con_facturas("Ana", 12, 1)
        self.con_facturas("Beto", 2)
        r = self.client.get("/estado/?ver=debe")
        self.assertContains(r, "<strong>1 cliente</strong> con meses atrasados")
        self.assertContains(r, 'data-grupo="debe-2">')
        self.assertContains(r, 'data-grupo="a-tiempo" hidden>')
        self.assertContains(r, "generar 1 factura de febrero")  # la de Ana
        self.assertNotContains(self.client.get("/estado/?ver=otro"), "hidden>")
        self.assertContains(self.client.get("/"), "/estado/?ver=debe-2")


class IngresosTest(Base):
    def pagar(self, fecha, valor, **datos):
        cliente = self.crear_cliente(f"C{Cliente.objects.count()}")
        factura = Factura.objects.create(
            cliente=cliente, periodo=date(2025, 1, 1), concepto="Internet", valor=valor,
            emision=fecha, vencimiento=fecha)
        return Pago.objects.create(factura=factura, valor=valor, fecha=fecha, metodo="efectivo",
                                   registrado_por=self.usuario, **datos)

    def test_suma_por_mes(self):
        self.pagar(date(2026, 1, 1), 60000)
        self.pagar(date(2026, 1, 31), 40000, referencia="Puesta al día")
        self.pagar(date(2026, 3, 2), 50000)
        self.pagar(date(2026, 1, 5), 90000, anulado=True)
        self.pagar(date(2025, 12, 31), 70000)
        resultado = panel.ingresos(date(2026, 1, 1), date(2026, 3, 1))
        self.assertEqual([(m.total, m.cantidad, m.puesto_al_dia) for m in resultado.meses],
                         [(100000, 2, 40000), (0, 0, 0), (50000, 1, 0)])
        self.assertEqual(resultado.marcas, [100000, 50000, 0])
        self.assertEqual([m.alto for m in resultado.meses], [100, 0, 50])
        self.assertEqual(resultado.mejor.periodo, date(2026, 1, 1))
        self.assertEqual(panel.anios_con_pagos(), [2026, 2025])
        self.assertEqual([m.periodo for m in panel.ultimos_meses(3).meses],
                         [date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)])

    def test_pagina(self):
        self.assertContains(self.client.get("/ingresos/"), "Todavía no hay pagos")
        self.pagar(date(2025, 12, 31), 1500000)
        self.assertContains(self.client.get("/ingresos/?anio=2025"), "$ 1,5 M")
        self.assertContains(self.client.get("/ingresos/?anio=abc"), "Ingresos de 2026")
