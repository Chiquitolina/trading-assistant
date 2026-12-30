# Auditoría de comparabilidad V1.3 y V1.4.0

## Población congelada

Desde dashboard_v2 ejecutar `python -m v14.census`. El script cruza los instrumentos con etiquetas de V1.3 (`eligible_symbols` del resumen completo) con el tipo histórico registrado en `coverage.csv`. Contrasta el resultado con la lista COIN del mismo estudio y, después, con la lista V1.4. Es una reconstrucción a partir de registros publicados, sin volver a inferir elegibilidad desde todos los minutos crudos.

Se recuperan 528 símbolos distintos, 40 en el panel y 488 fuera. 526 tienen tres archivos mensuales verificados en V1.3 y dos tienen dos. El panel reproduce BTC más los primeros 39 hashes SHA-256 de «MBP14:» seguido del símbolo, en orden ascendente. El fallback reproduce los primeros 20 del panel. La cobertura histórica no acredita disponibilidad en diciembre. El CSV canónico tiene SHA-256 `6635d5cae7d352ced393c93b94ca8cb63290c5cf8f9e47fef9f0096493056692`.

## Comparación del código congelado

| Elemento | Comportamiento y alcance |
|---|---|
| Fechas UTC | Exploración [2 sep, 17 oct), contraste [17 oct, 1 dic), forward [1 dic, 29 dic). Historia desde el 2 sep. La referencia a las 00:00 del 1 dic pertenece al forward. Se permiten etiquetas cuyo final coincide con el corte. |
| Features y etiquetas | Ambas versiones llaman al motor V1.3. Intervalos contiguos de un minuto. Referencia al cierre, cada 15 minutos, con trades en la última vela y features finitas. Las etiquetas usan solo las siguientes 15/60 velas y el cierre de referencia. Firmado = retorno futuro por signo del retorno previo de 15m. |
| Ranking y contexto | Volumen quote negociado en 60m, percentil ascendente con promedio de empates y quintil >0,8. Top10 ordenado por volumen descendente y símbolo ascendente. Breadth = fracción con retorno 60m positivo. Entrada y persistencia exigen continuidad. Se calcula antes del cruce con etiquetas, sobre símbolos observables en ese instante. |
| Universo del ranking | El motor completo V1.3 usa todos los snapshots por tipo, incluso si un símbolo nunca aportó etiquetas. V1.4 full restringe primero a los 528 COIN históricamente etiquetados. La paridad numérica histórica requiere medir si los símbolos excluidos aportaban snapshots. El ranking del panel usa únicamente sus 40 símbolos. Para desglosar el censo por pertenencia al panel se debe conservar el ranking del censo y distinguirlo de la réplica original del panel. |
| Condiciones y controles | Las 16 condiciones usan los mismos umbrales. Se empareja por día UTC y bins de vol15 y abs(ret15) con cortes 0,2 y 0,5, extremo inferior inclusivo. Control = no tratado del mismo estrato. Se pondera por tratados emparejados. Baseline descriptivo incluye tratados. V1.4 añade estabilidad semanal y por símbolo, cobertura y promedio por activo. |
| Inferencia | Bloques circulares de 3 días, semilla 130719. V1.3 usa 1.000 réplicas y Holm sobre pruebas estimables. V1.4 usa 20.000 y Holm por split sobre 64 contrastes previstos, imputando 1 para el ajuste a los no estimables. Intervalos descriptivos y p de signo aproximados. Cambian resolución y multiplicidad. |
| Modelos | Ridge con penalización 100, mismas 5/11/14 features en los niveles anidados. Misma población completa por horizonte en cada nivel, con BTC y dispersión disponibles. Medias y desvíos sólo de exploración. Evaluación de MAE y R² relativo a la media de entrenamiento. El modelo +Flow incorpora varias variables de actividad y presión. Los coeficientes publicados del panel corresponden al entrenamiento del panel. No se conservaron coeficientes originales del censo V1.3 para cotejo directo. |
| Salidas | V1.4 retiene rango, retorno, retorno firmado y proporciones de continuación/reversión. Su tabla condicional omite las excursiones up_pct y down_pct que V1.3 publicaba. |

## Causalidad y selección

El motor fecha la disponibilidad al cierre ideal del minuto. El cálculo causal de features y contexto evita elegir pares conociendo sus etiquetas futuras. Sin embargo, la población usada para evaluar depende de disponer del camino futuro completo. Además, `build_symbol` descarta segmentos enteros de menos de 316 velas. Un segmento de 300 velas puede contener historia válida de 255 minutos y una etiqueta de 15 minutos completa. Su exclusión depende de la duración final del segmento y supera la continuidad estrictamente necesaria para ese horizonte. Esta regla se conserva para reproducir el protocolo. La magnitud de su efecto requiere comparar segmentos y snapshots descartados.

El motor congela los activos antes de diciembre, con clasificación del snapshot archivístico y elegibilidad determinada a lo largo de septiembre–noviembre. Aunque la lista era conocida al inicio del forward, su selección retrospectiva puede cambiar la composición del entrenamiento histórico. Excluye altas posteriores. Delistings, huecos y baja actividad pueden reducir de forma selectiva cobertura y etiquetas. Diciembre incluye el panel ya examinado. El resto comparte las mismas fechas y shocks del mercado.

Los intervalos de 60 minutos se solapan entre referencias y los activos comparten timestamps. El remuestreo conjunto de días preserva esa dependencia dentro del bloque, pero 28 días aportan pocos bloques y no cubren todos los regímenes. El emparejamiento por bins conserva posibles diferencias de volatilidad, sesión, liquidez y spread dentro del estrato. El ajuste intraactivo depende de disponer de tratados y controles en un mismo estrato. Una diferencia positiva de rango describe asociación. Su interpretación como mejora predictiva necesita contrastes de pérdidas, y el estudio no estima latencia real, dirección operable ni beneficio.

## Trazabilidad

Motor histórico SHA-256 `57edca57b8b65ee9c5fbd265956332ea9045c6feb536b4d9726e86b5c164eb18`. Protocolo V1.4 SHA-256 `ed0cf3c1180db9104bf1c9d23b3703ba1501f990e807bfbb07f1ad34b44728bb`. Los hashes identifican el contenido local. La fecha de preregistro procede del informe y no constituye un sellado temporal independiente. La comparación metodológica usa v13/engine.py, v13/full_engine.py, v13/research.py, v13/store.py y v14/validate.py. El alcance de esta auditoría es censal y metodológico.

## Verificación sobre los minutos reconstruidos

Las 528 series presentan un solo tramo continuo por símbolo dentro de las fechas efectivamente disponibles. Ningún tramo tiene de 270 a 315 minutos. Por tanto el filtro de longitud no descarta referencias adicionales en esta ejecución. El cierre de las series sí reduce las etiquetas disponibles. La tabla instrument_audit.csv distingue esos recuentos y los minutos sin trades. La sensibilidad availability_sensitivity.csv conserva los rankings y excluye del cálculo de diferencias el 28 de diciembre, día con 34 ZIP no disponibles.
