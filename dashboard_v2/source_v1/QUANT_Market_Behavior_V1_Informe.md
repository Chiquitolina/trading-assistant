# QUANT — Market Behavior & Predictability Lab V1
**Estado: piloto técnico V1.1/V1.2 ejecutado; V1.3 exploratoria parcial; no predictibilidad validada.** Corte: 29-12-2026. Sin estrategia, sin producción.

## 1. Contexto verificado
Se leyeron Trend_Pullback_V1_Informe.md y P02_V3_Informe.md (Library). Son antecedentes reportados, no reejecuciones: Trend Pullback obtuvo expectativa bruta y neta negativa en todos los grupos CHECK de noviembre; LUX + Flow no mejoró la expectativa. P02 validación independiente enero–julio 2026 no aprobó la región de caps. Se consultó el roadmap de Quant Data Platform. No fue localizado el Documento Maestro por título en esta recuperación; no se recuperaron los detectores originales de LUX ni Market Flow porque no son dependencia del piloto de precio puro. No se modificó ningún detector o servicio.

## 2. Datos y alcance
Fuente: archivos mensuales oficiales Binance USD-M, 1m, noviembre de 2026 UTC; inventario S3 paginado y snapshot exchangeInfo conservados. Panel técnico determinista (hash con semilla MBP1) de 96 símbolos: BTC, 63 USDT perpetuos activos y 32 prefijos archivísticos USDT fuera del grupo activo del snapshot. Estos últimos no equivalen necesariamente a deslistados. 95/96 archivos verificados con hash SHA256 publicado; MATICUSDT HTTP 404, no imputado. 4.078.950 velas; 94 meses completos (43.200 minutos) y uno parcial, SOXXUSDT (18.150); cero huecos internos, 694.934 velas sin transacciones excluidas como referencia, no imputadas. 71 COIN, 21 EQUITY, 2 HK_EQUITY, 1 PREMARKET. No se presupone que el universo actual de QUANT sea el universo histórico. El muestreo es representativo solamente de su protocolo, no de todo Binance, y mantiene sesgos de disponibilidad y snapshot. Noviembre ya fue estudiado en QUANT, no es holdout virgen.
Reconstrucción UTC de barras completas: 5m 815.790, 15m 271.930, 30m 135.965, 1h 67.982, 4h 16.995, 1D 2.832. Timestamp de disponibilidad = cierre del intervalo; sin barras parciales.
Archivos y checksums están en coverage-2026-11.csv. Todos los precios de referencia son cierres, no fills. La existencia de velas planas futuras sin trades no certifica ejecución.

## 3. Comportamiento incondicional
Panel completo, porcentajes en unidades %, eficiencia entre 0 y 1. Todas las observaciones elegibles por horizonte, muy solapadas. Rango es máximo H menos mínimo L relativo al precio de referencia. Desplazamiento > coste significa alcanzar al menos ese umbral en cualquier dirección; no ganancia ni dirección anticipable.

| Horizonte min | N | Retorno medio % | Rango medio % | Eficiencia media | Excursión >=0,16% |
|---:|---:|---:|---:|---:|---:|
|1|3.383.939|-0,00044|0,1581|0,8350|28,59%|
|5|3.383.635|-0,00225|0,4114|0,4528|73,01%|
|15|3.382.848|-0,00690|0,7441|0,2564|92,37%|
|60|3.379.250|-0,02852|1,5362|0,1245|98,28%|
|240|3.364.972|-0,12192|3,1730|0,0630|99,63%|

COIN solamente: 15m N=2.740.980, rango=0,7609%, eficiencia=0,2487, excursión >=0,16%=96,24%. La eficiencia decrece con el horizonte en parte mecánicamente por acumulación de distancia recorrida. No constituye por sí sola predictibilidad.

## 4. Barreras simétricas (panel completo)

| Horizonte/barrera | UP primero | DOWN primero | Ambiguo | Ninguna |
|---|---:|---:|---:|---:|
|5m / 0,20%|30,05%|30,67%|1,30%|37,98%|
|15m / 0,20%|42,27%|43,93%|1,35%|12,44%|
|15m / 0,50%|21,05%|21,45%|0,17%|57,34%|
|60m / 0,50%|38,96%|42,50%|0,22%|18,33%|

Escaso desequilibrio incondicional en 5/15m; sesgo bajista a 60m durante este mes. Matriz completa de 8 barreras × 9 horizontes, por símbolo, incluye ambas incidencias y tiempo medio a primer cruce conocido. No inventar orden intravela. Muestra horaria adicional (55.503 referencias, 831.345 filas referencia-horizonte-barrera), observaciones con volatilidad histórica positiva, 15/60/240m, 0,2/0,5% y 1/2/3x volatilidad 15m. A 15m, barrera 1x: 31,30% arriba primero, 35,96% abajo, 0,12% ambiguo y 32,62% sin cruce. Recorrido adverso anterior medio 0,108% para UP y 0,098% para DOWN; excluye la vela de cruce y es una cota inferior de adversidad intravela.

