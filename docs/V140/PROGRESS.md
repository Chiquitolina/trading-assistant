# QUANT SYSTEM — Progress

Última actualización: 2026-12-30
Etapa actual: V1.4.0 cerrada científicamente. V1.4.1 pendiente de decisión.
Fuente del registro inicial: resultados y entregas reportados en las conversaciones del proyecto. Esta actualización documental no reejecuta los experimentos.

## Resumen previo al censo
Market Flow elevado se asocia con mayor rango posterior, incluso en el panel forward de diciembre. Su aporte predictivo incremental frente a precio y volatilidad es muy pequeño o negativo; no se ha demostrado ventaja direccional ni económica. Flow en esta investigación significa volumen monetario negociado, no inflow neto.

## Historial de investigación

### Foundation / V1.1 / V1.2
- Piloto de noviembre: 95 archivos, 4.078.950 velas de 1m, 88 instrumentos elegibles (64 crypto).
- Dashboard Streamlit con Parquet/DuckDB y ocho páginas iniciales.
- Foundation: 18 tests aprobados en VPS.

### V1.3 — Conditional Behavior Analysis
- 2 septiembre–30 noviembre 2026 UTC: 45 días de exploración y 45 de contraste; noviembre no era virgen.
- 113.504.657 velas 1m, 778 instrumentos elegibles, 528 COIN, 8.873.844 observaciones COIN, 2.667 archivos mensuales verificados.
- Rango 15m top quintil Flow vs baseline: exploración 1,3414% vs 0,8194%; contraste 1,3217% vs 0,8098%.
- Diferencia controlada: +0,5449 pp (15m), +1,0879 pp (60m); no superó corrección por comparaciones múltiples.
- MAE 15m: media 0,468453%; precio+volatilidad 0,316197%; +Flow 0,314036%; +BTC/Breadth 0,314714%.
- Módulos: Conditional Behavior Explorer, Market Flow & Research, Causal Replay 1m.
- 30 tests aprobados en entorno original; confirmación completa en VPS pendiente.

### V1.4.0 — Independent Validation (panel)
- Forward: 1–28 diciembre 2026 UTC. Panel determinista de 40 activos; no equivale al universo completo.
- 6.852.960 velas verificadas incluyendo históricos de referencia; 208.065 observaciones forward.
- 1.239 archivos verificados por SHA-256 de 1.240 solicitados; un HTTP 404. 120 archivos históricos coincidentes con V1.3.

| Horizonte | Baseline rango | Top Flow rango | Diferencia controlada | p Holm |
|---|---:|---:|---:|---:|
| 15m | 0,895% | 1,305% | +0,475 pp | 0,0064 |
| 60m | 1,849% | 2,614% | +0,898 pp | 0,0064 |

Efecto controlado positivo en cuatro semanas; dentro del activo, 34/38 positivos a 15m y 32/38 a 60m, con cobertura de emparejamiento aproximada del 40%.

| Modelo | MAE 15m | MAE 60m |
|---|---:|---:|
| Media histórica | 0,516808 | 1,040539 |
| Precio + volatilidad | 0,356276 | 0,753319 |
| + Flow | 0,356185 | 0,755266 |
| + BTC/Breadth | 0,356943 | 0,759731 |

- Nueva página V1.4 Validation: condiciones, controles, modelos, estabilidad, inspector y auditoría.
- 10 tests nuevos aprobados; regresión V1.3: 11 aprobados, uno omitido por falta del complemento de datos.
- No se investigó rentabilidad, TP/SL ni ejecución real.
- Despliegue V1.4.0 en VPS no confirmado.

## Tarea definida tras el panel (registro histórico)
1. Recuperar código, informe y manifiestos de V1.4.0 y V1.3; congelar el protocolo y comprobar que las definiciones coinciden.
2. Ejecutar diciembre 1–28 sobre el universo congelado de 528 COIN, sin recalibrar con diciembre. Registrar cobertura, exclusiones y checksums.
3. Reportar panel original, universo completo y activos fuera del panel por separado; diciembre ya fue observado parcialmente, no presentarlo como holdout completamente nuevo.
4. Repetir controles, estabilidad, métricas incrementales, pruebas causales y auditoría. Actualizar visor y entregar resultados reproducibles.
5. Registrar conclusión y limitaciones, actualizar este archivo y recién entonces avanzar a V1.4.1.

