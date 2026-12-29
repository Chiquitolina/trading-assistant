# QUANT Dashboard 2.0 — Market Behavior V1.3
## Informe final | Censo histórico e investigación condicional
**Estado: investigación real ejecutada en 90 días; resultados exploratorios, sin estrategia.** Fecha 29/12/2026. Fuente: Binance USD-M, universo archivístico USDT recuperado desde los ZIP V1 y Foundation; no USDC-margined u otros prefijos ajenos al snapshot.

### Cobertura
02/09/2026–30/11/2026 UTC. 935 candidatos; 906 con al menos un archivo mensual; 2.667 archivos verificados con SHA256 proveedor, 138 combinaciones símbolo/mes ausentes confirmadas, cero errores pendientes. 113.504.657 velas 1m retenidas: 35.536.438 septiembre (desde día 2), 39.194.890 octubre y 38.773.329 noviembre. Un hueco interno informado en octubre; segmentos separados, no imputación. Los conteos zero_trade del audit mensual incluyen 1-sep; no son conteos exactos de la ventana recortada.

| Tipo | Símbolos con archivo | Referencias elegibles |
|---|---:|---:|
| COIN |655|528|
| EQUITY |208|208|
| HK_EQUITY |17|17|
| KR_EQUITY |8|8|
| COMMODITY |8|8|
| PREMARKET |4|4|
| INDEX |3|2|
| CN_EQUITY |2|2|
| FX |1|1|
| Total |906|778|

5.686.626 snapshots observables; 11.367.813 observaciones etiquetadas (15/60m combinados), 8.873.844 COIN. La clase según snapshot no garantiza clasificación histórica. Las 128 series no elegibles se excluyen por reglas de features, no rendimiento. Censo completo de candidatos conocidos del snapshot USDT, no de todos los tipos de margen Binance.

### Protocolo
Registrado antes de examinar resultados nuevos; PROTOCOL.md documenta la corrección técnica de fecha UTC de disponibilidad. Exploración 02-sep–16-oct; contraste 17-oct–30-nov (45 días cada uno). Noviembre previamente conocido, no holdout virgen. Referencias a cierre cada 15m, features causales; etiquetas 15/60m no cruzan split, excluyen gaps y referencias sin trades o features incompletas. Rankings por tipo sobre snapshots observables antes de cruzar etiquetas. Flow = quote60 negociado, no inflow neto ni detector original. No TP/SL, estrategias ni P&L.

### COIN: magnitud y dirección
| H | Período | Rango baseline | Quintil superior Flow | N baseline |
|---|---|---:|---:|---:|
|15m|Explora|0,8194%|1,3414%|2.223.175|
|15m|Contraste|0,8098%|1,3217%|2.215.300|
|60m|Explora|1,7047%|2,7204%|2.221.624|
|60m|Contraste|1,6760%|2,6817%|2.213.745|

Rango 15m +63,2% relativo al baseline (incluye quintil), 60m +60,0%. Retorno firmado bruto del quintil en contraste -0,00104% a 15m, -0,00560% a 60m. Continuación/reversión 15m baseline: 44,28%/47,87%; quintil: 46,70%/49,62%; ceros no suman 100%.

### Controles emparejados (día UTC × vol15 × |ret15|)
| Condición, contraste | H | Delta rango pp | IC descriptivo 95% | Delta firmado pp | IC 95% firmado |
|---|---:|---:|---|---:|---|
|Quintil Flow|15|+0,5449|[0,5187;0,5748]|+0,00679|[0,00091;0,01247]|
|Quintil Flow|60|+1,0879|[1,0284;1,1536]|+0,00043|[-0,01140;0,01028]|
|RVOL >=2|15|+0,0686|[0,0395;0,0999]|-0,00990|[-0,02931;0,00790]|
|ER >=0,6|15|+0,0155|[-0,0040;0,0358]|+0,01098|[-0,00790;0,03191]|
|Aceleración quote60|60|-0,1484|[-0,2449;-0,0472]|+0,00152|[-0,04799;0,05539]|

Holm exploratorio quintil rango: 0,111888; firmado 15m: 0,767233. Con 1.000 réplicas p mínimo 2/1001; corrección por la familia impide incluso a la señal más extrema superar el primer umbral 5% en esta corrida. No confundir no aprobación con ausencia. Prerregistrar más réplicas en próxima investigación; no reajustar aquí. Vol alta/baja coinciden con bins de emparejamiento, sin controles comparables (NaN). No hay matching por activo, liquidez/spread o sesión intradía; no inferir causalidad. Entrada Top10, persistencia, taker, breadth y BTC no aportaron diferencia firmada confirmada a 15m. Tablas completas en matched.csv.

### Información incremental
Ridge alpha=100, escalado y media sólo exploración, misma población modelos anidados. MAE en porcentaje, menor es mejor.

| H / objetivo | Media entrenamiento | Precio+vol | +Flow | +Breadth/BTC |
|---|---:|---:|---:|---:|
| 15m rango | 0,468453 | 0,316197 | 0,314036 | 0,314714 |
| 60m rango | 0,945112 | 0,667255 | 0,661457 | 0,663732 |
| 15m firmado | 0,376351 | 0,376571 | 0,376623 | 0,376639 |
| 60m firmado | 0,759601 | 0,759737 | 0,759836 | 0,760065 |

Flow mejora modestamente MAE rango: 0,68% relativo 15m y 0,87% 60m frente a precio+vol. Contexto agregado sube MAE frente a +Flow (R² puede subir: otra métrica). R² rango 15m: 0,5002 / 0,5025 / 0,5035. Retorno firmado: R² ligeramente negativo vs promedio, MAE peor que la media. Piloto de 20 activos mostraba deterioro de MAE al añadir Flow, evidencia de sensibilidad al universo; el censo completo es resultado primario. No equivale a pronóstico calibrado ni prueba económica.

### Decisión
Separar magnitud de dirección/secuencia. Priorizar Flow para investigar actividad futura, no filtro de trading. Validar en período independiente, controlar por activo y liquidez, comparar pesos cross-sectional/por activo, aumentar réplicas prerregistradas y estudiar persistencia/ranking residual. No construir score de tradabilidad ni estrategia todavía.

### Entrega y reproducción
Foundation intacto más V1.3. Código, manifiestos, 60 raws piloto (2.592.000 velas) y resultados piloto incluidos; raws completos se verificaron y procesaron en scratch, pero no se empaquetaron (varios GB). Dataset compacto COIN completo de 8.873.844 observaciones en 180 particiones día/split/horizonte; condiciones predefinidas codificadas en bitmask, resultados y tiempos disponibles. ZIP separado para dashboard_v2/v13/full_results/compact permite Explorer completo y combinaciones de 16 condiciones. Raw replay 1m de 20 símbolos piloto hasta descargar raws completos en VPS; contexto Flow a cierre 15m sin labels. Parquet completo de features/etiquetas multi-tipo/snapshots no incluido; reproducible mediante README. Resultados agregados completos y checksums por raw en coverage.csv.
Tests Foundation y V1.3, ver logs; DuckDB validado sobre datos completos y paridad SQL/Pandas en piloto. Python construcción 3.12, objetivo VPS 3.10.12; no se ejecutaron comandos en VPS. Dashboard 1.0, producción y LUX V2 intactos. Sin subagentes; paralelismo descarga/CPU local.
