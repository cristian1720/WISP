import re
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, validate_ipv4_address
from django.db import models
from django.db.models import Case, Count, Exists, F, Min, OuterRef, Q, Sum, Value, When
from django.db.models.functions import Coalesce, ExtractMonth, ExtractYear
from django.urls import reverse
from django.utils import timezone


TEXTO_DISPONIBLE = """Hola, {nombre}. Su factura de internet de {mes} ya está lista.

Valor por pagar: {valor}
Fecha límite: {fecha}
Medios de pago: {pago}

Cuando pague, envíenos el soporte por este chat. Gracias, {empresa}."""

TEXTO_RECORDATORIO = """Hola, {nombre}. Le recordamos que su factura de internet de {mes} vence el {fecha}.

Valor por pagar: {valor}
Medios de pago: {pago}

Si ya pagó, envíenos el soporte por este chat. Gracias, {empresa}."""


TEXTO_SUSPENSION = """Hola, {nombre}. Su servicio de internet tiene pagos atrasados de {meses}.

Total atrasado: {valor}
Medios de pago: {pago}

Para evitar la suspensión del servicio, póngase al día hasta el {fecha}.

Si ya pagó, envíenos el soporte por este chat para actualizar su cuenta. Gracias, {empresa}."""


def _validar_datos(texto, validos):
    """Evita que un dato mal escrito, como {nonbre}, le llegue así al cliente."""
    sobrantes = [d for d in re.findall(r"\{(.*?)\}", texto) if d not in validos]
    if sobrantes:
        raise ValidationError(
            f"No se reconoce {{{sobrantes[0]}}}. Usa solo: "
            + ", ".join(f"{{{d}}}" for d in sorted(validos)) + "."
        )
    if "{" in re.sub(r"\{.*?\}", "", texto):
        raise ValidationError("Falta cerrar una llave }.")


def validar_datos_del_texto(texto):
    _validar_datos(texto, {"nombre", "mes", "valor", "fecha", "pago", "empresa"})


def validar_texto_suspension(texto):
    _validar_datos(texto, {"nombre", "meses", "valor", "fecha", "pago", "empresa"})


def validar_lista_de_ips(texto):
    for ip in texto.split():
        try:
            validate_ipv4_address(ip)
        except ValidationError:
            raise ValidationError(f"«{ip}» no es una dirección IP. Escribe una por línea.")


