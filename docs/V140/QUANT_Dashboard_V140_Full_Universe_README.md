# QUANT Dashboard 2.0 · V1.4.0 Full Universe

## Qué se instala

El paquete de código amplía la instalación anterior de Dashboard 2.0 con V1.3. Incluye la navegación, la página completa V1.4, el motor V1.4 original, las nuevas herramientas de reproducción y sus pruebas. Conservá la base V1.3 y sus datos. Si partís únicamente del ZIP de fuentes, descomprimí primero el ZIP interno del Dashboard V1.3. El paquete de resultados incluye el panel V1.4 y sus datos. Los artefactos nuevos son independientes de Dashboard 1.0 y LUX.

El visor lee CSV pequeños y consulta las particiones Parquet con DuckDB. El inspector usa etiquetas futuras retrospectivas. El replay de V1.4 muestra exclusivamente snapshots cada 15 minutos con disponibilidad hasta el corte elegido. La página V1.3 conserva su replay de velas de un minuto. Separar el entrenamiento, contraste y forward con el selector de período o las tablas. Las distribuciones por símbolo de Estabilidad corresponden al subconjunto con emparejamiento intraactivo.

## Reproducir desde los archivos públicos

Usá un directorio de trabajo nuevo en almacenamiento de investigación. Se recomiendan 20 GB libres y 10 GB de RAM. El análisis entrega los mismos esquemas de columnas en cuatro carpetas. La ruta de salida final debe llamarse full y su directorio padre debe estar libre de resultados anteriores. Ejecutar en dashboard_v2 con el entorno de dependencias de la aplicación activado. Usar Python sin -O para conservar las aserciones del validador. Se mantienen los datos del panel original en v14/results y los manifiestos de v13/full_results.

```bash
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
work=$(mktemp -d)
echo "$work"
python -m v14.census
python -m v14.fetch_full "$work/zip" 16
python -m v14.stage_full "$work/zip" "$work/stage"
python -m v14.full_run "$work/stage" "$work/cache" "$work/run/full"
python -m v14.parity --full "$work/run/full" --out "$work/run/audit_full"
python -m v14.robust "$work/run/full"
# Tras instalar los resultados en v14/full, regenerar la sensibilidad del día 28 con python -m v14.availability.
```

Para reanudar una descarga interrumpida, repetí fetch_full con el mismo directorio. Los ZIP verificados se conservan junto con su SHA-256. Los HTTP 404 se registran como ausencias. Los errores no resueltos impiden completar el procesamiento. Para auditar una revisión posterior de Binance, empezá en otro directorio y contrastá el manifiesto resultante con full/coverage.csv. La validación confronta los meses con V1.3 y el panel con su manifiesto anterior. Una discrepancia histórica detiene el proceso. Nunca mezcles etapas de corridas distintas.

El motor original se conserva en v14/validate.py. El cálculo por tramos de diez días de full_run incorpora 45 minutos de contexto anterior para las tres posiciones previas del ranking. Los indicadores ya se construyeron con toda la serie contigua. Se reutilizan las funciones originales aggregate e incremental. Las particiones de diciembre contienen las observaciones con etiqueta y los snapshots se almacenan por separado. Usá v14/PROTOCOL.md, AUDIT.md y ROBUST.md para las definiciones detalladas.

- results contiene el panel de 40 con su ranking y sus propios coeficientes originales. Para regenerar únicamente sus diagnósticos adicionales ejecutá `python -m v14.robust v14/results`.
- full contiene las estimaciones principales, todos los Parquet del censo y los diagnósticos de robustez de full y rest.
- rest y panel_full descomponen el censo conservando su ranking y sus coeficientes. Cada uno empareja dentro de su subgrupo. El recuento de entrenamiento de los modelos corresponde al censo. Los controles pueden variar y las diferencias emparejadas no se suman.
- audit_full contiene la reconstrucción de símbolos, comparación histórica, cambios de ranking y registros de pruebas. Contrastá resultados por claves, sin depender del orden físico de las filas. El orden de agregación en paralelo puede modificar los últimos decimales.

