"""Lectura de la hoja de clientes (Excel o CSV) y su paso a la base de datos."""

import csv
import io
import ipaddress
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from django.db import transaction
from openpyxl import load_workbook

from ..models import Cliente, Plan

MAX_FILAS = 5000

# Encabezados aceptados, ya sin tildes ni mayúsculas. Se busca primero el nombre exacto.
COLUMNAS = {
    "nombre": ["nombre", "nombre del cliente", "nombre cliente", "nombres", "cliente"],
    "telefono": ["telefono", "celular", "whatsapp", "movil", "numero de telefono", "contacto"],
    "plan": ["plan", "plan contratado", "plan de internet", "megas", "velocidad"],
    "valor": [
        "valor", "valor a pagar", "valor plan", "valor mensual", "valor mb", "precio",
        "mensualidad",
    ],
    "fecha": [
        "fecha de instalacion", "fecha instalacion", "fecha", "instalacion", "fecha de ingreso",
    ],
    "ip": ["direccion ip", "ip", "ip cliente"],
    "direccion": ["direccion", "direccion de instalacion", "vereda", "barrio", "ubicacion"],
    "ultimo_pago": ["ultimo pago anotado", "ultimo pago", "ultimo mes pagado"],
}
OBLIGATORIAS = {"nombre": "nombre", "fecha": "fecha de instalación"}
PLAN_SIN_DEFINIR = "Sin definir"
LARGO_MAXIMO = {"nombre": 120, "plan": 80, "direccion": 160}


class ErrorDeArchivo(Exception):
    """El archivo completo no se puede usar. El mensaje se muestra al usuario."""


def normalizar(texto):
    sin_tildes = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sin_tildes.lower()).split())


def leer_valor(dato):
    """Convierte '$ 60.000', '60,000.00' o 60000 en 60000."""
    if isinstance(dato, (int, float)) and not isinstance(dato, bool):
        numero = dato
    else:
        texto = re.sub(r"(?i)cop|[$\s]", "", str(dato))
        if re.fullmatch(r"\d{1,3}([.,]\d{3})+", texto):
            texto = re.sub(r"[.,]", "", texto)
        else:
            # Quita los decimales finales y luego los separadores de miles.
            texto = re.sub(r"[.,]\d{1,2}$", "", texto)
            if not re.fullmatch(r"\d+|\d{1,3}([.,]\d{3})+", texto):
                raise ValueError
            texto = re.sub(r"[.,]", "", texto)
        numero = int(texto)
    if not 0 <= numero <= 100_000_000:
        raise ValueError
    return round(numero)


def leer_fecha(dato):
    if isinstance(dato, datetime):
        return dato.date()
    if isinstance(dato, date):
        return dato
    if isinstance(dato, (int, float)):
        if not 20000 <= dato <= 80000:  # número de serie de Excel, años 1954 a 2119
            raise ValueError
        return date(1899, 12, 30) + timedelta(days=int(dato))
    texto = str(dato).strip().split(" ")[0]
    for formato in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    raise ValueError


def leer_mes(dato):
    """Convierte «08/2026» en el primer día de ese mes."""
    encontrado = re.fullmatch(r"(\d{1,2})[/-](\d{4})", str(dato).strip())
    if encontrado:
        return date(int(encontrado[2]), int(encontrado[1]), 1)
    return leer_fecha(dato).replace(day=1)


def leer_ip(dato):
    return str(ipaddress.IPv4Address(str(dato).strip().split("/")[0].strip()))


def leer_telefono(dato):
    if isinstance(dato, float):
        dato = int(dato)
    texto = str(dato).strip()
    digitos = re.sub(r"\D", "", texto)
    if not 7 <= len(digitos) <= 15:
        raise ValueError
    return ("+" if texto.startswith("+") else "") + digitos


