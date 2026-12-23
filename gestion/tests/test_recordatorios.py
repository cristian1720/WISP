from datetime import date
from urllib.parse import parse_qs, urlsplit

from gestion.models import Configuracion, Factura, Pago, Recordatorio
from gestion.servicios import facturacion
from gestion.servicios import recordatorios as rec

from .test_facturacion import Base


class RecordatoriosTest(Base):
    def setUp(self):
        super().setUp()
        self.ana = self.crear_cliente("ANA RUIZ", telefono="300 000 0001")
        facturacion.generar(date(2026, 2, 1), date(2026, 3, 10))
        self.url = f"/recordatorios/factura/{self.factura().pk}/"

    def tipos(self):
        return [aviso.tipo for aviso in rec.por_enviar()]

    def test_cada_aviso_a_su_tiempo(self):
        self.assertEqual(self.tipos(), ["disponible"])
        self.client.post(self.url)
        self.assertEqual(self.tipos(), [])
        self.reloj.return_value = date(2026, 3, 7)
        self.assertEqual(self.tipos(), ["recordatorio"])
        self.client.post(self.url)
        self.assertEqual(self.tipos(), [])

    def test_no_se_avisa_lo_vencido_pagado_o_anulado(self):
        factura = self.factura()
        self.reloj.return_value = date(2026, 3, 11)
        self.assertEqual(self.tipos(), [])
        self.reloj.return_value = date(2026, 3, 10)
        self.assertEqual(self.tipos(), ["recordatorio"])
        Factura.objects.update(anulada=True)
        self.assertEqual(self.tipos(), [])
        Factura.objects.update(anulada=False)
        Pago.objects.create(
            factura=factura, fecha=date(2026, 3, 5), valor=60000, metodo="nequi",
            registrado_por=self.usuario,
        )
        self.assertEqual(self.tipos(), [])
        self.assertRedirects(self.client.post(self.url), "/recordatorios/")
        self.assertFalse(Recordatorio.objects.exists())

    def test_abre_whatsapp_con_el_mensaje(self):
        Configuracion(nombre_empresa="Red & Más", medios_pago="Nequi 300 000 0000").save()
        Pago.objects.create(
            factura=self.factura(), fecha=date(2026, 3, 5), valor=20000, metodo="efectivo",
            registrado_por=self.usuario,
        )
        destino = urlsplit(self.client.post(self.url).url)
        self.assertEqual((destino.netloc, destino.path), ("wa.me", "/573000000001"))
        texto = parse_qs(destino.query)["text"][0]
        for parte in (
            "Hola, Ana Ruiz.", "febrero de 2026", "$ 40.000", "10 de marzo",
            "Nequi 300 000 0000", "Red & Más",
        ):
            self.assertIn(parte, texto)
        self.assertEqual(Recordatorio.objects.get().texto, texto)

    def test_sin_medios_de_pago_se_quita_la_linea(self):
        texto = rec.por_enviar()[0].texto
        self.assertNotIn("Medios de pago", texto)
        self.assertNotIn("{", texto)

    def test_repetir_no_duplica_y_se_puede_deshacer(self):
        self.client.post(self.url)
        self.client.post(self.url)
        enviado = Recordatorio.objects.get()
        self.assertContains(self.client.get("/recordatorios/?ver=enviados"), "ANA RUIZ")
        self.client.post(f"/recordatorios/{enviado.pk}/deshacer/")
        self.assertEqual(self.tipos(), ["disponible"])

    def test_sin_numero_valido(self):
        self.ana.telefono = "6011234"
        self.ana.save()
        self.assertContains(self.client.get("/recordatorios/"), "Corregir número")
        self.assertRedirects(self.client.post(self.url), "/recordatorios/")
        self.assertFalse(Recordatorio.objects.exists())

    def test_numeros(self):
        casos = {
            "300 000-0001": "573000000001", "+57 300 000 0001": "573000000001",
            "573000000001": "573000000001", "+1 202 555 0100": "12025550100",
            "6011234567": "", "": "",
        }
        for telefono, numero in casos.items():
            with self.subTest(telefono=telefono):
                self.assertEqual(rec.numero_whatsapp(telefono), numero)

    def test_textos(self):
        datos = {
            "medios_pago": "Nequi", "dias_recordatorio": 5, "meses_suspension": 2,
            "plazo_suspension": 3, "texto_suspension": "Debe {meses}",
            "texto_disponible": "Hola {nombre}", "texto_recordatorio": "Vence el {fecha}",
        }
        self.assertContains(
            self.client.post("/recordatorios/textos/", datos, follow=True), "Hola Ana Ruiz"
        )
        for malo in ("Hola {nonbre}", "Hola {nombre", "Hola {}"):
            with self.subTest(malo=malo):
                respuesta = self.client.post(
                    "/recordatorios/textos/", {**datos, "texto_disponible": malo}
                )
                self.assertIn("texto_disponible", respuesta.context["form"].errors)
        self.assertEqual(Configuracion.actual().texto_disponible, "Hola {nombre}")