Los ZIP de minutos y el almacenamiento temporal se regeneran con los comandos anteriores. Se distribuye el forward procesado y los agregados históricos para evitar versionar varios GB de datos. No se ejecuta un proceso de captura en producción.

## Integración en Git y despliegue en el VPS

La actualización se aplica al repositorio que ya contiene Dashboard 2.0 y V1.3. Ambos ZIP comienzan con `dashboard_v2/`. El ZIP de código contiene archivos completos de actualización. El ZIP de datos instala cinco directorios en `dashboard_v2/v14/`. La página consulta los datos desde el disco del VPS, así que el push y el pull por sí solos no los instalan.

### Preparar el commit local

Usá Bash desde la raíz del repositorio (también sirve Git Bash). Asigná a `ZIP_CODIGO` y `ZIP_DATOS` las rutas absolutas de los dos ZIP descargados. Revisá el estado y guardá los cambios locales antes de empezar. Si hay personalizaciones de `app.py` o de `.gitignore`, integrá sus diferencias antes del commit.

```bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
test "$(git branch --show-current)" = microservices
test -z "$(git status --porcelain)"
git pull --ff-only origin microservices
test -f dashboard_v2/pages/v13_research.py
release=$(mktemp -d)
unzip -q "$ZIP_CODIGO" -d "$release/code"
unzip -q "$ZIP_DATOS" -d "$release/data"
test -f "$release/code/dashboard_v2/app.py"
v14=dashboard_v2/v14
dirs=(full rest panel_full results audit_full)
for d in "${dirs[@]}"; do test -d "$release/data/$v14/$d"; done
cp -a "$release/code/dashboard_v2/." dashboard_v2/
```

Comprobá que `dashboard_v2/.gitignore` incluya las cinco reglas siguientes. Si ya hay datos versionados de V1.4, el siguiente commit retira del índice únicamente esos directorios. El VPS necesitará una copia previa porque el pull podría eliminar las copias que Git rastreaba.

```gitignore
/v14/full/
/v14/rest/
/v14/panel_full/
/v14/results/
/v14/audit_full/
```

```bash
mkdir "$release/previous-data"
for d in "${dirs[@]}"; do
  git check-ignore -q --no-index "$v14/$d/.probe"
  git rm -r --cached --ignore-unmatch -- "$v14/$d"
  if test -e "$v14/$d"; then mv "$v14/$d" "$release/previous-data/$d"; fi
  mv "$release/data/$v14/$d" "$v14/$d"
done
while IFS= read -r -d '' path; do
  git add -- "${path#"$release/code/"}"
done < <(find "$release/code/dashboard_v2" -type f -print0)
git add -- dashboard_v2/.gitignore
git diff --cached --check
git diff --cached --name-status
for d in "${dirs[@]}"; do test -z "$(git ls-files -- "$v14/$d")"; done
```

Revisá el diff antes de continuar. En los cinco directorios de datos sólo deberían aparecer bajas del índice si existían archivos rastreados. Guardá el SHA publicado para cotejarlo en el servidor.

```bash
git commit -m "QUANT V1.4.0: integrar validación del universo completo"
git push origin microservices
git rev-parse HEAD
```

### Instalar en el VPS

Subí el ZIP de datos a una ruta fuera del checkout y asignala a `ZIP_DATOS`. Asigná a `SHA_PUBLICADO` el hash completo del commit publicado. Ejecutá como el usuario que administra el proceso PM2 existente. Reservá espacio para la extracción y para una copia de los datos anteriores. Conservá la ruta de la copia hasta terminar las comprobaciones.