LECTORES = {
    "valor": (leer_valor, "El valor «{}» no es un número"),
    "fecha": (leer_fecha, "La fecha «{}» no se entiende, usa día/mes/año"),
    "ip": (leer_ip, "Queda sin IP: «{}» no es válida"),
    "telefono": (leer_telefono, "Queda sin WhatsApp: «{}» no es válido"),
    "ultimo_pago": (leer_mes, "Queda sin último pago: «{}» no es un mes como 08/2026"),
}
# Un dato malo en estas columnas se avisa, pero no impide guardar al cliente.
OPCIONALES = {"ip", "telefono", "ultimo_pago"}


def _filas_csv(contenido):
    for codificacion in ("utf-8-sig", "cp1252"):
        try:
            texto = contenido.decode(codificacion)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ErrorDeArchivo("No se pudo leer el archivo. Guárdalo como Excel (.xlsx).")
    primera = next((linea for linea in texto.splitlines() if linea.strip()), "")
    separador = max(";,\t", key=primera.count)
    try:
        return list(csv.reader(io.StringIO(texto, newline=""), delimiter=separador))
    except csv.Error as error:
        raise ErrorDeArchivo("El archivo CSV está dañado.") from error


def _filas_excel(contenido):
    try:
        libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        hoja = libro.worksheets[0]
        # Algunos programas guardan mal el tamaño de la hoja y se leería incompleta.
        hoja.reset_dimensions()
        filas = []
        for fila in hoja.iter_rows(values_only=True):
            filas.append(list(fila))
            if len(filas) > MAX_FILAS + 20:
                break
        libro.close()
        return filas
    except Exception as error:  # openpyxl lanza tipos muy distintos con archivos dañados
        raise ErrorDeArchivo("No se pudo abrir el archivo de Excel.") from error


def _ubicar_columnas(filas):
    """Busca la fila de encabezados entre las primeras y ubica cada columna."""
    for numero, fila in enumerate(filas[:15]):
        titulos = [normalizar(celda) for celda in fila]
        columnas = {}
        for campo, opciones in COLUMNAS.items():
            for opcion in opciones:
                if opcion in titulos and titulos.index(opcion) not in columnas.values():
                    columnas[campo] = titulos.index(opcion)
                    break
        if "nombre" in columnas and len(columnas) >= 2:
            faltan = [texto for campo, texto in OBLIGATORIAS.items() if campo not in columnas]
            if faltan:
                raise ErrorDeArchivo("Falta la columna: " + ", ".join(faltan) + ".")
            return numero, columnas
    raise ErrorDeArchivo(
        "No se encontró la fila de títulos. Debe tener al menos nombre y fecha de instalación."
    )


def leer_archivo(nombre, contenido):
    """Devuelve una lista de filas listas para guardarse en la sesión (solo texto y números)."""
    extension = nombre.lower().rsplit(".", 1)[-1]
    if extension == "xlsx":
        filas = _filas_excel(contenido)
    elif extension in ("csv", "txt"):
        filas = _filas_csv(contenido)
    else:
        raise ErrorDeArchivo("Usa un archivo de Excel (.xlsx) o CSV.")

    inicio, columnas = _ubicar_columnas(filas)
    if len(filas) - inicio > MAX_FILAS:
        raise ErrorDeArchivo(f"El archivo tiene más de {MAX_FILAS} filas.")

    resultado = []
    for numero, fila in enumerate(filas[inicio + 1 :], start=inicio + 2):
        crudos = {}
        for campo, indice in columnas.items():
            dato = fila[indice] if indice < len(fila) else None
            crudos[campo] = dato.strip() if isinstance(dato, str) else dato
        if all(dato in (None, "") for dato in crudos.values()):
            continue

        datos, errores, avisos = {"fila": numero}, [], []
        for campo, dato in crudos.items():
            if dato in (None, "") or (campo == "ultimo_pago" and normalizar(dato) == "ninguno"):
                continue
            if campo not in LECTORES:
                # Excel entrega «10» como 10.0 en columnas numéricas.
                if isinstance(dato, float) and dato.is_integer():
                    dato = int(dato)
                datos[campo] = " ".join(str(dato).split())
                continue
            lector, mensaje = LECTORES[campo]
            try:
                leido = lector(dato)
            except (ValueError, OverflowError):
                (avisos if campo in OPCIONALES else errores).append(mensaje.format(dato))
            else:
                datos[campo] = leido.isoformat() if isinstance(leido, date) else leido
        for campo, maximo in LARGO_MAXIMO.items():
            if len(datos.get(campo, "")) > maximo:
                errores.append(f"El dato de {campo} pasa de {maximo} letras")
        datos["errores"], datos["avisos"] = errores, avisos
        resultado.append(datos)
    if not resultado:
        raise ErrorDeArchivo("El archivo no tiene clientes.")
    return resultado