## 5. Continuación vs reversión (COIN, 15m)
Retorno firmado = signo del desplazamiento histórico 15m multiplicado por retorno futuro 15m. No es una estrategia ni P&L. Si signo cero, contribuye cero. IC descriptivo 95% bootstrap circular, 1.000 réplicas por bloques de 3 días completos; no ajustado por multiplicidad, solo 30 días y no demuestra estabilidad.

| Cohorte | N | % continuación | % reversión | Media firmada % | IC 95% |
|---|---:|---:|---:|---:|---|
|Base elegible|2.724.847|44,59|48,22|-0,00807|[-0,01628; 0,00009]|
|Eficiente ER15 >=0,6|142.247|43,65|53,16|-0,02476|[-0,04821; -0,00252]|
|Errático ER15 <=0,2|1.289.391|43,60|45,18|-0,00274|[-0,00708; 0,00153]|
|Subida anterior|1.256.077|44,18|52,34|-0,01736|[-0,03004; -0,00561]|
|Bajada anterior|1.367.154|48,27|48,01|-0,00012|[-0,01271; 0,01201]|
|Taker buy imbalance >=0,2|554.204|43,09|48,97|-0,01135|[-0,02024; -0,00282]|
|RVOL15 >=2|263.826|44,96|50,31|-0,00728|[-0,03810; 0,02431]|

Las proporciones no suman 100% por retornos cero o dirección previa cero. Hallazgo exploratorio: la eficiencia previa elevada se asocia a reversión corta, no continuidad, particularmente en un mes conocido bajista. No se ha controlado completamente por volatilidad, retorno previo, tipo de activo ni régimen. Retornos medios en magnitud inferiores incluso a 0,06% de coste de referencia; no implica que ninguna regla futura pueda funcionar. Alta RVOL se asocia a rango mayor (1,086% vs base 0,761%), no a dirección estable.

## 6. Market Flow, breadth y BTC (diagnóstico de muestra horaria, USD-M completo)
No es el Market Flow original, sino ranking causal por quote volume móvil 60m, medido sobre panel disponible. No es inflow neto. 55.433 observaciones 15m después de cruzar con contexto; no representativas de todo Binance.
- Top 20% quote: rango 1,174%, continuación 48,12%, retorno firmado +0,0117%; resto: 0,712%, 45,12%, +0,0044%. Control volumétrico grueso: vol15 <0,2% rango 0,367%/0,353%; vol15 [0,2%,0,5%) 0,688%/0,647%; vol15 >=0,5% 1,897%/1,113%. Por tanto parte de diferencia refleja actividad/volatilidad, no dirección.
- Breadth >=70%: retorno medio +0,0236%; breadth <=30%: -0,0523%; retorno firmado +0,0193% y +0,0157%. No ablation ni prueba de aporte incremental.
- BTC alineado con dirección pasada del activo: firmado +0,0274%; opuesto -0,0196%. Resultados condicionados, sin validación fuera de muestra, sin incluir costes ni definir filtro.
- La evidencia horaria de continuación difiere del muestreo de todos los minutos; debe analizarse sensibilidad a cadencia, sesión y composición. No seleccionar por resultado. 
Los diagnósticos son candidatos a un prerregistro independiente, no hallazgos confirmatorios.

## 7. Auditoría y límites
8/8 tests unitarios ejecutados; coherencia de conteos de barreras verificada; script JavaScript del visor validado con node --check. No se hizo QA visual en navegador. Se conservan barras de 15m para el visor y muestra de caminos en Parquet (no todos los caminos minuto a minuto). Reconstruibles con scripts. No se desarrolló todavía inspector intravela de cada observación ni replay de predicciones; el modo replay oculta estadísticas retrospectivas y revela velas de 15m al cierre. No se analizaron LUX, RSI, aggTrades, OI, spread o profundidad. Falta matriz de todos los caminos para retrocesos/normalización y controles emparejados exhaustivos; excursión adversa previa se calculó en muestra horaria. Faltan histórico 90/365 días, walk-forward, purge/embargo, corrección de comparaciones, ablations, estabilidad mensual y validación prospectiva. Los cálculos no prueban causalidad, significancia confirmatoria ni expectativa económica.

## 8. Decisión de continuidad
V1.1/V1.2: piloto técnico realizado, universo completo pendiente. No avanzar a V1.4/V1.5 ni diseñar una entrada hasta alcanzar cobertura multimensual y registrar hipótesis antes del holdout. V1.3 prioritaria en 90 días (septiembre–noviembre 2026, histórico conocido): universo COIN históricamente elegible, inventario de archivos por mes, sin asumir actuales; estudiar por separado (i) eficiencia + retorno previo vs reversión, (ii) actividad/ranking residual después de controlar volatilidad, liquidez y momentum, (iii) contribución BTC y breadth. Reservar meses independientes y prospectivos, evaluar 15m y 60m por separado, corrección Holm y bootstrap por bloques de fechas, controles emparejados y baseline de momentum simple. Parámetros iniciales registrados en PROTOCOL.md. No clasificar días GOOD/BAD.

## 9. Reproducción
Ver README, PROTOCOL, manifests, código fuente, resultados por día/símbolo y horizonte, muestras y visor. No se incluyen datos crudos: reproducibles a partir de manifiesto oficial y código. 
