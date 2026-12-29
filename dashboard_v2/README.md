# QUANT Dashboard 2.0 — Foundation & Market Behavior Lab V1

**Release 1.0 · 29 diciembre 2026.** Laboratorio descriptivo, exclusivamente noviembre de 2026 UTC. No opera, no genera recomendaciones ni modifica producción. No es un detector de días rentables.

## Qué incluye

- Streamlit multipágina: panorama, calendario, inspector diario, inspector por activo, matriz de barreras, explorador estadístico, replay causal y procedencia.
- Parquet local (sin servicios externos); DuckDB en memoria, consultas parametrizadas con filtros. Fallback PyArrow si DuckDB no está instalado. No descarga de Binance ni conexión Redis/SQLite en la aplicación.
- Datos originales: agregados 1m por día, símbolo, horizonte, barrera y cohorte; contexto Flow de 15m, muestra horaria y OHLC 15m.
- Código original preservado en `source_v1/`; manifiesto de procedencia, checksums, inventario de universe y exchangeInfo en `reference/`; tests originales y nuevos. El conversor reproduce el paquete Parquet desde el directorio results del ZIP original.
- 95 archivos verificados, 71 COIN; 88 activos con referencias elegibles, 64 COIN. Siete archivos COIN no registraron trades en todo noviembre. El catálogo nuevo incluye también estas series, sin cambiar ponderaciones ni estadísticas originales.
- 4.078.950 velas 1m reportadas por el piloto (no se incluyen raws); 271.930 barras 15m completas y 831.345 filas de trayectorias muestrales.

## Instalación en el VPS (sin tocar Dashboard 1.0)

El ZIP se extrae localmente junto a la raíz de tu repo existente; contiene una sola carpeta nueva `dashboard_v2/`. Antes de copiar, verificá que esa carpeta no exista o que no haya cambios propios. Si existe, revisá las diferencias manualmente en vez de sobrescribir. No hace falta tocar ecosistemas PM2 previos, LUX, Telegram ni procesos market-intelligence.

Desde tu máquina con el repo:
```bash
# Después de extraer el ZIP y copiar dashboard_v2/ a la raíz del repo.
git status --short
git add dashboard_v2/
git diff --cached --stat
git commit -m "Add independent QUANT Dashboard 2.0 Market Behavior Lab"
git push
```

En VPS, con el usuario que administra los procesos PM2 existentes:
```bash
cd /home/multiservices-1m
git status --short
git pull --ff-only
cd dashboard_v2
python3.10 --version  # objetivo 3.10.12
python3.10 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
(cd source_v1 && ../.venv/bin/python -m unittest -v test_lab)
ss -ltn | grep ':8502' || true
pm2 list
```
Verificá que el puerto 8502 esté libre y que no exista ya un proceso `quant-dashboard-v2`. Si hay errores de tests, no iniciar. Si ambos están libres:
```bash
pm2 start ecosystem.config.cjs --only quant-dashboard-v2
pm2 logs quant-dashboard-v2 --lines 30
# Ctrl+C para salir de los logs sin detener servicio
curl -fsS http://127.0.0.1:8502/_stcore/health
pm2 list
```
Opcional, persistir lista de procesos con `pm2 save` solo después de revisar el estado de los demás servicios (PM2 guarda el conjunto global).
No se aplica automáticamente ningún comando. Puerto y nombre son propuestas no verificados en VPS.

Acceso inicial seguro (local):
```bash
# Desde tu PC, sustituí usuario y host
ssh -L 8502:127.0.0.1:8502 usuario@host-vps
```
Abrir http://localhost:8502. El servidor escucha solo loopback; si querés acceso por dominio, configurar reverse proxy autenticado y TLS aparte. No exponer Streamlit directamente sin autenticación. No se incluye cambio de Nginx.

Arranque manual (alternativa a PM2, no ejecutar ambos a la vez):
```bash
cd /home/multiservices-1m/dashboard_v2
.venv/bin/python -m streamlit run app.py
```

Retirada del dashboard nuevo sin modificar otros procesos:
```bash
pm2 stop quant-dashboard-v2
pm2 delete quant-dashboard-v2
```

## Uso

Elegí universo (COIN por defecto) y jornada en UTC. Gráficos de cierre de barra se muestran en Argentina por defecto, o UTC. El 1 de noviembre UTC empieza el 31 de octubre a las 21:00 en Argentina. No se cambia el día de agregación estadística: se conserva el del minuto de referencia original (apertura UTC). En Flow y muestra horaria, el último cierre de cada jornada se incluye en el día UTC terminado.

