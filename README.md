# WISP: clientes y facturación

App web para administrar los clientes de un proveedor de internet: planes, facturas mensuales y pagos. No hace facturación electrónica.

## Qué hace

- Importa la hoja de clientes (Excel o CSV) y muestra los cambios antes de guardar.
- Genera las facturas de cada mes para los clientes activos, sin duplicarlas. Se cobra mes vencido: diciembre se paga hasta el día configurado de enero.
- Registra pagos completos o abonos. Cada factura queda pagada, pendiente o vencida según sus pagos y su fecha límite.
- Lee fotos de soportes de pago (Nequi y otros), propone el cliente y registra el pago cuando lo confirmas. La lectura se hace en el mismo equipo, sin costo y sin enviar las fotos a terceros.

Los recordatorios por WhatsApp, los cortes en MikroTik y la publicación en línea son las siguientes etapas.

## Usarla en tu computador

Necesitas [Python 3.12 o más reciente](https://www.python.org/downloads/). Abre una terminal en esta carpeta.

Windows (PowerShell):

```powershell
py -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
$env:DJANGO_DEBUG = "1"
venv\Scripts\python manage.py migrate
venv\Scripts\python manage.py createsuperuser
venv\Scripts\python manage.py runserver
```

Linux o Mac:

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
export DJANGO_DEBUG=1
venv/bin/python manage.py migrate
venv/bin/python manage.py createsuperuser
venv/bin/python manage.py runserver
```

Entra a http://localhost:8000 con el usuario que creaste. Para probar, importa `datos_ejemplo/clientes_ejemplo.csv`, que solo tiene datos ficticios.

Los datos quedan en `db.sqlite3` y las fotos de soportes en la carpeta `archivos`. Copia ambos para tener un respaldo.

## Datos personales

No subas la hoja real al repositorio. `.gitignore` excluye las hojas de cálculo, la base de datos y las fotos de soportes.

## Desarrollo

- Pruebas: `python manage.py test`
- Facturar el último mes completo desde la terminal: `python manage.py generar_facturas`
- Variables fuera del modo de desarrollo: `DJANGO_SECRET_KEY` y `DJANGO_ALLOWED_HOSTS` (obligatorias), `DJANGO_CSRF_TRUSTED_ORIGINS`, `WISP_DB` (ruta de la base de datos) y `WISP_ARCHIVOS` (carpeta de las fotos).
