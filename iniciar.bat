@echo off
rem Instala lo necesario la primera vez y abre la app. Se usa con doble clic.
setlocal
cd /d "%~dp0"
title WISP

if not exist manage.py (
  echo Primero extrae el ZIP completo y abre este archivo desde la carpeta extraida.
  goto :error
)

rem Los datos van fuera de esta carpeta para no perderlos al bajar otra version.
set "DATOS=%USERPROFILE%\WISP-datos"
if not exist "%DATOS%" mkdir "%DATOS%"
if not exist "%DATOS%\db.sqlite3" if exist db.sqlite3 (
  copy db.sqlite3 "%DATOS%\db.sqlite3" >nul || goto :error
  if exist archivos xcopy archivos "%DATOS%\archivos\" /e /i /q >nul
)
set "WISP_DB=%DATOS%\db.sqlite3"
set "WISP_ARCHIVOS=%DATOS%\archivos"
set "DJANGO_DEBUG=1"

if not exist venv\Scripts\python.exe (
  echo Preparando la app por primera vez...
  py -3 -m venv venv 2>nul || python -m venv venv
)
if not exist venv\Scripts\python.exe (
  echo No se encontro Python. Instalalo desde https://www.python.org/downloads/
  goto :error
)

fc /b requirements.txt venv\instalado.txt >nul 2>nul
if errorlevel 1 (
  echo Instalando componentes. Puede tardar varios minutos...
  venv\Scripts\python -m pip install --disable-pip-version-check -q -r requirements.txt || goto :error
  copy /y requirements.txt venv\instalado.txt >nul
)

rem Si otra copia sigue abierta, el navegador mostraria la version anterior.
venv\Scripts\python -c "import socket,sys; sys.exit(socket.socket().connect_ex(('127.0.0.1',8000))==0)"
if errorlevel 1 (
  echo Ya hay una ventana de la app abierta. Cierra esa ventana negra y abre este archivo otra vez.
  pause
  exit /b 1
)

venv\Scripts\python manage.py migrate -v 0 || goto :error
venv\Scripts\python manage.py primer_usuario || goto :error

echo.
echo La app se abrira en http://localhost:8000
echo Deja esta ventana abierta mientras la uses. Para cerrar la app, cierra la ventana.
echo.
start "" /min cmd /c "timeout /t 5 /nobreak >nul & start http://localhost:8000"
venv\Scripts\python manage.py runserver 8000
if errorlevel 1 goto :error
exit /b 0

:error
echo.
echo Algo fallo. Copia el texto de esta ventana y envialo en el chat.
pause
exit /b 1
