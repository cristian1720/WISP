import io
from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from openpyxl import Workbook

from gestion.models import Cliente, Plan
from gestion.servicios import importacion as imp

TITULOS = "Nombre;Plan;Valor;Fecha instalación;IP\n"


def leer(texto):
    return imp.leer_archivo("hoja.csv", (TITULOS + texto).encode())


class LectoresTest(SimpleTestCase):
    def test_valores(self):
        for dato in ("$ 60.000", "60,000", "60000", 60000, 60000.0, "60.000,00", "60,000.00",
                     "60000.0", "$60.000 COP"):
            with self.subTest(dato=dato):
                self.assertEqual(imp.leer_valor(dato), 60000)
        self.assertEqual(imp.leer_valor("1.250.000"), 1250000)
        for dato in ("gratis", "-5", "60 mil", -1, float("nan")):
            with self.subTest(dato=dato), self.assertRaises(ValueError):
                imp.leer_valor(dato)

    def test_fechas(self):
        esperado = date(2025, 3, 5)
        for dato in ("05/03/2025", "5-3-2025", "2025-03-05", "5/3/25", datetime(2025, 3, 5), 45721):
            with self.subTest(dato=dato):
                self.assertEqual(imp.leer_fecha(dato), esperado)
        with self.assertRaises(ValueError):
            imp.leer_fecha("31/02/2025")

    def test_ip_y_telefono(self):
        self.assertEqual(imp.leer_ip(" 192.168.1.5/24 "), "192.168.1.5")
        with self.assertRaises(ValueError):
            imp.leer_ip("192.168.1.500")
        self.assertEqual(imp.leer_telefono("300 000-0000"), "3000000000")
        self.assertEqual(imp.leer_telefono(3000000000.0), "3000000000")


