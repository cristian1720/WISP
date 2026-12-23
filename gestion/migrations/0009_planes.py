import re

from django.db import migrations, models

# Los planes que se venden desde diciembre de 2026: {megas: valor mensual}.
PLANES = {6: 35000, 8: 40000, 10: 50000}


def definir_planes(apps, schema_editor):
    """Los planes que ya existían salieron de la hoja importada: solo quedan vigentes estos tres.

    No cambia el plan ni el valor de ningún cliente.
    """
    Plan = apps.get_model("gestion", "Plan")
    Plan.objects.update(vigente=False)
    por_megas = {}
    for plan in Plan.objects.order_by("pk"):
        encontrado = re.fullmatch(r"\s*(\d+)\s*megas?\s*", plan.nombre, re.IGNORECASE)
        if encontrado:
            por_megas.setdefault(int(encontrado[1]), plan)
    for megas, valor in PLANES.items():
        plan = por_megas.get(megas) or Plan(nombre=f"{megas} Megas")
        plan.valor, plan.vigente = valor, True
        plan.save()


class Migration(migrations.Migration):
    dependencies = [("gestion", "0008_pago_repartido")]

    operations = [
        migrations.AddField(
            model_name="plan",
            name="vigente",
            field=models.BooleanField(
                default=True,
                help_text="Los clientes con un plan que ya no se vende quedan marcados para revisar.",
                verbose_name="se vende actualmente",
            ),
        ),
        migrations.RunPython(definir_planes, migrations.RunPython.noop),
    ]
