# QUANT SYSTEM — Progress

Última actualización: 2026-12-30
Etapa actual: V1.4.0 Independent Validation — panel ejecutado; universo completo pendiente.
Fuente: resultados y entregas reportados en las conversaciones del proyecto. Esta actualización documental no reejecuta los experimentos.

## Resumen ejecutivo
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

## Próxima tarea exacta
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
