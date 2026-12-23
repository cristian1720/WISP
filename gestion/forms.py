from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from .models import Cliente, Configuracion, Factura, Pago, Plan


class CampoFecha(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class PlanForm(forms.ModelForm):
    actualizar_clientes = forms.BooleanField(
        label="Cambiar también el valor de los clientes que pagan el valor anterior",
        required=False,
        initial=True,
    )

    class Meta:
        model = Plan
        fields = ["nombre", "valor"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            del self.fields["actualizar_clientes"]


class ClienteForm(forms.ModelForm):
    valor_mensual = forms.IntegerField(
        label="Valor a pagar",
        required=False,
        min_value=0,
        help_text="Vacío: usa el valor del plan. Con 0 no se le factura.",
    )

    class Meta:
        model = Cliente
        fields = [
            "nombre", "telefono", "direccion", "plan", "valor_mensual", "fecha_instalacion", "ip", "estado",
            "notas",
        ]
        widgets = {
            "fecha_instalacion": CampoFecha(),
            "telefono": forms.TextInput(attrs={"type": "tel"}),
            "notas": forms.Textarea(attrs={"rows": 3}),
        }

    def clean(self):
        datos = super().clean()
        if datos.get("valor_mensual") is None and datos.get("plan"):
            datos["valor_mensual"] = datos["plan"].valor
        # Cambiarla dejaría suspendida la IP anterior, que podría pasar a otro cliente.
        corte = self.instance.corte if self.instance.pk else None
        if corte and (
            datos.get("ip") != corte.ip or datos.get("estado") != Cliente.Estado.ACTIVO
        ):
            raise ValidationError(
                "Este cliente está suspendido. Reactívalo antes de cambiar su IP o retirarlo."
            )
        return datos


class ImportarForm(forms.Form):
    MAX_BYTES = 5 * 1024 * 1024

    archivo = forms.FileField(
        label="Archivo de Excel o CSV",
        widget=forms.ClearableFileInput(attrs={"accept": ".xlsx,.csv"}),
    )

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if archivo.size > self.MAX_BYTES:
            raise ValidationError("El archivo pesa más de 5 MB.")
        return archivo


class CampoMes(forms.DateField):
    """Campo de mes del navegador (AAAA-MM), devuelto como el primer día del mes."""

    def __init__(self, **kwargs):
        super().__init__(
            input_formats=["%Y-%m"],
            widget=forms.DateInput(format="%Y-%m", attrs={"type": "month"}),
            **kwargs,
        )


class MesForm(forms.Form):
    mes = CampoMes(label="Mes a facturar")

    def clean_mes(self):
        mes = self.cleaned_data["mes"]
        if not date(2000, 1, 1) <= mes <= date(2100, 1, 1):
            raise ValidationError("Elige un mes válido.")
        return mes


class GenerarForm(MesForm):
    vencimiento = forms.DateField(label="Fecha límite de pago", widget=CampoFecha())

    def clean(self):
        datos = super().clean()
        mes, vencimiento = datos.get("mes"), datos.get("vencimiento")
        if mes and vencimiento and vencimiento < mes:
            self.add_error("vencimiento", "No puede ser anterior al mes que se factura.")
        return datos


class FacturaForm(forms.ModelForm):
    class Meta:
        model = Factura
        fields = ["concepto", "valor", "vencimiento"]
        widgets = {"vencimiento": CampoFecha()}

    def clean_valor(self):
        valor = self.cleaned_data["valor"]
        if valor < self.instance.pagado:
            raise ValidationError("No puede ser menor que lo que el cliente ya pagó.")
        return valor


class PagoForm(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ["valor", "fecha", "metodo", "referencia"]
        widgets = {"fecha": CampoFecha()}

    def clean_fecha(self):
        fecha = self.cleaned_data["fecha"]
        if fecha > timezone.localdate():
            raise ValidationError("La fecha del pago no puede ser futura.")
        return fecha


class EntradaDeFotos(forms.ClearableFileInput):
    allow_multiple_selected = True


class CampoFotos(forms.FileField):
    """Varias fotos en un mismo campo."""

    MAX_FOTOS = 20
    MAX_BYTES = 10 * 1024 * 1024

    def __init__(self, **kwargs):
        atributos = {"accept": "image/jpeg,image/png,image/webp"}
        super().__init__(widget=EntradaDeFotos(attrs=atributos), **kwargs)

    def clean(self, data, initial=None):
        fotos = [super(CampoFotos, self).clean(foto, initial) for foto in data or [None]]
        if len(fotos) > self.MAX_FOTOS:
            raise ValidationError(f"Sube máximo {self.MAX_FOTOS} fotos a la vez.")
        if any(foto.size > self.MAX_BYTES for foto in fotos):
            raise ValidationError("Cada foto puede pesar máximo 10 MB.")
        return fotos


class SubirSoportesForm(forms.Form):
    fotos = CampoFotos(label="Fotos de los soportes")


class ConfirmarSoporteForm(PagoForm):
    cliente = forms.ModelChoiceField(
        Cliente.objects.all(), empty_label="Elige el cliente"
    )

    field_order = ["cliente", "valor", "fecha", "metodo", "referencia"]


class ConfiguracionForm(forms.ModelForm):
    class Meta:
        model = Configuracion
        fields = ["nombre_empresa", "dia_vencimiento", "primer_mes", "equipos_red"]
        widgets = {"equipos_red": forms.Textarea(attrs={"rows": 4})}


class TextosForm(forms.ModelForm):
    class Meta:
        model = Configuracion
        fields = [
            "medios_pago", "dias_recordatorio", "texto_disponible", "texto_recordatorio",
            "meses_suspension", "plazo_suspension", "texto_suspension",
        ]
        widgets = {
            "texto_disponible": forms.Textarea(attrs={"rows": 10}),
            "texto_recordatorio": forms.Textarea(attrs={"rows": 10}),
            "texto_suspension": forms.Textarea(attrs={"rows": 12}),
        }


class FiltroClientes(forms.Form):
    q = forms.CharField(label="Buscar", required=False)
    plan = forms.ModelChoiceField(Plan.objects.all(), required=False, empty_label="Todos")
    estado = forms.ChoiceField(
        choices=[("", "Todos"), *Cliente.Estado.choices], required=False
    )

    def aplicar(self, clientes):
        if not self.is_valid():
            return clientes
        datos = self.cleaned_data
        if datos["q"]:
            clientes = clientes.filter(
                Q(nombre__icontains=datos["q"])
                | Q(ip__icontains=datos["q"])
                | Q(telefono__icontains=datos["q"])
                | Q(direccion__icontains=datos["q"])
            )
        if datos["plan"]:
            clientes = clientes.filter(plan=datos["plan"])
        if datos["estado"]:
            clientes = clientes.filter(estado=datos["estado"])
        return clientes


class FiltroFacturas(forms.Form):
    q = forms.CharField(label="Cliente", required=False)
    mes = CampoMes(required=False)
    estado = forms.ChoiceField(choices=[("", "Todas"), *Factura.ESTADOS], required=False)

    def aplicar(self, facturas):
        if not self.is_valid():
            return facturas
        datos = self.cleaned_data
        if datos["q"]:
            facturas = facturas.filter(cliente__nombre__icontains=datos["q"])
        if datos["mes"]:
            facturas = facturas.filter(periodo=datos["mes"])
        return facturas.por_estado(datos["estado"])


class FiltroPagos(forms.Form):
    mes = CampoMes(required=False)
    metodo = forms.ChoiceField(
        label="Medio", choices=[("", "Todos"), *Pago.Metodo.choices], required=False
    )

    def aplicar(self, pagos):
        if not self.is_valid():
            return pagos
        datos = self.cleaned_data
        if datos["mes"]:
            pagos = pagos.filter(fecha__year=datos["mes"].year, fecha__month=datos["mes"].month)
        if datos["metodo"]:
            pagos = pagos.filter(metodo=datos["metodo"])
        return pagos
