# Market Behavior V1.3 — piloto 90 días (resultado ejecutado)
Período 2026-09-02 a 2026-11-30 UTC. Protocolo V1.3 en PROTOCOL.md, corregida únicamente la convención técnica de día estadístico. Exploración = 45 días (2-sep a 16-oct), contraste temporal = 45 días (17-oct a 30-nov). Noviembre fue estudiado previamente y no constituye holdout virgen.

## Datos
Inventario del snapshot archivístico: 935 candidatos USDT; 906 tienen un ZIP al menos, 2.667 listados, 138 ausentes entre 2.805 combinaciones símbolo/mes. Listado no equivale a checksum o elegibilidad. 20 COIN predeterminados por hash (incluye BTC), 60/60 archivos mensuales verificados; 2.592.000 velas retenidas; OXTUSDT no tiene referencias elegibles con las reglas de features completas; 19 activos elegibles. 162.338 snapshots y 324.526 observaciones (dos horizontes, no trades). Raw de 1m incluido para ese panel. Referencias al cierre cada 15m. Condiciones y modelos sobre exactamente las mismas fechas, sin buscar hiperparámetros.

## Hallazgos descriptivos
| H 15m | Explora: rango medio | Contraste: rango medio | Contraste: retorno firmado |
|---|---:|---:|---:|
| Baseline | 0,8005% | 0,8425% | +0,00036% |
| Quintil superior quote60 | 1,1347% | 1,2761% | +0,00470% |
| RVOL >=2 | 1,1756% | 1,2823% | -0,02595% |
| ER >=0,6 | 0,9920% | 1,0285% | +0,00660% |
| Aceleración quote60 >=1,5 | 1,1822% | 1,2071% | -0,01506% |

- El quintil superior conserva rango mayor en ambos períodos. Contra controles por día, vol15 y |ret15|: diferencia de rango 15m +0,4096 pp [0,2401;0,5946] exploración y +0,5326 pp [0,3611;0,6978] contraste. Holm exploratorio 0,1119 en contraste (familia de 64 pruebas). No supera 5% corregido. Retorno firmado +0,0041 pp [-0,0121;0,0197] en contraste, sin ventaja direccional demostrada.
- 60m: diferencia rango +1,0425 pp [0,6889;1,4003] en contraste; firmado +0,0034 pp [-0,0249;0,0332]. Control de volatilidad y momentum grueso no elimina todos los confusores (identidad de activo, tamaño, spread, sesión). Top10 en panel de 19 no equivale a Top10 de Binance.
- Aceleración y RVOL no deben confundirse con rango adicional luego del control. Eficiencia previa no confirma reversión estable. No se seleccionan parámetros por resultado.

## Información incremental
MAE en contraste, unidades porcentuales, mismas filas (81.538 a 15m; 81.481 a 60m).

| Horizonte/objetivo | Media train | Precio+vol | +Flow | +Breadth/BTC |
|---|---:|---:|---:|---:|
| 15m rango | .52647 | .32905 | .33693 | .33724 |
| 15m firmado | .39320 | .39413 | .39812 | .39826 |
| 60m rango | 1.06318 | .69550 | .70162 | .70275 |
| 60m firmado | .79983 | .80044 | .80209 | .80217 |

El rango es más predecible que el retorno firmado en esta prueba. Flow no mejora el modelo lineal de precio+vol en MAE, tampoco contexto adicional; no implica que toda información de Flow carezca de valor. El R² fuera del tramo de ajuste para rango 15m: 0,5738 vs 0,5604 con Flow; firmado 15m cerca de cero o negativo. No confundir predictibilidad de magnitud con posibilidad de operar rentable. La señal prioritaria a estudiar en universo completo es actividad/rango residual, no dirección automática.

## Validación
Bootstrap circular de 3 días, 1.000 réplicas, familia de 64 pruebas por split (16 condiciones × 2 horizontes × 2 resultados). P bootstrap aproximado, no test confirmatorio; resolución finita 2/1001. No se optimizó ninguna estrategia ni TP/SL. No usar resultados como filtro en vivo. Comparación SQL/Pandas y ridge streaming/sklearn en datos reales del piloto: paridad verificada. Tests Foundation y V1.3 en carpeta results.
