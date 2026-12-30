# QUANT Dashboard 2.0 — Market Behavior V1.4.0
Actualización aditiva sobre V1.3, validación forward de panel. No sustituye el ZIP V1.3 ni su complemento. No modificar producción, Dashboard 1.0, LUX V2, PM2 de otros servicios o puertos.
## Entrega
Copiar el contenido de dashboard_v2/ del ZIP a dashboard_v2/ existente. Incluye app.py completo (V1.3 + nueva navegación), pages/v14_validation.py, v14/ con protocolo, universo, código, tests, informe, resultados CSV, modelos entrenados sólo en exploración, snapshots sin etiquetas y observaciones forward particionadas por día UTC/horizonte. El raw 1m auditado se reconstruye con el pipeline, no se incluye en el ZIP. No copiar a la raíz de la aplicación equivocada. Verificar diff de app.py si hubo cambios locales posteriores.
Requiere las dependencias existentes de V1.3; nueva página usa API width moderna (probada Streamlit 1.69 con Python 3.12; en VPS usar versión compatible con Python 3.10.12 que admita width en dataframe/plotly_chart). No se cambia requirements, config, puerto 8502 ni ecosystem.
## Git desde Windows PowerShell (después de extraer)
Desde el repo crypto-botardo, suponiendo ZIP extraído en Descargas con nombre QUANT_Dashboard_2.0_Market_Behavior_V1.4.0:
```powershell
$src = "$env:USERPROFILE\Downloads\QUANT_Dashboard_2.0_Market_Behavior_V1.4.0\dashboard_v2"
Test-Path "$src\v14\results\summary.json"
robocopy $src .\dashboard_v2 /E
git status --short
git diff -- dashboard_v2/app.py
git add dashboard_v2/app.py dashboard_v2/README_V1_4.md dashboard_v2/pages/v14_validation.py dashboard_v2/v14/
git diff --cached --stat
git commit -m "QUANT V1.4.0 forward validation panel"
git push origin microservices
```
Robocopy códigos 0–7 no son fallo; >=8 revisar. No usar /MIR. Confirmar que se agregaron los 56 parquet observacionales más snapshots. Si el usuario cambió app.py desde V1.3, fusionar solo nueva entrada V1.4 antes de commit. No agregar archivos ajenos.
## VPS Linux (sin tocar otros servicios)
```bash
cd /home/multiservices-1m
git status --short
git pull --ff-only origin microservices
cd dashboard_v2
.venv/bin/python -V
.venv/bin/python -m unittest discover -s v14/tests -v
pm2 restart quant-dashboard-v2
curl -fsS http://127.0.0.1:8502/_stcore/health
pm2 logs quant-dashboard-v2 --lines 30 --nostream
```
Si pull se bloquea por cambios locales, no resetear; revisar diff y guardar o resolver sólo archivos afectados. Si falta dependencia, instalar en .venv con requirements.txt existente, sin tocar otros entornos. No reiniciar otros procesos. La navegación nueva es V1.4 Validation → Validación independiente.
## Reproducir (opcional, separado del dashboard vivo)
Usar directorios fuera de repo y no lanzar adquisición en un VPS con recursos insuficientes. Se requieren red a data.binance.vision y storage. Panel probado; scope full está implementado, pero no ejecutado en este estudio y requiere más espacio/tiempo (reservar al menos 15–20 GB libres, vigilar CPU y disco). Full significa las 528 COIN previas elegibles, no nuevos listados.
```bash
cd /home/multiservices-1m/dashboard_v2
export OPENBLAS_NUM_THREADS=1
BASE=/home/quant-v14-research
mkdir -p "$BASE"
.venv/bin/python -m v14.acquire --root "$BASE/panel/raw_audit" --scope panel --workers 12
.venv/bin/python -m v14.validate --root "$BASE/panel/raw_audit" --out "$BASE/panel/results" --stage "$BASE/panel/stage" --scope panel
```
El downloader reusa archivos verificados por su hash, registra 404 por separado y reintenta errores. El analizador falla si queda un estado sin resolver o un hash distinto; usar staging nuevo para cada análisis. Nunca mezclar panel y full: cambiar --scope full en ambos comandos y usar directorios independientes o reutilizar raws con cuidado; no sobrescribir resultados del panel. Los resultados full deben ser auditados antes de publicar. Los archivos observacionales son retrospectivos: label_available_at indica cuándo se conoce el resultado. V1.4.4 replay específico no implementado aún.
