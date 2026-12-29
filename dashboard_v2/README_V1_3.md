# QUANT Dashboard 2.0 — Market Behavior V1.3
## Despliegue independiente, puerto 8502

Este paquete preserva Foundation V1 y añade tres páginas: Conditional Explorer (filtros combinables y baseline), Market Flow & Research (6 pestañas, resultados y controles), Replay causal 1m. Conserva los datos V1 originales. El alcance real se lee de v13/results/summary.json; PILOT no equivale a FULL. La ventana exacta es 2026-09-02 a 2026-11-30 UTC, contraste a partir del 17-oct. No estrategia, no TP/SL, no look-ahead.

### Actualización Git
1. Extraer el ZIP. Copiar los archivos completos de dashboard_v2/ sobre el repo local existente, revisar diferencias primero. No borrar carpetas ajenas.
2. Mantener .venv del VPS. El paquete incluye 60 Parquet raw del piloto (120 MB) y resultados piloto. No versionar raw masivo ni derivados full en Git.
3. `git add dashboard_v2/`, `git diff --cached --stat`, `git commit -m "Market Behavior V1.3"`, `git push`.
4. En VPS:

```bash
cd /home/multiservices-1m
git status --short
git pull --ff-only
cd dashboard_v2
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m unittest discover -s v13/tests -v
# Verificar que el proceso actual es el Dashboard 2.0.
pm2 describe quant-dashboard-v2
pm2 restart ecosystem.config.cjs --only quant-dashboard-v2 --update-env
curl -fsS http://127.0.0.1:8502/_stcore/health
pm2 logs quant-dashboard-v2 --lines 30 --nostream
```

Se conserva PM2 quant-dashboard-v2, puerto 8502 y el bind 0.0.0.0 solicitado anteriormente; restringir acceso por firewall a tu IP o proxy autenticado. No se actualiza Dashboard 1.0 ni LUX V2.

### Pipeline independiente y reproducible
La app solo lee datos persistidos. El código no descarga ni recalcula al navegar. Fuente oficial Binance USD-M, USDT, inventario archivístico de los ZIP originales. Se requieren ~5–10 GB para raws comprimidos más varios GB de derivados y spill; comprobar espacio antes. Recomendable usar un directorio de datos separado con suficiente disco y ajustar workers a capacidad del VPS. Los estados verified, absent y error se guardan por símbolo; reejecutar reanuda y verifica el hash del Parquet local. Los ZIP se verifican contra .CHECKSUM antes de parsear; audit original sin imputar. Raws particionados por symbol/month. 

```bash
cd /home/multiservices-1m/dashboard_v2
DATA=/home/multiservices-1m/data/market_behavior_v13
mkdir -p "$DATA"/{results,stage}
df -h "$DATA"
# Descarga piloto (si interesa reproducir los resultados entregados)
nice -n 10 .venv/bin/python -m v13.download --root "$DATA" --workers 12 --pilot-only
# Censo completo de archivos (disponibilidad, no checksum)
.venv/bin/python -m v13.inventory --root "$DATA" --out "$DATA/results/historical_inventory.csv" --workers 12
# Descarga completa. Guardar logs; no lanzar en paralelo con otros trabajos pesados.
nice -n 10 .venv/bin/python -m v13.download --root "$DATA" --workers 12
# Retry: no confundir error con ausencia
nice -n 10 .venv/bin/python -m v13.download --root "$DATA" --workers 8 --only-errors
# Motor DuckDB disk-backed. Rechaza censo incompleto. Requiere stage de esta corrida.
nice -n 10 .venv/bin/python -m v13.stage --root "$DATA" --scratch "$DATA/stage" --workers 2
nice -n 10 .venv/bin/python -m v13.full_engine --root "$DATA" --out "$DATA/results" --scratch "$DATA/stage"
```

Para mostrar el universo completo una vez terminado, apuntar PM2 a las rutas de esa corrida con variables QUANT_V13_RAW (directorio raw) y QUANT_V13_RESULTS (resultados). Nunca cambiar estas rutas antes de que summary.json se haya escrito exitosamente y se hayan verificado los resultados. Ejemplo de prueba separada sin afectar el proceso actual (usar puerto libre, loopback):
```bash
QUANT_V13_RAW="$DATA/raw" QUANT_V13_RESULTS="$DATA/results" .venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 18502
```
Una vez aprobada, agregar esas dos variables al bloque env de ecosystem.config.cjs y reiniciar únicamente quant-dashboard-v2. 
Para reejecutar solo el piloto:
```bash
.venv/bin/python -m v13.research --scope pilot --root "$DATA" --out "$DATA/results_pilot"
```

### Lectura de resultados
- `summary.json`: alcance real, protocolo hash, muestra y elegibilidad.
- `study_coverage.csv`: archivos de la muestra analizada; `historical_inventory.csv`: archivos listados en todo el universo de candidatos.
- `conditional.csv`: distribuciones por condición/split/horizonte.
- `matched.csv`: diferencia contra controles dentro de día, bins de volatilidad y retorno absoluto, bootstrap circular 3 días y Holm descriptivo.
- `incremental.csv`: ridge con alpha 100 entrenada solo exploración; evaluación temporal de MAE y R² contra mean baseline. No optimización.
- `snapshots.parquet`: información observable a cierre 15m, independiente de existencia de etiquetas futuras.
- `observations.parquet`: features más etiquetas FUTURAS con timestamps explícitos. Sólo consulta histórica, nunca en replay.
- Raw 1m replay: se revela barra completa únicamente después de su cierre; Flow al snapshot 15m más reciente <= corte. Etiquetas ocultas.

COIN según snapshot original; no presupone clasificación histórica ni listado actual. Ranking por quote60 dentro del panel elegible, no inflow neto. Las clases no COIN quedan separadas y se conservan en tabla del motor completo; análisis condicional primario COIN. Los porcentajes son unidades porcentuales; delta en puntos porcentuales. Los tamaños muestrales solapados no son número de trades independientes. La prueba de noviembre no es holdout virgen y no hay afirmaciones de causalidad ni rentabilidad. No hay información de spread, OI ni aggTrades granular.

## Resultado final del censo y dos paquetes
Censo completo del universo USDT del snapshot: 935 candidatos, 906 con archivo, 2.667 ZIP verificados, 138 combinaciones ausentes, 113.504.657 raws retenidos en ejecución, 778 instrumentos elegibles (528 COIN). Análisis completo DuckDB ejecutado; 8.873.844 observaciones COIN. Market Flow & Research abre agregados full; Conditional Explorer abre full si se instala el complemento compacto. No se necesita redescargar datos para esas vistas.

**Extraer ambos ZIP en la raíz del repo** (mismo árbol dashboard_v2):
1. Paquete principal: código, Foundation, resultados y raw piloto, agregados full.
2. Complemento QUANT_Market_Behavior_V13_Explorer_Data.zip: 180 particiones Parquet COIN full y mapa de condiciones. Mantener en dashboard_v2/v13/full_results/compact/. Archivos pequeños; si no querés incorporar 300 MB al Git, transferir sólo dicho complemento al VPS por SCP y extraer en raíz del repo allí. Sin complemento, Explorer usa piloto; agregados full siguen visibles.
Replay 1m por defecto tiene 20 símbolos y puede ampliarse con pipeline raw completo. Por tamaño, los 113,5 millones de raws y los Parquet completos multi-tipo/features/snapshots no se incluyen: se reconstruyen con downloader y full_engine. Adquisición y cómputo completos sí ejecutados. Los 60 raws piloto se conservan en el principal. v13/compact.py regenera el complemento full desde un pipeline local.
