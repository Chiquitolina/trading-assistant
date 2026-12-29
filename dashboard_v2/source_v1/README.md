# QUANT Market Behavior & Predictability Lab V1
Piloto técnico descriptivo; no detector de operabilidad ni estrategia.
## Ejecución
Python 3.10+ con numpy, pandas y pyarrow (entorno ya instalado en ejecución original).
```bash
python download.py --month 2026-11 --workers 16
python -m unittest -v test_lab
python resample.py
for i in $(seq 0 7); do OPENBLAS_NUM_THREADS=1 python analyze.py --month 2026-11 --shard "$i" --shards 8 & done
wait
python finalize.py --month 2026-11 --shards 8
python sample_paths.py
python flow_diagnostics.py
python crypto_ci.py
python build_viewer.py
```
Los históricos no están incluidos: se reconstruyen desde Binance y se validan con el checksum del proveedor. El JSON de universo conserva el snapshot original a efectos de reproducibilidad. Para expansión, usar --all con cada mes, en un directorio nuevo por corrida (la descarga guarda un manifiesto por mes y no mezcla datos). El análisis es de un mes y censura los bordes mensuales; para validación de múltiples meses es necesario enlazar segmentos contiguos y reservar holdout. No declarar independencia cronológica de este piloto.
## Archivos
- PROTOCOL.md: decisiones congeladas antes de resultados.
- download.py / analyze.py / resample.py / finalize.py / build_viewer.py: fuente.
- results/coverage-2026-11.csv y universe.json: inventario.
- results/daily-2026-11.csv, barriers-2026-11.csv, cohorts-2026-11.csv: resultados desagregados.
- results/*summary.csv y *_crypto_only.csv: tablas agregadas.
- results/flow15-2026-11.parquet: contexto transversal en panel muestral.
- tests.txt: ejecución de tests.
- Visor HTML: independiente, sin servidor ni red; replay de velas 15m completas, no predicciones.
