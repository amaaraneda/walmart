@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0runtime\python.exe" (
  echo Falta runtime\python.exe. Extraiga TODO el ZIP antes de iniciar.
  pause
  exit /b 1
)
if not exist "%~dp0artifacts\models\gondola-yolo26n.pt" (
  echo Falta el checkpoint del detector. Vuelva a copiar el ZIP completo.
  pause
  exit /b 1
)
if not exist "%~dp0artifacts\models\companero-yolo.pt" (
  echo Falta el checkpoint del modelo del companero. Vuelva a copiar el ZIP completo.
  pause
  exit /b 1
)
if not exist "%~dp0artifacts\models\void-yolo26n-candidate.pt" (
  echo Falta el checkpoint opcional de huecos. Vuelva a copiar el ZIP completo.
  pause
  exit /b 1
)
echo.
echo Gondola Vision - MVP beta
echo Iniciando servidor local. Espere "Application startup complete".
echo Despues abra http://127.0.0.1:8000/ en el navegador.
echo Los modelos se preparan mientras abre la pagina.
echo Mantenga esta ventana abierta mientras use la pagina.
echo.
if not defined GONDOLA_PREPARE_MODELS set "GONDOLA_PREPARE_MODELS=1"
if not defined OMP_NUM_THREADS set "OMP_NUM_THREADS=6"
"%~dp0runtime\python.exe" -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
echo.
echo El servidor se detuvo. Revise el error mostrado arriba.
pause
