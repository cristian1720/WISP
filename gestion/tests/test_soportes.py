import io
import shutil
import tempfile
from datetime import date
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from PIL import Image, ImageDraw, ImageFont

from gestion.models import Factura, Pago, Soporte
from gestion.servicios import facturacion, lectura, soportes

from .test_facturacion import HOY, Base

NEQUI = """¡Envío exitoso!
Para
Wisp De Prueba
¿Cuánto?
$ 60.000,00
Número Nequi
300 111 2233
Fecha
4 de marzo de 2026 a las 03:45 p. m.
Referencia
M12345678
¿De dónde salió la plata?
Disponible"""


def imagen(color="white", formato="PNG"):
    archivo = io.BytesIO()
    Image.new("RGB", (30, 30), color).save(archivo, formato)
    return archivo.getvalue()


class InterpretarTest(SimpleTestCase):
    def interpretar(self, texto):
        with patch("django.utils.timezone.localdate", return_value=HOY):
            return lectura.interpretar(texto)

    def test_nequi(self):
        self.assertEqual(
            self.interpretar(NEQUI),
            {"valor": 60000, "fecha": date(2026, 3, 4), "referencia": "M12345678", "metodo": "nequi"},
        )

    def test_banco_con_costo_en_cero(self):
        datos = self.interpretar(
            "Bancolombia\nCosto de la transferencia\n$ 0,00\nSaldo\n$ 9.000\n"
            "Valor de la transferencia\n$140.000,00\n20 Feb 2026 - 10:33 a.m.\nComprobante No. 0000045678"
        )
        self.assertEqual(
            datos,
            {"valor": 140000, "fecha": date(2026, 2, 20), "referencia": "0000045678",
             "metodo": "transferencia"},
        )

    def test_palabras_pegadas_y_fecha_futura(self):
        self.assertEqual(self.interpretar("4demarzode2026")["fecha"], date(2026, 3, 4))
        self.assertIsNone(self.interpretar("4 de marzo de 2027")["fecha"])

    def test_sin_datos(self):
        datos = self.interpretar("foto de un gato")
        self.assertEqual((datos["valor"], datos["fecha"], datos["referencia"]), (None, None, ""))


class LecturaRealTest(SimpleTestCase):
    def test_lee_una_foto(self):
        foto = Image.new("RGB", (720, 700), "white")
        dibujo = ImageDraw.Draw(foto)
        for numero, linea in enumerate(["Cuanto?", "$ 60.000,00", "Referencia", "M12345678"]):
            dibujo.text((40, 60 + numero * 90), linea, "black", ImageFont.load_default(38))
        archivo = io.BytesIO()
        foto.save(archivo, "JPEG")
        datos = lectura.interpretar(lectura.leer_texto(archivo.getvalue()))
        self.assertEqual((datos["valor"], datos["referencia"]), (60000, "M12345678"))