## Archivos de referencia (biblioteca QUANT)
- QUANT_Dashboard_2.0_Market_Behavior_V1.3.zip
- QUANT_Market_Behavior_V13_Explorer_Data.zip
- QUANT_Market_Behavior_V13_Resultados.zip
- QUANT_Market_Behavior_V13_Informe.md
- QUANT_Dashboard_V13_README.md
- QUANT_Dashboard_2.0_Market_Behavior_V1.4.0.zip
- QUANT_Market_Behavior_V140_Informe.md
- QUANT_Dashboard_V140_README.md

## Entorno y despliegue
- Rama: microservices. VPS: /home/multiservices-1m. Dashboard: dashboard_v2/. Python objetivo 3.10.12.
- PM2: quant-dashboard-v2. Puerto 8502. No tocar otros servicios.
- Actualizaciones mediante archivos completos, commit/push y git pull --ff-only.
- Verificar cambios locales antes del pull; hubo un conflicto de configuración del puerto en V1.3.
- Confirmar commit, tests y endpoint /_stcore/health antes de declarar despliegue exitoso.

## Protocolo de actualización
Al cerrar cada sesión agregar fecha, versión, hipótesis, datos, método, resultados positivos y negativos, pruebas, artefactos, estado de despliegue, decisiones y próximo paso. No sustituir evidencia por planes ni marcar tareas pendientes como ejecutadas. Mantener referencias a informes completos sin copiar grandes volúmenes de datos.

## 30/12/2026 · Cierre V1.4.0 Full Universe

Se reprodujo el censo V1.3, se revalidó el panel por claves y se ejecutaron las 16 condiciones, dos horizontes y dos objetivos, con controles, bootstrap, Holm y Ridge congelados. Las 8.873.844 etiquetas históricas y los estimadores puntuales comparables coinciden. Los IC y p históricos cambian por el protocolo inferencial actualizado. El panel ya observado comparte fechas y shocks con el resto.

- Auditoría de 16.368 combinaciones. 16.332 SHA-256 verificados y 36 ausencias HTTP 404, dos de septiembre y 34 del 28 de diciembre. Sin duplicados, gaps internos ni errores pendientes. 89.537.394 minutos desde el 2 de septiembre, incluidos 21.240.000 de diciembre.
- 528 objetivo, 520 evaluables. Ocho símbolos sin operaciones disponibles en diciembre, identificados en full/instrument_audit.csv. Panel 40 y restantes 480 evaluables de 488. 1.354.577 etiquetas de 15m y 1.353.100 de 60m. El ranking y los modelos de los desgloses pertenecen al censo.
- Diferencias de rango +0,59082 y +1,14947 pp, Holm 0,0064. Cuatro semanas positivas. Dentro de activo 441/470 y 397/470 positivos con cobertura de 39,3%. La reducción relativa de MAE al añadir Flow fue 1,76% y 1,79%. El contexto empeoró MAE frente a Flow. Ningún contraste firmado superó Holm al 5% en el censo de diciembre.
- Robustez separada por instante, fases, extremos, concentración, pérdidas, presencia del 28 de diciembre y contexto. Validación de coincidencia del panel y diagnóstico cruzado de rankings y coeficientes. Se probaron las seis vistas de V1.4 y las tres cohortes, incluido el replay causal.
- Entorno de investigación Python 3.12.16. 18/18 pruebas Foundation, 11/12 V1.3 con una omitida por falta del complemento compacto histórico, 17/17 V1.4. Sintaxis comprobada para Python 3.10. No se verificó el runtime real del VPS. No hubo despliegue ni cambios en producción.
- Archivos generados en esta entrega: QUANT_Dashboard_2.0_Market_Behavior_V1.4.0_Full_Universe.zip, QUANT_Market_Behavior_V140_Full_Universe_Resultados.zip, QUANT_Market_Behavior_V140_Full_Universe_Informe.md, QUANT_Dashboard_V140_Full_Universe_README.md y los tres documentos de continuidad.
- Siguiente decisión conjunta pendiente. Evaluar si abrir V1.4.1 con un período nuevo para hipótesis adicionales. Se conserva diciembre como muestra ya observada. No hay autorización científica de estrategia, señal direccional ni rentabilidad.