- Panorama: agregados ponderados por N en todo el mes.
- Calendario: cada día, métrica descriptiva y horizonte. El rango futuro puede atravesar medianoche; no es una feature conocida al comienzo del día.
- Inspector diario: BTC como contexto, ranking quote60 y breadth recalculados sobre universo seleccionado, dispersión, tabla y distribución de comportamiento futuro por activo.
- Inspector por activo: vela y volumen 15m, métricas por horizonte y muestra de cruces horarios. Sin reconstruir velas minuto.
- Barreras: matriz 8×9, proporciones de primeros cruces, incidencias y latencia conocida; por universo o instrumento, mes completo. También muestra horaria normalizada.
- Estadísticas: cohortes originales, retorno firmado, continuación, reversión; intervalos 95% solo cuando el piloto los conservó. Diagnóstico Flow del panel completo, no se presenta como si fuera resultado del universo seleccionado.
- Replay causal: comienza 00:00 UTC, paso explícito de 15 minutos; vela visible solo con available_at <= corte; contexto solo cuando existe snapshot exactamente al corte, recalculado para el universo. Sin etiquetas futuras, cohortes o tablas diarias. No simula ejecución, ni genera predicción. Las barras de 15m agregadas se muestran al cierre, con sus precios redondeados tal como el visor original.
- Calidad: cobertura, manifest, tipos y disponibilidad. Exportación CSV en tablas.

## Definiciones y límites

Los porcentajes de retorno/rango/barrera son unidades porcentuales (0.20 = 0,20%). Las tasas son proporciones 0–1. `p_range_gt_0.16` significa que la excursión de un solo lado alcanzó 0,16%, no que el rango total superó ese umbral, ni rentabilidad. Las tasas de continuación y reversión no suman necesariamente 1.

Market Flow en V1 es quote volume negociado en ventana móvil 60m de los instrumentos elegibles del panel, no inflow neto ni el motor Market Flow original. Breadth = proporción ret60 positiva. El ranking de quote60 no es una señal. No hay OI/aggTrades/RSI/LUX. BTC no selecciona activos.

El ZIP original no contiene velas 1m, solo sus resultados y muestras. No se descargaron nuevos datos; no se revalidaron checksums Binance ni se reprodujo todo el cálculo desde raw. Agregaciones exactas verificadas contra las tablas preexistentes; no implica confirmación estadística. No se ampliaron períodos. No es holdout; no hay estrategia, rentabilidad, clasificador GOOD/BAD ni validación predictiva.

El entorno de construcción tiene Python 3.12, pandas/NumPy/PyArrow, pero no Streamlit, Plotly ni DuckDB en ese intérprete. PyPI no accesible por política de red. Se probaron las consultas y agregaciones con Arrow; la paridad DuckDB y los smoke tests Streamlit requieren el VPS o un entorno con dependencias. No se realizó QA visual en navegador ni se verificó Python 3.10 en ejecución. Los tests respectivos se omiten explícitamente cuando faltan dependencias; en VPS deben ejecutarse sin skips relacionados con dependencias.

## Reproducibilidad

Dentro de dashboard_v2, con el ZIP original ya extraído fuera del repo:
```bash
.venv/bin/python convert.py /ruta/lab_original/results --out /tmp/quant-v2-rebuild
```
No sustituir datos de release sin comparar el nuevo manifiesto. `source_v1/` conserva los scripts y el README histórico; para reejecutar desde raw preparar el laboratorio original por separado con su propio directorio results y data. No lanzar sus scripts desde el dashboard de producción.

## Organización

```text
dashboard_v2/
  app.py                   # navegación Streamlit
  pages/                   # 8 vistas independientes
  components/ui.py         # estilo y gráficos
  services/store.py        # Parquet / DuckDB o Arrow
  services/metrics.py      # ponderación, barreras, replay
  data/                    # Parquet + manifiesto
  reference/               # metadata y evidencias de tests
  source_v1/               # investigación original congelada
  convert.py               # migrador offline
  tests/                   # paridad, causalidad, smoke test
  .streamlit/config.toml    # tema, puerto, loopback
  ecosystem.config.cjs     # proceso PM2 independiente
  requirements.txt
```

### Resultado de QA de esta entrega

15 tests de dashboard aprobados, 3 omitidos por dependencias ausentes (DuckDB, navegación y smoke de páginas); 8 tests originales aprobados nuevamente. Ver reference/dashboard_tests.txt y reference/original_tests_rerun.txt. Comparación exacta (tolerancia 1e-12 relativa) de tablas migradas y barras contra el ZIP fuente: reference/migration_parity.txt. Todas las fuentes agregadas se conservan; las medianas no se promedian al agrupar.

## Actualización V1.3
Ver README_V1_3.md para las nuevas páginas, ejecución y alcance real. El bind externo 0.0.0.0 se conserva por solicitud anterior; proteger el puerto.