def _emparejar(filas):
    """Relaciona cada fila con un cliente ya guardado, o con None si es nuevo.

    Hay personas con dos servicios a su nombre, por eso manda nombre + IP y solo
    después el nombre, entre los clientes que ninguna otra fila haya tomado.
    """
    por_nombre = defaultdict(list)
    for cliente in Cliente.objects.select_related("plan").order_by("estado", "pk"):
        por_nombre[normalizar(cliente.nombre)].append(cliente)

    parejas, tomados = {}, set()
    for exigir_ip in (True, False):
        for indice, fila in enumerate(filas):
            if indice in parejas or not fila.get("nombre"):
                continue
            for cliente in por_nombre[normalizar(fila["nombre"])]:
                if cliente.pk in tomados or (exigir_ip and cliente.ip != fila.get("ip")):
                    continue
                parejas[indice] = cliente
                tomados.add(cliente.pk)
                break
    return parejas


def _marcar_ips_ocupadas(filas, parejas, errores_por_fila):
    """Agrega un error a cada fila cuya IP seguirá en uso por otro cliente activo.

    Una fila con error no se guarda, así que su cliente conserva la IP que tenía y
    eso puede afectar a otra fila. Por eso se repite hasta que no haya cambios.
    """
    activos = list(Cliente.objects.filter(estado=Cliente.Estado.ACTIVO, ip__isnull=False))
    fila_de = {cliente.pk: indice for indice, cliente in parejas.items()}
    hubo_cambios = True
    while hubo_cambios:
        hubo_cambios = False
        ocupadas = {}
        for cliente in activos:
            indice = fila_de.get(cliente.pk)
            libera = (
                indice is not None and not errores_por_fila[indice] and filas[indice].get("ip")
            )
            if not libera:
                ocupadas[cliente.ip] = cliente
        for indice, fila in enumerate(filas):
            dueno = ocupadas.get(fila.get("ip"))
            if errores_por_fila[indice] or dueno is None or parejas.get(indice) == dueno:
                continue
            errores_por_fila[indice].append(f"La IP {fila['ip']} ya la usa {dueno.nombre}")
            hubo_cambios = True