class ImportarTest(TestCase):
    def test_excel_con_titulo_arriba(self):
        libro = Workbook()
        hoja = libro.active
        hoja.append(["Listado de clientes"])
        hoja.append(["CLIENTE", "PLAN", "VALOR A PAGAR", "FECHA DE INSTALACIÓN", "DIRECCIÓN IP"])
        hoja.append(["Ana Prueba", "10 Megas", 60000, datetime(2025, 1, 2), "10.0.0.2"])
        hoja.append([None] * 5)
        archivo = io.BytesIO()
        libro.save(archivo)
        imp.importar(imp.leer_archivo("Hoja.XLSX", archivo.getvalue()))
        cliente = Cliente.objects.get()
        self.assertEqual(
            (cliente.nombre, cliente.plan.nombre, cliente.valor_mensual, cliente.ip),
            ("Ana Prueba", "10 Megas", 60000, "10.0.0.2"),
        )
        self.assertEqual(cliente.fecha_instalacion, date(2025, 1, 2))

    def test_repetir_no_duplica_y_actualiza(self):
        imp.importar(leer("Ana;Básico;50000;01/01/2025;10.0.0.1\nLuis;Básico;50000;01/01/2025;10.0.0.2\n"))
        conteo = imp.importar(
            leer("ana;básico;50000;01/01/2025;10.0.0.2\nLuis;Básico;55000;01/01/2025;10.0.0.1\n")
        )
        self.assertEqual(conteo["actualizar"], 2)
        self.assertEqual(Cliente.objects.count(), 2)
        self.assertEqual(Plan.objects.exclude(nombre__endswith="Megas").count(), 1)
        self.assertEqual(Cliente.objects.get(nombre="ana").ip, "10.0.0.2")

    def test_mismo_nombre_con_dos_servicios(self):
        hoja = "Ana;Básico;50000;01/01/2025;10.0.0.1\nAna;Básico;50000;01/01/2025;10.0.0.2\n"
        imp.importar(leer(hoja))
        self.assertEqual(Cliente.objects.count(), 2)
        self.assertEqual(imp.importar(leer(hoja))["igual"], 2)

    def test_ip_ocupada_o_repetida(self):
        imp.importar(leer("Ana;Básico;50000;01/01/2025;10.0.0.1\n"))
        conteo = imp.importar(
            leer(
                "Luis;Básico;50000;01/01/2025;10.0.0.1\n"
                "Eva;Básico;50000;01/01/2025;10.0.0.5\nLeo;Básico;50000;01/01/2025;10.0.0.5\n"
            )
        )
        self.assertEqual(conteo["error"], 3)

    def test_fila_con_error_conserva_su_ip(self):
        imp.importar(leer("Ana;Básico;50000;01/01/2025;10.0.0.1\n"))
        # Ana no se actualiza por la fecha mala, así que Luis no puede tomar su IP.
        conteo = imp.importar(
            leer("Ana;Básico;50000;99/99/2025;10.0.0.9\nLuis;Básico;50000;01/01/2025;10.0.0.1\n")
        )
        self.assertEqual(conteo["error"], 2)
        self.assertEqual(Cliente.objects.get().ip, "10.0.0.1")

    def test_celda_vacia_no_borra(self):
        imp.importar(leer("Ana;Básico;50000;01/01/2025;10.0.0.1\n"))
        self.assertEqual(imp.importar(leer("Ana;;;;\n"))["igual"], 1)

    def test_hoja_de_pagos(self):
        """Hoja con dirección, megas y una columna por mes, como la usan muchos WISP."""
        filas = imp.leer_archivo(
            "pagos.csv",
            (
                "ITEM ;FECHA INSTALACION;CLIENTE;mensaje;;DIRECCION ;MEGAS;TELEFONO;ip;VALOR  MB;ENERO;ENERO\n"
                "1;01/08/2020;ANA PRUEBA ;x;;V/ EL ROSAL;4 MEGAS ;3000000001;;40000;40000;suspendido\n"
                "2;01/08/2020;LUIS PRUEBA;x;;V/ EL ROSAL;;300;Abrir antena;50000;;\n"
                "3;01/08/2020;EVA PRUEBA;;;;;;;;;\n"
            ).encode(),
        )
        analisis = imp.analizar(filas)
        self.assertEqual([i["accion"] for i in analisis], ["crear", "crear", "error"])
        self.assertEqual(len(analisis[1]["fila"]["avisos"]), 2)
        self.assertEqual(analisis[2]["errores"], ["Falta el valor a pagar"])
        imp.importar(filas)
        ana, luis = Cliente.objects.order_by("nombre")
        self.assertEqual(
            (ana.direccion, ana.plan.nombre, ana.valor_mensual), ("V/ EL ROSAL", "4 MEGAS", 40000)
        )
        self.assertEqual((luis.plan.nombre, luis.ip, luis.telefono), ("Sin definir", None, ""))
        self.assertEqual(imp.importar(filas)["igual"], 2)

    def test_archivos_malos(self):
        for nombre, contenido in (
            ("a.xlsx", b"no es excel"), ("a.pdf", b""), ("a.csv", b""), ("a.csv", b"x;y\n1;2"),
            ("a.csv", b"Nombre;Plan;IP\nAna;x;1.1.1.1"),
        ):
            with self.subTest(nombre=nombre), self.assertRaises(imp.ErrorDeArchivo):
                imp.leer_archivo(nombre, contenido)

    def test_desde_la_web(self):
        self.client.force_login(get_user_model().objects.create_user("dueno"))
        archivo = SimpleUploadedFile(
            "c.csv", (TITULOS + "Ana;Básico;50000;01/01/2025;10.0.0.1\nEva;;;;\n").encode()
        )
        respuesta = self.client.post("/clientes/importar/", {"archivo": archivo}, follow=True)
        self.assertContains(respuesta, "Guardar 1 cliente<")
        self.assertEqual(Cliente.objects.count(), 0)
        self.client.post("/clientes/importar/revisar/")
        self.assertEqual(Cliente.objects.count(), 1)
        self.assertNotIn("importacion", self.client.session)
