# QUANT SYSTEM — CONCLUSIONS

**Actualizado:** 2026-12-30  
**Alcance:** Dashboard 2.0 / Market Behavior hasta V1.4.0 (censo auditado).  
**Estado:** investigación; no constituye una estrategia validada.

## 1. Propósito y reglas

Este documento conserva conocimiento acumulativo, no tareas ni un diario de ejecución. ROADMAP.md define objetivos; PROGRESS.md registra ejecuciones y pendientes. Cada conclusión debe identificar versión, universo, período, evidencia, limitaciones y próxima prueba. No borrar resultados negativos; registrar revisiones explícitas. Prohibido look-ahead. Separar asociación, predicción incremental y viabilidad económica. No modificar versiones congeladas.

## 2. Evidencia disponible

- V1.3: 2 septiembre–30 noviembre 2026 UTC; 113.504.657 velas 1m, 778 instrumentos elegibles, 528 criptomonedas; 8.873.844 observaciones COIN. Exploración 2 septiembre–16 octubre; contraste 17 octubre–30 noviembre. Noviembre ya había sido explorado.
- V1.4.0: panel determinista de 40 activos; forward 1–28 diciembre UTC, 208.065 observaciones forward; 6.852.960 velas verificadas incluyendo históricos de referencia. Umbrales y modelos sin reajuste en diciembre. Universo completo pendiente.

## 3. Registro histórico previo al cierre del censo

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

## 4. Decisiones al finalizar el panel

- Mantener Flow como candidato a selección de activos, no como señal de entrada validada.
- Congelar V1.3 y protocolo V1.4.0; conservar resultados negativos.
- Completar validación del universo de 528 criptomonedas elegibles originalmente, auditando disponibilidad, cambios de composición y ranking transversal, antes de introducir nuevas variables.
- Conservar LUX Horizontal V2, RSI/P02, LRL y otros laboratorios como referencias independientes; su integración futura requiere pruebas propias.
- Separar resultados de investigación, tests técnicos y despliegue efectivo.

## 5. Preguntas planteadas tras el panel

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

## 8. Revisión vigente · V1.4.0 Full Universe · 30/12/2026

Esta revisión conserva los identificadores y reemplaza el estado previo para las decisiones actuales. Se auditaron los 528 símbolos fijados antes del forward del 1–28 de diciembre UTC. Aportaron etiquetas 520, con ocho inactivos. El panel original de 40 ya se había observado. Fuera del panel aportaron datos 480 de 488. El censo suma 2.707.677 etiquetas solapadas en parte. La inferencia remuestrea días completos, no filas independientes.

| ID | Clasificación | Evidencia y alcance |
|---|---|---|
| C01 | Fortalecida | Rango medio base → quintil 0,8812% → 1,4259% y 1,8201% → 2,8672%. Δ controlado +0,5908 y +1,1495 pp con IC 95% [0,5396, 0,6371] y [1,0491, 1,2391]. Holm 0,0064 en ambos. Cuatro semanas positivas. Dentro del activo el efecto a 60m se reduce a +0,5455 pp y el matching cubre 39,3%. |
| C02 | Debilitada | Se debilita la hipótesis de aporte prácticamente nulo del panel. El grupo Flow reduce MAE de 0,352081 a 0,345871 y de 0,739656 a 0,726415. La mejora relativa es modesta, 1,76% y 1,79%. Los IC descriptivos de Δ MAE excluyen cero. Mejoran 428 y 415 de 520 símbolos. En los restantes la mejora es 1,91% y 1,94%. Falta confirmar en fechas nuevas. |
| C03 | Inconclusa | El delta firmado del quintil es +0,00329 y −0,00162 pp, Holm 1. Ninguna condición firmada supera Holm al 5% en el forward del censo. R² negativo. El indicio de reversión intraactivo depende de una submuestra emparejable y requiere validación propia. |
| C04 | Confirmada | En estas especificaciones, BTC y breadth no mejoran el MAE frente a Flow. El MAE aumenta a 0,346169 y 0,732698. El R² de rango sube ligeramente a 15m y cae a 60m. No se concluye inutilidad general. |
| C05 | Inconclusa | Rango posterior e información incremental no demuestran detección antes del inicio de la expansión. No se ejecutó V1.4.1. |
| C06 | Inconclusa | No se estudiaron trayectoria operable, latencia, costes ni rentabilidad. Se mantiene la separación entre investigación de comportamiento y estrategia. |

La evidencia de C01 sobrevive al recorte del 1% superior y al control simultáneo. C02 depende de la composición transversal incluso aplicando los mismos modelos y ranking. La amplitud de generalización temporal sigue limitada a 28 días. Se cierra V1.4.0 y se conserva la decisión conjunta sobre la etapa siguiente. Referencia vigente en QUANT_Market_Behavior_V140_Full_Universe_Informe.md y tablas de resultados adjuntas.