def analizar(filas):
    """Decide qué pasaría con cada fila: crear, actualizar, igual o error."""
    parejas = _emparejar(filas)
    # Un cliente nuevo sin plan queda en uno provisional, para completarlo después.
    filas = [
        fila if fila.get("plan") or indice in parejas else {**fila, "plan": PLAN_SIN_DEFINIR}
        for indice, fila in enumerate(filas)
    ]
    planes = {normalizar(plan.nombre): plan for plan in Plan.objects.all()}

    # Un plan nuevo toma el valor que más se repite entre sus clientes.
    valores_plan = defaultdict(Counter)
    nombres_plan = {}
    for fila in filas:
        clave = normalizar(fila.get("plan"))
        if clave and clave not in planes:
            nombres_plan.setdefault(clave, fila["plan"])
            if fila.get("valor") is not None:
                valores_plan[clave][fila["valor"]] += 1
    nuevos = {
        clave: Plan(nombre=nombre, valor=valores_plan[clave].most_common(1)[0][0], vigente=False)
        for clave, nombre in nombres_plan.items()
        if valores_plan[clave]
    }
    disponibles = planes | nuevos

    ips_archivo = Counter(fila["ip"] for fila in filas if fila.get("ip"))

    errores_por_fila = []
    for indice, fila in enumerate(filas):
        cliente = parejas.get(indice)
        errores = list(fila["errores"])
        if not fila.get("nombre"):
            errores.append("Falta el nombre")
        plan = disponibles.get(normalizar(fila.get("plan")))
        # Sin valor propio se usa el del plan, salvo que el plan sea nuevo o provisional.
        provisional = cliente is None and fila.get("plan") == PLAN_SIN_DEFINIR
        if fila.get("valor") is None and not errores and (
            provisional or (fila.get("plan") and plan is None)
        ):
            errores.append("Falta el valor a pagar")
        if not fila.get("fecha") and cliente is None:
            errores.append("Falta la fecha de instalación")
        if ips_archivo[fila.get("ip")] > 1:
            errores.append(f"La IP {fila['ip']} está repetida en el archivo")
        errores_por_fila.append(errores)
    _marcar_ips_ocupadas(filas, parejas, errores_por_fila)

    resultado = []
    for indice, fila in enumerate(filas):
        cliente = parejas.get(indice)
        errores = errores_por_fila[indice]
        plan = disponibles.get(normalizar(fila.get("plan")))

        cambios = {}
        if not errores:
            propuestos = {
                "nombre": fila["nombre"],
                "telefono": fila.get("telefono"),
                "plan": plan,
                "valor_mensual": fila.get("valor"),
                "fecha_instalacion": fila.get("fecha") and date.fromisoformat(fila["fecha"]),
                "ip": fila.get("ip"),
                "direccion": fila.get("direccion"),
                "ultimo_pago_anotado": fila.get("ultimo_pago")
                and date.fromisoformat(fila["ultimo_pago"]),
            }
            if cliente is None and propuestos["valor_mensual"] is None:
                propuestos["valor_mensual"] = plan.valor
            if cliente and cliente.plan.vigente and plan and not plan.vigente:
                # Las megas de la hoja no deshacen un plan que ya se corrigió en la app.
                propuestos["plan"] = None
            if cliente and cliente.valor_mensual and not propuestos["valor_mensual"]:
                propuestos["valor_mensual"] = None  # un 0 en la hoja es un dato sin llenar
            for campo, nuevo in propuestos.items():
                # Una celda vacía no borra lo que ya está guardado.
                if nuevo is not None and (cliente is None or getattr(cliente, campo) != nuevo):
                    cambios[campo] = nuevo

        if errores:
            accion = "error"
        elif cliente is None:
            accion = "crear"
        else:
            accion = "actualizar" if cambios else "igual"
        resultado.append(
            {"fila": fila, "accion": accion, "errores": errores, "cliente": cliente,
             "cambios": cambios}
        )
    return resultado


@transaction.atomic
def importar(filas):
    """Guarda las filas correctas y devuelve cuántas creó, actualizó y omitió."""
    analisis = analizar(filas)
    conteo = Counter(item["accion"] for item in analisis)

    pendientes = []
    for item in analisis:
        if item["accion"] not in ("crear", "actualizar"):
            continue
        plan = item["cambios"].get("plan")
        if plan is not None and plan.pk is None:
            plan.save()
        cliente = item["cliente"] or Cliente()
        for campo, valor in item["cambios"].items():
            setattr(cliente, campo, valor)
        pendientes.append(cliente)

    # Si dos clientes intercambian su IP, hay que soltarlas antes de asignarlas.
    Cliente.objects.filter(pk__in=[c.pk for c in pendientes if c.pk]).update(ip=None)
    for cliente in pendientes:
        cliente.save()
    return conteo
