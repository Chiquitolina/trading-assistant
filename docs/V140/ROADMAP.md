# QUANT SYSTEM — Roadmap

Actualizado: 2026-12-30
Alcance inicial: Dashboard 2.0 / Market Behavior. Los demás laboratorios se conservan como referencias independientes.

## Misión
Comprender el comportamiento del mercado, validar su predictibilidad, comprobar su viabilidad económica y recién después desarrollar estrategias.

## Reglas permanentes
- Sin look-ahead: registrar el instante de disponibilidad de cada variable y decisión.
- Separar exploración, contraste, validación independiente y forward.
- Congelar hipótesis, umbrales y modelos antes de evaluar datos independientes.
- Controlar solapamiento, dependencia temporal, cobertura, sesgo de selección y comparaciones múltiples.
- Conservar resultados negativos y distinguir asociación de capacidad predictiva.
- Priorizar Market Flow como selección de oportunidades, sin asumir dirección ni entrada neta de capital.
- No optimizar TP/SL antes de la etapa económica. No modificar producción ni LUX Horizontal V2 congelada.
- Entregar archivos completos, pruebas y resultados reproducibles; despliegue mediante Git.

## Roadmap principal

| Etapa | Objetivo | Estado |
|---|---|---|
| Foundation V1 | Infraestructura y visor histórico | Desarrollado |
| V1.1 Data Foundation | Piloto histórico de 30 días | Desarrollado |
| V1.2 Market Behavior Discovery | Descubrir comportamientos | Desarrollado |
| V1.3 Conditional Behavior Analysis | Expansión a 90 días y análisis condicional e incremental | Investigación ejecutada |
| V1.4 Predictability Validation | Validar capacidad de anticipación | En curso |
| V1.5 Economic Feasibility | Evaluar recorrido aprovechable, costes, latencia y ejecución | Pendiente |
| V2 Strategy Discovery | Validar estrategias sobre comportamientos estudiados | Pendiente |
| V3 Market Tradability | Evaluar operabilidad real | Pendiente |

## V1.4 — etapas y criterios de cierre

### V1.4.0 Independent Validation — cerrada el 30/12/2026
- [x] Congelar V1.3 y ejecutar panel forward de diciembre (40 activos).
- [x] Repetir el protocolo congelado sobre los 528 activos COIN elegibles de V1.3, documentando ausencias y cobertura efectiva.
- [x] Verificar equivalencia de definiciones, rankings, modelos, controles y horizontes; reportar cualquier desviación.
- [x] Publicar resultados completos, estabilidad temporal y por símbolo, intervalos y ajuste por multiplicidad.
- [x] Auditar causalidad, reproducibilidad y pruebas; actualizar visor.
Cierre: ejecución y auditoría completas, independientemente de que el resultado sea positivo o negativo. El panel ya observado no es una nueva muestra virgen.

**Cierre científico.** 528 símbolos auditados, 520 evaluables, ocho inactivos. La asociación con rango se fortalece y la reducción incremental de MAE alcanza 1,76% y 1,79%. Dirección sin confirmar. El despliegue sigue pendiente y se gestiona por separado.

### V1.4.1 Opportunity Predictability — pendiente de decisión
Estudiar Flow absoluto/relativo, aceleración, persistencia, cambios de ranking, compresión y volatilidad previa en 5m/15m/30m/1h/4h. Distinguir detección tardía de anticipación real. Comparar contra baselines de precio y volatilidad, con latencia y validación temporal independiente.

### V1.4.2 Directional Predictability
Evaluar expansión alcista, bajista y bidireccional; estructura, presión agresora, impulso, agotamiento, BTC y eventualmente OI. Medir calibración y mejora incremental fuera de muestra.

### V1.4.3 Path Predictability
Evaluar continuación directa, pullback, reversión, expansión fallida, compresión y secuencia de extremos. Definir etiquetas causales para las variables de entrada y etiquetas futuras exclusivamente como objetivos.

### V1.4.4 Predictability Explorer
Integrar Opportunity, Direction, Path y Validation Center, con filtros, resultados históricos, replay causal y auditoría de modelos y datos.

## Etapas posteriores
V1.5: evaluar excursiones, costes, comisiones, slippage, frecuencia y ejecución sin confundir rango con beneficio realizable.
V2: recuperar LUX V2, LRL, RSI Exhaustion, P02, Moving Average Distance y Order Flow como candidatos independientes; no asumir ventajas previas.
V3: evaluar liquidez, capacidad, calidad de ejecución y robustez operativa.

## Gestión del roadmap
Cambiar prioridades o criterios mediante decisión explícita y registrar el motivo en PROGRESS.md. No declarar una etapa completada por el solo hecho de entregar código. No exigir resultados positivos como condición de cierre científico.