class Configuracion(models.Model):
    """Ajustes del negocio. Solo existe una fila."""

    EMPRESA_INICIAL = "Mi WISP"

    class PrimerMes(models.TextChoices):
        PROPORCIONAL = "proporcional", "Cobrar solo los días usados"
        COMPLETO = "completo", "Cobrar el mes completo"
        GRATIS = "gratis", "No cobrar ese mes"

    nombre_empresa = models.CharField("nombre de la empresa", max_length=100, default=EMPRESA_INICIAL)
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
    medios_pago = models.CharField(
        "medios de pago",
        max_length=200,
        blank=True,
        help_text="Dónde te pagan. Por ejemplo: Nequi 300 000 0000 a nombre de Ana Ruiz.",
    )
    dias_recordatorio = models.PositiveSmallIntegerField(
        "días antes para recordar",
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(15)],
        help_text="Cuántos días antes de la fecha límite toca el recordatorio (1 a 15).",
    )
    texto_disponible = models.TextField(
        "aviso de que ya puede pagar",
        max_length=1000,
        default=TEXTO_DISPONIBLE,
        validators=[validar_datos_del_texto],
    )
    texto_recordatorio = models.TextField(
        "recordatorio antes de la fecha límite",
        max_length=1000,
        default=TEXTO_RECORDATORIO,
        validators=[validar_datos_del_texto],
    )
    meses_suspension = models.PositiveSmallIntegerField(
        "meses atrasados para avisar suspensión",
        default=2,
        validators=[MinValueValidator(1), MaxValueValidator(24)],
        help_text="Desde cuántas facturas vencidas aparece un cliente en Suspensión.",
    )
    plazo_suspension = models.PositiveSmallIntegerField(
        "días de plazo para ponerse al día",
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(30)],
        help_text="Se cuentan desde el día en que envías el aviso de suspensión.",
    )
    texto_suspension = models.TextField(
        "aviso de suspensión",
        max_length=1000,
        default=TEXTO_SUSPENSION,
        validators=[validar_texto_suspension],
    )
    equipos_red = models.TextField(
        "equipos que nunca se suspenden",
        blank=True,
        validators=[validar_lista_de_ips],
        help_text="Direcciones IP del router, tus antenas principales y tu propio computador, "
        "una por línea.",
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
        """Activos con meses anteriores sin factura que nadie ha revisado.

        Sin pagos registrados, no se sabe si deben alguno de sus meses. Con pagos, los
        meses que siguen al último pagado ya son deuda y solo quedan por revisar los
        huecos de este año.
        """
        mes_actual = timezone.localdate().replace(day=1)
        ultimo = (mes_actual - timedelta(days=1)).replace(day=1)
        enero = ultimo.replace(month=1)
        primera = (ExtractYear("primera_factura") * 12) + ExtractMonth("primera_factura")
        gratis = Configuracion.actual().primer_mes == Configuracion.PrimerMes.GRATIS
        pagos = Pago.objects.filter(factura__cliente=OuterRef("pk"), anulado=False)
        return (
            self.filter(
                estado=Cliente.Estado.ACTIVO,
                pagos_revisados=None,
                fecha_instalacion__lt=mes_actual,
            )
            .annotate(
                con_pagos=Exists(pagos),
                primera_factura=Min("facturas__periodo"),
                # El último mes completo puede estar todavía sin facturar: no es un hueco.
                facturados=Count("facturas", filter=Q(facturas__periodo__lt=ultimo)),
                del_anio=Count("facturas", filter=Q(facturas__periodo__range=(enero, ultimo))),
                esperados=Case(
                    When(fecha_instalacion__lt=enero, then=Value(ultimo.month)),
                    default=Value(ultimo.month + (not gratis)) - ExtractMonth("fecha_instalacion"),
                    output_field=models.IntegerField(),
                ),
            )
            .filter(
                Q(con_pagos=True, del_anio__lt=F("esperados"))
                | Q(con_pagos=False)
                & (
                    Q(primera_factura=None)
                    | Q(primera_factura__gt=F("fecha_instalacion"))
                    | Q(facturados__lt=ultimo.year * 12 + ultimo.month - primera)
                )
            )
            .order_by("nombre", "pk")
        )

    def sin_deuda_conocida(self):
        """Los que faltan por revisar y no tienen ningún pago: no conviene avisarles."""
        return self.por_revisar().filter(con_pagos=False)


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

    @property
    def corte(self):
        """La suspensión en curso, o None si tiene servicio."""
        return self.cortes.filter(reactivado=None).first()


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
        if estado == Factura.PROGRAMADA:
            return vigentes.filter(saldo__gt=0, emision__gt=hoy)
        if estado == Factura.VENCIDA:
            return self.por_cobrar().filter(vencimiento__lt=hoy)
        if estado == Factura.PENDIENTE:
            return self.por_cobrar().filter(vencimiento__gte=hoy)
        return self

    def por_cobrar(self):
        """Lo que ya se debe. No incluye meses adelantados a medias, que aún no se cobran."""
        return self.vigentes().filter(saldo__gt=0, emision__lte=timezone.localdate())


class Factura(models.Model):
    # El estado se calcula con los pagos y la fecha, así nunca queda desactualizado.
    PAGADA, PENDIENTE, VENCIDA, ANULADA = "pagada", "pendiente", "vencida", "anulada"
    PROGRAMADA = "programada"  # mes futuro con un adelanto que no lo cubre completo
    ESTADOS = [
        (PAGADA, "Pagada"),
        (PENDIENTE, "Pendiente"),
        (VENCIDA, "Vencida"),
        (ANULADA, "Anulada"),
        (PROGRAMADA, "Programada"),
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
        if self.emision > timezone.localdate():
            return self.PROGRAMADA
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
    grupo = models.UUIDField(
        null=True, blank=True, db_index=True,
        help_text="Une las partes de un mismo pago repartido entre varias facturas.",
    )

    class Meta:
        ordering = ["-fecha", "-pk"]


class Recordatorio(models.Model):
    """Aviso de pago que ya se abrió en WhatsApp para enviarlo."""

    class Tipo(models.TextChoices):
        DISPONIBLE = "disponible", "Ya puede pagar"
        RECORDATORIO = "recordatorio", "Recordatorio"
        # Cubre toda la deuda del cliente y se anota en su factura vencida más reciente.
        SUSPENSION = "suspension", "Suspensión"

    factura = models.ForeignKey(Factura, on_delete=models.CASCADE, related_name="recordatorios")
    tipo = models.CharField(max_length=12, choices=Tipo.choices)
    texto = models.TextField()
    enviado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creado", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["factura", "tipo"], name="un_aviso_de_cada_tipo_por_factura"
            )
        ]


class Corte(models.Model):
    """Una suspensión del servicio en el router, y cuándo terminó."""

    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name="cortes")
    # La que se suspendió. Se reactiva esta misma, aunque la del cliente cambie después.
    ip = models.GenericIPAddressField("dirección IP", protocol="IPv4")
    suspendido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    creado = models.DateTimeField(auto_now_add=True)
    reactivado = models.DateTimeField(null=True, blank=True)
    error = models.CharField(
        max_length=200, blank=True, help_text="Por qué no se pudo reactivar después de un pago."
    )

    class Meta:
        ordering = ["-creado", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["cliente"], condition=Q(reactivado=None), name="un_corte_en_curso_por_cliente"
            ),
            models.UniqueConstraint(
                fields=["ip"], condition=Q(reactivado=None), name="un_corte_en_curso_por_ip"
            ),
        ]
