from datetime import date
from importlib import import_module

from django.apps import apps

from gestion.models import Cliente, Factura, Plan
from gestion.servicios import facturacion, planes
from gestion.servicios import importacion as imp

from .test_facturacion import Base


class PlanesTest(Base):
    url = "/planes/revisar/"

    def setUp(self):
        super().setUp()
        self.plan.delete()
        self.seis, self.ocho, self.diez = Plan.objects.order_by("valor")
        self.viejo = Plan.objects.create(nombre="4 Megas", valor=40000, vigente=False)

    def cliente(self, nombre, plan, valor, **datos):
        return self.crear_cliente(nombre, plan=plan, valor_mensual=valor, **datos)

    def revisiones(self):
        return {r.cliente.nombre: (r.sugerido and r.sugerido.nombre) for r in planes.por_revisar()}

    def test_la_migracion_conserva_lo_que_paga_cada_cliente(self):
        Plan.objects.all().delete()
        diez = Plan.objects.create(nombre="10 megas", valor=45000)
        ana = self.cliente("Ana", diez, 45000)
        import_module("gestion.migrations.0009_planes").definir_planes(apps, None)
        self.assertEqual(
            list(Plan.objects.filter(vigente=True).values_list("nombre", "valor")),
            [("6 Megas", 35000), ("8 Megas", 40000), ("10 megas", 50000)],
        )
        ana.refresh_from_db()
        self.assertEqual((ana.plan, ana.valor_mensual), (diez, 45000))
        self.assertTrue(ana.plan_por_revisar)

    def test_que_se_marca_y_que_se_sugiere(self):
        self.cliente("Correcta", self.ocho, 40000)
        self.cliente("Retirada", self.viejo, 0, estado="retirado")
        self.cliente("Mismo valor", self.viejo, 40000)
        self.cliente("Otro valor", self.viejo, 60000)
        self.cliente("Contradictoria", self.ocho, 50000)
        self.cliente("Sin valor", self.seis, 0)
        self.assertEqual(self.revisiones(), {
            "Mismo valor": "8 Megas", "Otro valor": None, "Contradictoria": None, "Sin valor": None})
        r = self.client.get(self.url)
        self.assertContains(r, "3 por corregir a mano")
        self.assertContains(r, "8 Megas vale $ 40.000, pero paga $ 50.000")
        self.assertContains(self.client.get("/"), "4 clientes</a> no coinciden")
        self.assertContains(self.client.get("/clientes/"), ">Revisar</span>", count=4)

    def test_corregir_varios(self):
        ana = self.cliente("Ana", self.viejo, 40000)
        eva = self.cliente("Eva", self.viejo, 60000)
        leo = self.cliente("Leo", self.viejo, 60000)
        facturacion.generar(date(2026, 2, 1))
        r = self.client.post(self.url, {
            f"plan_{ana.pk}": self.ocho.pk, f"valor_{ana.pk}": "40000",
            f"plan_{eva.pk}": self.diez.pk, f"valor_{eva.pk}": "$ 50.000",
            f"plan_{leo.pk}": "", f"valor_{leo.pk}": "60000"}, follow=True)
        self.assertContains(r, "Clientes corregidos: 2")
        self.assertEqual(
            list(Cliente.objects.values_list("plan__nombre", "valor_mensual")),
            [("8 Megas", 40000), ("10 Megas", 50000), ("4 Megas", 60000)])
        self.assertEqual(self.revisiones(), {"Leo": None})
        self.assertEqual(Factura.objects.get(cliente=eva).valor, 60000)

    def test_error_no_guarda_nada_y_conserva_lo_elegido(self):
        ana = self.cliente("Ana", self.viejo, 40000)
        eva = self.cliente("Eva", self.viejo, 0)
        r = self.client.post(self.url, {
            f"plan_{ana.pk}": self.ocho.pk, f"valor_{ana.pk}": "40000",
            f"plan_{eva.pk}": self.diez.pk, f"valor_{eva.pk}": ""})
        self.assertContains(r, "Escribe cuánto paga Eva")
        self.assertContains(r, " selected>", count=2)
        self.assertEqual(Cliente.objects.filter(plan=self.viejo).count(), 2)
        self.assertContains(self.client.post(self.url, {}), "Elige el plan de al menos un cliente")

    def test_reimportar_no_deshace_la_correccion(self):
        ana = self.cliente("Ana", self.diez, 50000)
        fila = {"fila": 2, "nombre": "Ana", "plan": "5 Megas", "valor": 0, "errores": [], "avisos": []}
        self.assertEqual(imp.importar([fila])["igual"], 1)
        ana.refresh_from_db()
        self.assertEqual((ana.plan, ana.valor_mensual), (self.diez, 50000))
        nueva = {**fila, "nombre": "Eva", "valor": 50000, "fecha": "2025-01-01"}
        imp.importar([nueva])
        self.assertEqual(self.revisiones(), {"Eva": "10 Megas"})

    def test_planes_sin_clientes_que_ya_no_se_venden(self):
        self.assertNotContains(self.client.get("/planes/"), "4 Megas")
        self.cliente("Ana", self.viejo, 40000)
        self.assertContains(self.client.get("/planes/"), "Ya no se vende")
