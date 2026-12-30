# QUANT SYSTEM — CONCLUSIONS

**Actualizado:** 2026-12-30  
**Alcance:** Dashboard 2.0 / Market Behavior hasta V1.4.0 (panel independiente).  
**Estado:** investigación; no constituye una estrategia validada.

## 1. Propósito y reglas

Este documento conserva conocimiento acumulativo, no tareas ni un diario de ejecución. ROADMAP.md define objetivos; PROGRESS.md registra ejecuciones y pendientes. Cada conclusión debe identificar versión, universo, período, evidencia, limitaciones y próxima prueba. No borrar resultados negativos; registrar revisiones explícitas. Prohibido look-ahead. Separar asociación, predicción incremental y viabilidad económica. No modificar versiones congeladas.

## 2. Evidencia disponible

- V1.3: 2 septiembre–30 noviembre 2026 UTC; 113.504.657 velas 1m, 778 instrumentos elegibles, 528 criptomonedas; 8.873.844 observaciones COIN. Exploración 2 septiembre–16 octubre; contraste 17 octubre–30 noviembre. Noviembre ya había sido explorado.
- V1.4.0: panel determinista de 40 activos; forward 1–28 diciembre UTC, 208.065 observaciones forward; 6.852.960 velas verificadas incluyendo históricos de referencia. Umbrales y modelos sin reajuste en diciembre. Universo completo pendiente.

## 3. Registro de conclusiones

### C01 — Flow elevado y rango posterior
**Estado: evidencia favorable reproducida en panel independiente.**

| Período | Horizonte | Baseline | Top quintil Flow | Incremento relativo |
|---|---|---:|---:|---:|
| V1.3 exploración | 15m | 0,8194% | 1,3414% | 63,7% |
| V1.3 contraste | 15m | 0,8098% | 1,3217% | 63,2% |
| V1.4.0 diciembre | 15m | 0,895% | 1,305% | 45,8% |
| V1.4.0 diciembre | 60m | 1,849% | 2,614% | 41,4% |

En diciembre, diferencias controladas por volatilidad y retorno previo: +0,475 pp (15m), +0,898 pp (60m); p ajustado Holm 0,0064 en ambos horizontes. Cuatro semanas positivas en ambos horizontes. Comparación intraactivo: 34/38 y 32/38 positivos respectivamente, con cobertura de emparejamiento cercana al 40%. V1.3 no superó su corrección múltiple. No inferir causalidad ni generalizar el panel a 528 activos. Flow mide volumen monetario negociado, no entrada neta de capital. El ranking del panel puede diferir del ranking del universo completo.

### C02 — Aporte predictivo incremental limitado
**Estado: evidencia débil/no robusta.**

MAE del rango futuro en diciembre (menor es mejor):

| Modelo | 15m | 60m |
|---|---:|---:|
| Media histórica | 0,516808 | 1,040539 |
| Precio + volatilidad | 0,356276 | 0,753319 |
| + Flow | 0,356185 | 0,755266 |
| + BTC/Breadth | 0,356943 | 0,759731 |

V1.3: mejora incremental Flow de 0,68% a 15m y 0,87% a 60m. Diciembre: prácticamente nula a 15m y deterioro a 60m. Precio y volatilidad son el baseline principal. Una asociación descriptiva fuerte no implica una mejora predictiva incremental fuerte.

### C03 — Dirección futura
**Estado: no demostrada.** No se ha establecido que Flow anticipe retornos con signo, continuación o reversión. No usar el hallazgo C01 como señal LONG/SHORT.

### C04 — BTC Regime y Market Breadth
**Estado: mejora incremental no demostrada bajo las especificaciones evaluadas.** No implica inutilidad universal ni justifica eliminar estos módulos. Evaluar otras definiciones únicamente con protocolo independiente.

### C05 — Anticipación frente a detección contemporánea
**Estado: pendiente.** Mayor rango posterior no demuestra detección antes del comienzo de la expansión. Investigar aceleración, persistencia, Flow relativo, cambio de ranking, compresión y latencia en V1.4.1, después de cerrar V1.4.0.

### C06 — Trayectoria y viabilidad económica
**Estado: no investigadas suficientemente.** Rango no equivale a recorrido capturable. Dirección y secuencia de extremos pendientes (V1.4.2–3); costes, slippage, ejecución y rentabilidad corresponden a V1.5/V2. No optimizar TP/SL en la etapa actual.

## 4. Decisiones vigentes

- Mantener Flow como candidato a selección de activos, no como señal de entrada validada.
- Congelar V1.3 y protocolo V1.4.0; conservar resultados negativos.
- Completar validación del universo de 528 criptomonedas elegibles originalmente, auditando disponibilidad, cambios de composición y ranking transversal, antes de introducir nuevas variables.
- Conservar LUX Horizontal V2, RSI/P02, LRL y otros laboratorios como referencias independientes; su integración futura requiere pruebas propias.
- Separar resultados de investigación, tests técnicos y despliegue efectivo.

## 5. Próximas preguntas

1. ¿Se reproduce C01 en el universo completo sin reajustes?
2. ¿Persiste C02 con controles temporales, dependencia transversal y solapamiento adecuados?
3. ¿Podemos detectar expansión antes de que comience?
4. ¿Podemos anticipar dirección y trayectoria con valor incremental?
5. ¿Existe recorrido económicamente capturable después de costes?

## 6. Referencias y trazabilidad

- QUANT_Market_Behavior_V13_Informe.md
- QUANT_Market_Behavior_V140_Informe.md
- QUANT_Dashboard_V140_README.md
- ROADMAP.md y PROGRESS.md

Este registro se construyó a partir de los resultados comunicados en la investigación anterior; no se recalcularon métricas ni se verificaron nuevamente los archivos originales en esta actualización documental. Los tests y el despliegue del VPS no constituyen evidencia de ventaja estadística.

## 7. Plantilla para futuras conclusiones

- ID y título:
- Versión / fecha:
- Hipótesis y definición causal de variables:
- Universo / período / tamaño de muestra:
- Baseline / controles / métricas / incertidumbre:
- Estado: reproducida, preliminar, no demostrada, contradicha o pendiente.
- Limitaciones y alcance:
- Artefactos reproducibles:
- Decisión y próxima prueba:
