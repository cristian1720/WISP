from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Min, Q, Sum
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone


class Configuracion(models.Model):
    """Ajustes del negocio. Solo existe una fila."""

    class PrimerMes(models.TextChoices):
        PROPORCIONAL = "proporcional", "Cobrar solo los días usados"
        COMPLETO = "completo", "Cobrar el mes completo"
        GRATIS = "gratis", "No cobrar ese mes"

    nombre_empresa = models.CharField("nombre de la empresa", max_length=100, default="Mi WISP")
    dia_vencimiento = models.PositiveSmallIntegerField(
        "día límite de pago",
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(28)],
        help_text="Cada mes se paga hasta este día del mes siguiente (1 a 28).",
    )
    primer_mes = models.CharField(
        "mes de instalación",
        max_length=12,
        choices=PrimerMes.choices,
        default=PrimerMes.PROPORCIONAL,
        help_text="Cómo se cobra el mes en que se instala un cliente nuevo.",
    )

    @classmethod
    def actual(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)


class Plan(models.Model):
    nombre = models.CharField(max_length=80, unique=True)
    valor = models.PositiveIntegerField("valor mensual")

    class Meta:
        ordering = ["valor", "nombre"]
        verbose_name_plural = "planes"

    def __str__(self):
        return self.nombre


class ClienteQuerySet(models.QuerySet):
    def por_revisar(self):
        """Activos con meses anteriores a su primera factura que nadie ha revisado.

        De ellos no se sabe si deben, así que no conviene avisarles ni cortarles.
        """
        mes_actual = timezone.localdate().replace(day=1)
        return (
            self.filter(
                estado=Cliente.Estado.ACTIVO,
                pagos_revisados=None,
                fecha_instalacion__lt=mes_actual,
            )
            .annotate(primera_factura=Min("facturas__periodo"))
            .filter(Q(primera_factura=None) | Q(primera_factura__gt=F("fecha_instalacion")))
            .order_by("nombre", "pk")
        )


class Cliente(models.Model):
    class Estado(models.TextChoices):
        ACTIVO = "activo", "Activo"
        RETIRADO = "retirado", "Retirado"

    nombre = models.CharField(max_length=120)
    telefono = models.CharField(
        "WhatsApp", max_length=20, blank=True, help_text="Celular que recibirá los recordatorios."
    )
    direccion = models.CharField("dirección", max_length=160, blank=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="clientes")
    valor_mensual = models.PositiveIntegerField(
        "valor a pagar", help_text="Lo que paga este cliente al mes. Con 0 no se le factura."
    )
    fecha_instalacion = models.DateField("fecha de instalación")
    ip = models.GenericIPAddressField("dirección IP", protocol="IPv4", null=True, blank=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.ACTIVO)
    notas = models.TextField(blank=True)
    ultimo_pago_anotado = models.DateField(
        null=True, blank=True, help_text="Mes que decía la hoja importada. Es solo una guía."
    )
    pagos_revisados = models.DateField(
        null=True, blank=True, help_text="Cuándo se pusieron al día sus meses anteriores."
    )

    objects = ClienteQuerySet.as_manager()

    class Meta:
        ordering = ["nombre", "pk"]
        constraints = [
            # La IP identificará a quién se le corta el servicio, así que no puede
            # repetirse. La de un cliente retirado sí queda libre.
            models.UniqueConstraint(
                fields=["ip"],
                condition=Q(estado="activo"),
                name="ip_unica_entre_activos",
                violation_error_message="Otro cliente activo ya usa esta dirección IP.",
            )
        ]

    def __str__(self):
        return self.nombre

    def get_absolute_url(self):
        return reverse("cliente", args=[self.pk])


class FacturaQuerySet(models.QuerySet):
    def con_saldo(self):
        # Al sumar pagos, Django descarta el orden de Meta y hay que repetirlo.
        return self.annotate(
            pagado=Coalesce(Sum("pagos__valor", filter=Q(pagos__anulado=False)), 0),
        ).annotate(saldo=F("valor") - F("pagado")).order_by(*self.model._meta.ordering)

    def vigentes(self):
        return self.filter(anulada=False)

    def por_estado(self, estado):
        """Filtra por estado. Requiere haber llamado antes a con_saldo()."""
        hoy = timezone.localdate()
        if estado == Factura.ANULADA:
            return self.filter(anulada=True)
        vigentes = self.vigentes()
        if estado == Factura.PAGADA:
            return vigentes.filter(saldo__lte=0)
        if estado == Factura.VENCIDA:
            return vigentes.filter(saldo__gt=0, vencimiento__lt=hoy)
        if estado == Factura.PENDIENTE:
            return vigentes.filter(saldo__gt=0, vencimiento__gte=hoy)
        return self


class Factura(models.Model):
    # El estado se calcula con los pagos y la fecha, así nunca queda desactualizado.
    PAGADA, PENDIENTE, VENCIDA, ANULADA = "pagada", "pendiente", "vencida", "anulada"
    ESTADOS = [
        (PAGADA, "Pagada"),
        (PENDIENTE, "Pendiente"),
        (VENCIDA, "Vencida"),
        (ANULADA, "Anulada"),
    ]

    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name="facturas")
    periodo = models.DateField("mes facturado", help_text="Primer día del mes.")
    concepto = models.CharField(max_length=160)
    valor = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    emision = models.DateField("fecha de emisión")
    vencimiento = models.DateField("fecha límite de pago")
    anulada = models.BooleanField(default=False)

    objects = FacturaQuerySet.as_manager()

    class Meta:
        ordering = ["-periodo", "cliente__nombre", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["cliente", "periodo"], name="una_factura_por_cliente_y_mes"
            )
        ]

    def __str__(self):
        return f"Factura {self.numero}"

    def get_absolute_url(self):
        return reverse("factura", args=[self.pk])

    @property
    def numero(self):
        return f"{self.pk:05d}"

    @property
    def estado(self):
        """Requiere que la factura venga de con_saldo()."""
        if self.anulada:
            return self.ANULADA
        if self.saldo <= 0:
            return self.PAGADA
        return self.VENCIDA if self.vencimiento < timezone.localdate() else self.PENDIENTE

    @property
    def estado_texto(self):
        return dict(self.ESTADOS)[self.estado]


class Soporte(models.Model):
    """Foto de un comprobante de pago enviada por un cliente."""

    PENDIENTE, CONFIRMADO, DESCARTADO = "pendiente", "confirmado", "descartado"
    ESTADOS = [
        (PENDIENTE, "Por confirmar"),
        (CONFIRMADO, "Confirmado"),
        (DESCARTADO, "Descartado"),
    ]

    foto = models.FileField(upload_to="soportes/")
    huella = models.CharField(max_length=64, unique=True, help_text="Evita subir la misma foto.")
    texto = models.TextField(blank=True)
    valor = models.PositiveIntegerField(null=True, blank=True)
    fecha = models.DateField(null=True, blank=True)
    referencia = models.CharField(max_length=80, blank=True)
    metodo = models.CharField(max_length=15, blank=True)
    descartado = models.BooleanField(default=False)
    subido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creado", "-pk"]

    @classmethod
    def por_estado(cls, estado):
        pagados = Pago.objects.filter(anulado=False, soporte__isnull=False).values("soporte")
        if estado == cls.CONFIRMADO:
            return cls.objects.filter(pk__in=pagados)
        return cls.objects.filter(descartado=estado == cls.DESCARTADO).exclude(pk__in=pagados)

    @property
    def estado(self):
        # Depende de los pagos: si se anulan, el soporte vuelve a quedar por confirmar.
        if self.pagos.filter(anulado=False).exists():
            return self.CONFIRMADO
        return self.DESCARTADO if self.descartado else self.PENDIENTE


class Pago(models.Model):
    class Metodo(models.TextChoices):
        EFECTIVO = "efectivo", "Efectivo"
        NEQUI = "nequi", "Nequi"
        DAVIPLATA = "daviplata", "Daviplata"
        TRANSFERENCIA = "transferencia", "Transferencia bancaria"
        OTRO = "otro", "Otro"

    factura = models.ForeignKey(Factura, on_delete=models.PROTECT, related_name="pagos")
    fecha = models.DateField("fecha del pago")
    valor = models.PositiveIntegerField("valor recibido", validators=[MinValueValidator(1)])
    metodo = models.CharField("medio de pago", max_length=15, choices=Metodo.choices)
    referencia = models.CharField("referencia o comprobante", max_length=80, blank=True)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    creado = models.DateTimeField(auto_now_add=True)
    anulado = models.BooleanField(default=False)
    soporte = models.ForeignKey(
        Soporte, on_delete=models.PROTECT, null=True, blank=True, related_name="pagos"
    )

    class Meta:
        ordering = ["-fecha", "-pk"]