class SoportesTest(Base):
    def setUp(self):
        super().setUp()
        carpeta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, carpeta)
        ajustes = override_settings(MEDIA_ROOT=carpeta)
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        lector = patch("gestion.servicios.lectura.leer_texto", return_value=NEQUI)
        self.lector = lector.start()
        self.addCleanup(lector.stop)
        self.ana = self.crear_cliente("ANA MARIA RUIZ", telefono="300 000 0001")
        self.crear_cliente("LUIS MORA - EVA DIAZ", telefono="3000000002")
        facturacion.generar(date(2026, 1, 1))
        facturacion.generar(date(2026, 2, 1))

    def subir(self, *contenidos):
        fotos = [SimpleUploadedFile("s.png", c) for c in contenidos]
        return self.client.post("/soportes/", {"fotos": fotos}, follow=True)

    def confirmar(self, soporte, **cambios):
        datos = {"cliente": self.ana.pk, "valor": 60000, "fecha": "2026-03-04", "metodo": "nequi",
                 "referencia": "M12345678", "mes": ["2026-01"], **cambios}
        return self.client.post(f"/soportes/{soporte.pk}/", datos, follow=True)

    def test_subir_no_registra_pago(self):
        self.subir(imagen("red"), imagen("blue"))
        self.assertEqual(Soporte.objects.count(), 2)
        self.assertEqual(Pago.objects.count(), 0)
        self.assertContains(self.client.get("/soportes/"), "M12345678", count=2)
        self.assertContains(self.client.get("/"), "2 soportes por confirmar")

    def test_foto_repetida_o_invalida(self):
        self.subir(imagen())
        self.assertContains(self.subir(imagen()), "ya se había subido")
        self.assertContains(self.subir(b"<svg onload=x>"), "No es una imagen")
        self.assertContains(self.subir(imagen(formato="GIF")), "Usa fotos JPG")
        self.assertEqual(Soporte.objects.count(), 1)

    def test_propone_cliente(self):
        casos = {
            "De\nAna Ruiz": "ANA MARIA RUIZ",
            "Mensaje\ninternet eva diaz": "LUIS MORA - EVA DIAZ",
            "Celular 300 000 0002": "LUIS MORA - EVA DIAZ",
            "Ana Pérez": None,
            "Ana Ruiz y Luis Mora": None,
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                cliente, _ = soportes.proponer_cliente(Soporte(texto=texto))
                self.assertEqual(cliente and cliente.nombre, esperado)

    def test_confirmar_paga_la_mas_antigua(self):
        self.subir(imagen())
        soporte = Soporte.objects.get()
        self.assertContains(self.client.get(f"/soportes/{soporte.pk}/?cliente={self.ana.pk}"), "Enero")
        self.confirmar(soporte)
        pago = Pago.objects.get()
        self.assertEqual((pago.factura.periodo, pago.soporte), (date(2026, 1, 1), soporte))
        self.assertEqual(soporte.estado, "confirmado")
        self.confirmar(soporte, referencia="M999999")
        self.assertEqual(Pago.objects.count(), 1)

    def test_un_soporte_paga_varios_meses_y_se_anula_completo(self):
        self.subir(imagen())
        soporte = Soporte.objects.get()
        self.confirmar(soporte, valor=100000, mes=["2026-01", "2026-02"])
        saldos = Factura.objects.con_saldo().filter(cliente=self.ana).values_list("saldo", flat=True)
        self.assertEqual(sorted(saldos), [0, 20000])
        self.client.post(f"/pagos/{Pago.objects.first().pk}/anular/")
        self.assertEqual(Pago.objects.filter(anulado=False).count(), 0)
        self.assertEqual(soporte.estado, "pendiente")
        self.confirmar(soporte)
        self.assertEqual(soporte.estado, "confirmado")

    def test_rechaza_referencia_usada_y_exceso(self):
        self.subir(imagen("red"), imagen("blue"))
        primero, segundo = Soporte.objects.all()
        self.assertContains(self.confirmar(primero, valor=60001), "Sobran $ 1. Marca en el calendario")
        self.confirmar(primero)
        self.assertContains(self.confirmar(segundo, referencia="m12345678"), "ya se usó")
        self.assertContains(self.client.get(f"/soportes/{segundo.pk}/"), "Posible soporte repetido")
        factura = Factura.objects.con_saldo().filter(saldo__gt=0).first()
        self.client.post(
            factura.get_absolute_url(),
            {"valor": 1000, "fecha": "2026-03-04", "metodo": "nequi", "referencia": "M12345678"},
        )
        self.assertEqual(Pago.objects.count(), 1)

    def test_un_comprobante_cubre_meses_vencidos_sin_revisar(self):
        self.subir(imagen("red"), imagen("blue"))
        primero, segundo = Soporte.objects.all()
        ruta = f"/soportes/{primero.pk}/?cliente={self.ana.pk}"
        self.assertContains(self.client.get(ruta), "Sin revisar")
        self.assertContains(self.confirmar(primero, mes=[]), "Marca en el calendario los meses")
        meses = ["2025-10", "2025-11", "2025-12", "2026-01"]
        self.confirmar(primero, valor=240000, mes=meses)
        pagos = Pago.objects.filter(anulado=False)
        self.assertEqual({f"{p.factura.periodo:%Y-%m}" for p in pagos}, set(meses))
        self.assertEqual({p.referencia for p in pagos}, {"M12345678"})
        r = self.confirmar(segundo, mes=["2026-02"])
        self.assertContains(r, "ya se usó")
        self.assertContains(r, "marcando todos los meses")

    def test_descartar_y_recuperar(self):
        self.subir(imagen())
        soporte = Soporte.objects.get()
        self.client.post(f"/soportes/{soporte.pk}/descartar/")
        self.confirmar(soporte)
        self.assertEqual(Pago.objects.count(), 0)
        self.assertContains(self.client.get("/soportes/?estado=descartado"), "M12345678")
        self.client.post(f"/soportes/{soporte.pk}/descartar/")
        self.confirmar(soporte)
        self.assertEqual(Pago.objects.count(), 1)

    def test_si_la_lectura_falla_se_completa_a_mano(self):
        self.lector.return_value = ""
        self.assertContains(self.subir(imagen()), "Elige el cliente")
        self.confirmar(Soporte.objects.get())
        self.assertEqual(Pago.objects.count(), 1)

    def test_la_foto_exige_sesion(self):
        self.subir(imagen())
        ruta = f"/soportes/{Soporte.objects.get().pk}/foto/"
        self.assertEqual(self.client.get(ruta)["Content-Type"], "image/png")
        self.client.logout()
        self.assertEqual(self.client.get(ruta).status_code, 302)