class SuspensionTest(Base):
    def setUp(self):
        super().setUp()  # hoy es 5 de marzo de 2026
        self.ana = self.crear_cliente(
            "ANA RUIZ", telefono="3000000001", pagos_revisados=date(2026, 3, 1)
        )
        for mes, vence in ((date(2025, 11, 1), date(2025, 12, 10)),
                           (date(2025, 12, 1), date(2026, 1, 10))):
            facturacion.generar(mes, vence)
        self.url = f"/recordatorios/suspension/{self.ana.pk}/"

    def pagar(self, periodo, valor=60000):
        Pago.objects.create(
            factura=Factura.objects.get(periodo=periodo), fecha=date(2026, 3, 5), valor=valor,
            metodo="efectivo", registrado_por=self.usuario,
        )

    def test_desde_cuantos_meses(self):
        self.assertEqual([a.total for a in rec.atrasados()], [120000])
        Configuracion(meses_suspension=3).save()
        self.assertEqual(rec.atrasados(), [])
        facturacion.generar(date(2026, 2, 1), date(2026, 3, 10))  # aún no vence
        self.assertEqual(rec.atrasados(), [])

    def test_pagos_y_retirados_salen_de_la_lista(self):
        self.pagar(date(2025, 11, 1), 20000)
        self.assertEqual(rec.atrasados()[0].total, 100000)
        self.pagar(date(2025, 11, 1), 40000)
        self.assertEqual(rec.atrasados(), [])
        self.pagar(date(2025, 12, 1))  # solo queda enero vencido
        self.assertRedirects(self.client.post(self.url), "/recordatorios/suspension/")
        self.assertFalse(Recordatorio.objects.exists())

    def test_retirado(self):
        self.ana.estado = "retirado"
        self.ana.save()
        self.assertEqual(rec.atrasados(), [])

    def test_sin_revisar_no_se_avisa(self):
        self.ana.pagos_revisados = None
        self.ana.save()
        self.assertEqual(rec.atrasados(), [])
        self.assertContains(self.client.get("/recordatorios/suspension/"), "de 1 cliente.")
        self.assertRedirects(self.client.post(self.url), "/recordatorios/suspension/")
        self.assertFalse(Recordatorio.objects.exists())

    def test_revisar_y_enviar(self):
        self.assertContains(self.client.get(self.url), "$ 120.000")
        self.assertFalse(Recordatorio.objects.exists())
        destino = urlsplit(self.client.post(self.url).url)
        self.assertEqual((destino.netloc, destino.path), ("wa.me", "/573000000001"))
        texto = parse_qs(destino.query)["text"][0]
        for parte in ("noviembre y diciembre de 2025", "$ 120.000", "hasta el 8 de marzo"):
            self.assertIn(parte, texto)
        self.assertTrue(rec.atrasados()[0].avisado)
        # Con otro mes vencido vuelve a tocar aviso.
        facturacion.generar(date(2026, 1, 1), date(2026, 2, 10))
        self.assertIsNone(rec.atrasados()[0].avisado)

    def test_sin_numero_valido(self):
        self.ana.telefono = ""
        self.ana.save()
        self.assertContains(self.client.get(self.url), "Corregir número")
        self.assertRedirects(self.client.post(self.url), self.url)
        self.assertFalse(Recordatorio.objects.exists())

    def test_nombrar_meses(self):
        meses = [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1)]
        self.assertEqual(
            rec.nombrar_meses(meses), "noviembre, diciembre de 2025 y enero de 2026"
        )
        self.assertEqual(rec.nombrar_meses(meses[:1]), "noviembre de 2025")