```bash
set -euo pipefail
cd /home/multiservices-1m
test "$(git branch --show-current)" = microservices
test -z "$(git status --porcelain --untracked-files=no)"
git status --short
pm2 describe quant-dashboard-v2
v14=dashboard_v2/v14
dirs=(full rest panel_full results audit_full)
backup=$(mktemp -d "$HOME/quant-v14-backup.XXXXXX")
echo "$backup"
git rev-parse HEAD > "$backup/previous-commit"
unzip -q "$ZIP_DATOS" -d "$backup/incoming"
for d in "${dirs[@]}"; do
  test -d "$backup/incoming/$v14/$d"
  if test -e "$v14/$d"; then cp -a "$v14/$d" "$backup/$d"; fi
done
git fetch origin microservices
test "$(git rev-parse FETCH_HEAD)" = "$SHA_PUBLICADO"
git pull --ff-only origin microservices
test "$(git rev-parse HEAD)" = "$SHA_PUBLICADO"
mkdir "$backup/after-pull"
for d in "${dirs[@]}"; do
  test -z "$(git ls-files -- "$v14/$d")"
  git check-ignore -q -- "$v14/$d/.probe"
  if test -e "$v14/$d"; then mv "$v14/$d" "$backup/after-pull/$d"; fi
  mv "$backup/incoming/$v14/$d" "$v14/$d"
done
cd dashboard_v2
.venv/bin/python -V
.venv/bin/python -m pip check
.venv/bin/python -c 'import altair, duckdb, pandas, pyarrow, streamlit'
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m unittest discover -s v14/tests -v
pm2 restart quant-dashboard-v2
curl --retry 12 --retry-delay 2 --retry-connrefused -fsS http://127.0.0.1:8502/_stcore/health
pm2 logs quant-dashboard-v2 --lines 30 --nostream
```

Detenete si falla una prueba, se detecta divergencia o hay cambios que puedan sobrescribirse. El entorno objetivo usa Python 3.10.12 y la página requiere una versión de Streamlit compatible con sus llamadas a `width="stretch"`. Comprobá que el endpoint devuelva `ok` y abrí **V1.4 Validation → Validación independiente**. Alterná entre panel, restantes y universo completo, abrí el inspector y confirmá que muestra observaciones. El proceso existente escucha en el puerto 8502 con bind `0.0.0.0`; conservá los controles de acceso existentes.

### Volver a la versión anterior

Si falla la nueva versión, usá el SHA guardado y los datos de la misma copia. Desde la raíz del VPS, asigná `backup` a la ruta impresa y `SHA_PUBLICADO` al commit desplegado. Revisá primero que nadie haya modificado el checkout. El siguiente procedimiento conserva los datos retirados y deja el servidor temporalmente en el commit anterior con HEAD desacoplado.

```bash
set -euo pipefail
cd /home/multiservices-1m
test "$(git rev-parse HEAD)" = "$SHA_PUBLICADO"
test -z "$(git status --porcelain --untracked-files=no)"
v14=dashboard_v2/v14
mkdir "$backup/failed-release"
for d in full rest panel_full results audit_full; do
  if test -e "$v14/$d"; then mv "$v14/$d" "$backup/failed-release/$d"; fi
done
git switch --detach "$(cat "$backup/previous-commit")"
for d in full rest panel_full results audit_full; do
  if test -d "$backup/$d"; then
    mkdir -p "$v14/$d"
    cp -a "$backup/$d/." "$v14/$d/"
  fi
done
pm2 restart quant-dashboard-v2
curl --retry 12 --retry-delay 2 --retry-connrefused -fsS http://127.0.0.1:8502/_stcore/health
pm2 logs quant-dashboard-v2 --lines 30 --nostream
```

Para el siguiente despliegue, corregí la versión en la rama compartida, respaldá otra vez los datos y volvé a `microservices` antes de aplicar el procedimiento. Registrá el SHA activo, la salida de las pruebas y el resultado del health check.

## Diagnósticos posteriores

Para reproducir las tablas adicionales de cobertura, atribución y error por símbolo sobre los datos instalados ejecutá los tres comandos de v14/ROBUST.md desde dashboard_v2. Los archivos MANIFEST.sha256 de cada ZIP se verifican por separado desde su propia carpeta de extracción con `sha256sum -c MANIFEST.sha256`. Los documentos se encuentran en docs/V140 de cada paquete. El registro runtime.txt describe el entorno de ejecución de investigación. No impone esas versiones al VPS.
