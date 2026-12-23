# WISP: clientes y facturación

App web para administrar los clientes de un proveedor de internet: planes, facturas mensuales y pagos. No hace facturación electrónica.

## Qué hace

- Importa la hoja de clientes (Excel o CSV) y muestra los cambios antes de guardar.
- Genera las facturas de cada mes para los clientes activos, sin duplicarlas. Se cobra mes vencido: diciembre se paga hasta el día configurado de enero.
- Registra pagos completos o abonos. Cada factura queda pagada, pendiente o vencida según sus pagos y su fecha límite.
- Recibe pagos adelantados: en un calendario se tocan los meses que paga el cliente, también atrasados, y un solo comprobante puede cubrir varios. Si no se elige ninguno, cubre primero lo que debe y, con lo que sobre, los próximos meses. El dinero cuenta en el mes en que entró.
- Pone al día los pagos anteriores: por cada cliente se marca qué meses pagó, cuáles debe y cuáles no se cobraron. Mientras un cliente no tenga ningún pago registrado, sus meses sin revisar no cuentan como deuda.
- Cuenta como deuda los meses terminados que siguen al último pagado. El mes en curso no se debe hasta que termine.
- Corrige pagos atrasados que quedaron como adelantos: en Pagos se revisa a qué meses pasan antes de guardar.
- Lee fotos de soportes de pago (Nequi y otros), propone el cliente y registra el pago cuando lo confirmas. La lectura se hace en el mismo equipo, sin costo y sin enviar las fotos a terceros.
- Prepara los avisos de pago por WhatsApp: uno cuando la factura está lista y un recordatorio antes de la fecha límite. Abre el chat con el mensaje escrito y tú lo envías desde tu WhatsApp, sin costo.
- Muestra el estado de pago de cada cliente: al día, pendiente o cuántos meses debe. Al tocar la barra de estado se filtra la lista. Quien tiene meses sin revisar aparece aparte.
- Muestra en una gráfica lo recibido cada mes.
- Lista los clientes con varios meses atrasados y prepara su aviso de suspensión, después de que revises la deuda. Solo es el mensaje.
- Suspende el servicio de un cliente y lo reactiva cuando se registra el pago de todo lo vencido. Antes comprueba la IP, la deuda, el aviso y su plazo. Por ahora trabaja con un router simulado: no le quita el internet a nadie.

El envío automático por WhatsApp, la conexión con el MikroTik para suspender y la publicación en línea son las siguientes etapas.

## Usarla en tu computador

Necesitas [Python 3.12 o más reciente](https://www.python.org/downloads/).

### Windows, con doble clic

1. [Descarga el ZIP](https://github.com/cristian1720/WISP/archive/refs/heads/claude/project-thread-suyuar.zip) y extráelo completo.
2. Abre `iniciar.bat` con doble clic. Si Windows muestra un aviso, elige "Más información" y "Ejecutar de todas formas".
3. La primera vez instala lo necesario y te pide crear tu usuario y contraseña. Después el navegador se abre solo.

Antes de abrir una versión nueva, cierra la ventana negra de la anterior. En el menú de la app se ve el número de versión.

Para abrir la app otro día, repite solo el paso 2. Los datos quedan en la carpeta `WISP-datos` de tu usuario de Windows, así que no se pierden al descargar una versión nueva.

### Windows, a mano

En el Símbolo del sistema (cmd), dentro de esta carpeta:

```bat
py -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
set DJANGO_DEBUG=1
venv\Scripts\python manage.py migrate
venv\Scripts\python manage.py createsuperuser
venv\Scripts\python manage.py runserver
```

En PowerShell cambia la tercera línea por `$env:DJANGO_DEBUG = "1"`. Hay que repetir esa línea en cada ventana nueva.

### Linux o Mac

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
export DJANGO_DEBUG=1
venv/bin/python manage.py migrate
venv/bin/python manage.py createsuperuser
venv/bin/python manage.py runserver
```

Entra a http://localhost:8000 con el usuario que creaste. Para probar, importa `datos_ejemplo/clientes_ejemplo.csv`, que solo tiene datos ficticios.

Los datos quedan en `db.sqlite3` y las fotos de soportes en `archivos`, dentro de esta carpeta o de `WISP-datos` si usas `iniciar.bat`. Copia ambos para tener un respaldo.

## Datos personales

No subas la hoja real al repositorio. `.gitignore` excluye las hojas de cálculo, la base de datos y las fotos de soportes.

## Desarrollo

- Pruebas: `python manage.py test`
- Facturar el último mes completo desde la terminal: `python manage.py generar_facturas`
- Variables fuera del modo de desarrollo: `DJANGO_SECRET_KEY` y `DJANGO_ALLOWED_HOSTS` (obligatorias), `DJANGO_CSRF_TRUSTED_ORIGINS`, `WISP_DB` (ruta de la base de datos) y `WISP_ARCHIVOS` (carpeta de las fotos).
