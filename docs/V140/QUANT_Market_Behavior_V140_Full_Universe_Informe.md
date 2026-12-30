# QUANT Market Behavior V1.4.0 · Validación del universo completo

**30 de diciembre de 2026 · Cierre científico con 528 símbolos auditados y 520 evaluables.**

## Decisión

Market Flow elevado identifica activos con más rango posterior. En el censo de diciembre, el rango medio fue 61,8% mayor que la media general a 15 minutos y 57,5% mayor a 60 minutos. Después de comparar observaciones similares por día, volatilidad y retorno anterior, las diferencias fueron +0,591 y +1,149 puntos porcentuales. La asociación se mantiene en los activos fuera del panel y en las cuatro semanas.

La conclusión que cambia es el valor incremental. El modelo ampliado redujo el error absoluto medio del rango **1,76% a 15 minutos y 1,79% a 60 minutos** frente a precio y volatilidad. Es una mejora modesta en esta muestra. En el panel de 40 la contribución había sido prácticamente nula o negativa. El resultado corresponde a las seis variables agregadas en conjunto. No determina si es posible detectar la expansión antes de que empiece.

No se demostró dirección. Ninguna de las 32 comparaciones de retorno firmado del censo forward superó Holm al 5%. Los tres modelos de retorno firmado tuvieron R² negativo frente a la media de entrenamiento. En el subgrupo emparejable dentro del mismo activo aparece una diferencia firmada negativa de −0,083 y −0,219 pp. Ese subconjunto cubre sólo el 39,3% de los tratados y es un control adicional sin corrección confirmatoria propia. No habilita una señal de reversión.

El contexto BTC y breadth empeoró el MAE al agregarse a Flow en ambos horizontes. El R² de rango a 15 minutos aumentó ligeramente de 0,44702 a 0,44737 y a 60 minutos bajó de 0,37039 a 0,36832. El indicador de error importa al valorar el aporte. No se estimaron ejecución, recorrido capturable, costes ni rentabilidad. La etapa siguiente queda pendiente de decisión.

## Por qué difiere el panel

Descompuse los cambios sobre las mismas 208.065 etiquetas del panel. Coinciden las claves, características individuales y objetivos. Con el ranking del censo, 699 observaciones de 15 minutos salieron del quintil y 2.122 entraron. La diferencia controlada de rango en esos mismos 40 símbolos pasa de +0,475 a +0,488 pp. A 60 minutos pasa de +0,898 a +0,922 pp. Ambos cambios son menores que la diferencia con el resto de los activos.

Como diagnóstico adicional crucé las dos versiones del ranking y los dos entrenamientos ya congelados. Incluso con ranking y coeficientes del censo, el MAE mejora en los 40 apenas 0,04% y 0,08%. En los 480 restantes mejora 1,91% y 1,94%. Esto apunta a la composición de los activos evaluados como explicación principal. En el panel con modelos del censo mejoran 33/40 y 32/40 símbolos, pero unos pocos deterioros grandes compensan esas ganancias. Por ejemplo, el MAE de BTCUSDT aumenta 0,213 y 0,409 pp y el de PAXGUSDT aumenta 0,092 y 0,209 pp. Se mantuvieron todos los símbolos.

## Reproducción histórica

Se recuperaron las 8.873.844 etiquetas COIN. Las 408 celdas condicionales comunes, los 128 deltas emparejados y las 60 celdas comparables de modelos coincidieron con V1.3 dentro de tolerancia relativa 10⁻⁹ y absoluta 10⁻¹⁰, incluidos los valores conjuntamente no estimables. No se preservaron los coeficientes históricos originales. Se cotejaron métricas, no identidad de coeficientes. Los intervalos y valores p cambian de acuerdo con el protocolo V1.4. El Holm histórico publicado para rango del quintil fue 0,111888. Las filas «Histórico replicado» aplican el método posterior a esas mismas fechas de contraste.

## Resultados comparados

La referencia histórica ocupa las primeras filas. Las demás filas usan el 1–28 de diciembre. Los resultados del censo incluyen al panel. Aumento y mejora se expresan en términos relativos. El Δ compara tratados con sus controles y puede diferir de la resta entre Top y Base.
### Rango posterior y comparación emparejada

| Población | Min | N | Base % | Top % | Aumento % | Δ pp | IC inf. | IC sup. | Holm |
|---|---|---|---|---|---|---|---|---|---|
| Histórico replicado | 15 | 2215300 | 0,80977 | 1,32169 | 63,21750 | 0,54490 | 0,51629 | 0,57636 | 0,00640 |
| Histórico replicado | 60 | 2213745 | 1,67596 | 2,68166 | 60,00778 | 1,08790 | 1,02576 | 1,15693 | 0,00640 |
| Panel original | 15 | 104088 | 0,89474 | 1,30521 | 45,87583 | 0,47537 | 0,38272 | 0,58308 | 0,00640 |
| Panel original | 60 | 103977 | 1,84899 | 2,61364 | 41,35504 | 0,89807 | 0,69710 | 1,13421 | 0,00640 |
| Panel en censo | 15 | 104088 | 0,89474 | 1,31803 | 47,30783 | 0,48750 | 0,39457 | 0,59232 | 0,00640 |
| Panel en censo | 60 | 103977 | 1,84899 | 2,63738 | 42,63938 | 0,92164 | 0,72005 | 1,15294 | 0,00640 |
| Restantes | 15 | 1250489 | 0,88006 | 1,43580 | 63,14870 | 0,59953 | 0,54681 | 0,64774 | 0,00640 |
| Restantes | 60 | 1249123 | 1,81774 | 2,88830 | 58,89492 | 1,16865 | 1,06575 | 1,26268 | 0,00640 |
| Censo | 15 | 1354577 | 0,88119 | 1,42590 | 61,81608 | 0,59082 | 0,53964 | 0,63706 | 0,00640 |
| Censo | 60 | 1353100 | 1,82014 | 2,86720 | 57,52619 | 1,14947 | 1,04911 | 1,23906 | 0,00640 |

### Estabilidad intraactivo y semanal

| Población | Min | Δ intra | Media por activo | Cobertura % | Positivos | S1 | S2 | S3 | S4 |
|---|---|---|---|---|---|---|---|---|---|
| Panel original | 15 | 0,44376 | 0,71757 | 40,09423 | 34/38 | 0,65941 | 0,37896 | 0,50389 | 0,35863 |
| Panel original | 60 | 0,71391 | 0,95778 | 40,09059 | 32/38 | 1,27525 | 0,68087 | 0,97399 | 0,66001 |
| Panel en censo | 15 | 0,44825 | 0,71589 | 32,84339 | 33/37 | 0,66682 | 0,38785 | 0,52640 | 0,36764 |
| Panel en censo | 60 | 0,64099 | 0,96228 | 32,84000 | 31/37 | 1,28131 | 0,71613 | 1,01199 | 0,67405 |
| Restantes | 15 | 0,47754 | 0,63300 | 39,86790 | 408/433 | 0,63699 | 0,69201 | 0,55774 | 0,50904 |
| Restantes | 60 | 0,53830 | 0,75698 | 39,86655 | 366/433 | 1,22469 | 1,36468 | 1,08174 | 0,99870 |
| Censo | 15 | 0,47548 | 0,63953 | 39,27732 | 441/470 | 0,64131 | 0,66597 | 0,55502 | 0,49783 |
| Censo | 60 | 0,54552 | 0,77314 | 39,27573 | 397/470 | 1,23277 | 1,30943 | 1,07606 | 0,97304 |

Los cuatro cortes semanales de diciembre son 1–7, 8–14, 15–21 y 22–28 UTC. Las semanas usan el emparejamiento principal. La media por activo asigna el mismo peso a cada símbolo emparejable.

### MAE del rango en puntos porcentuales

| Población | Min | Media | Precio y vol. | + Flow | + Contexto | Mejora Flow % |
|---|---|---|---|---|---|---|
| Histórico replicado | 15 | 0,46845 | 0,31620 | 0,31404 | 0,31471 | 0,68323 |
| Histórico replicado | 60 | 0,94511 | 0,66726 | 0,66146 | 0,66373 | 0,86894 |
| Panel original | 15 | 0,51681 | 0,35628 | 0,35619 | 0,35694 | 0,02546 |
| Panel original | 60 | 1,04054 | 0,75332 | 0,75527 | 0,75973 | -0,25847 |
| Panel en censo | 15 | 0,52266 | 0,35768 | 0,35754 | 0,35774 | 0,04052 |
| Panel en censo | 60 | 1,05287 | 0,75747 | 0,75685 | 0,76306 | 0,08084 |
| Restantes | 15 | 0,49897 | 0,35161 | 0,34490 | 0,34521 | 1,90952 |
| Restantes | 60 | 1,00647 | 0,73817 | 0,72388 | 0,73017 | 1,93615 |
| Censo | 15 | 0,50079 | 0,35208 | 0,34587 | 0,34617 | 1,76361 |
| Censo | 60 | 1,01004 | 0,73966 | 0,72641 | 0,73270 | 1,79015 |

### Retorno futuro firmado según el impulso previo

| Población | Min | Top % | Δ pp | IC inf. | IC sup. | Holm |
|---|---|---|---|---|---|---|
| Histórico replicado | 15 | -0,00104 | 0,00678 | 0,00103 | 0,01241 | 0,83196 |
| Histórico replicado | 60 | -0,00559 | 0,00043 | -0,01093 | 0,01080 | 1,00000 |
| Panel original | 15 | -0,00811 | -0,00718 | -0,01880 | 0,00517 | 1,00000 |
| Panel original | 60 | 0,01672 | 0,00218 | -0,03077 | 0,04021 | 1,00000 |
| Panel en censo | 15 | -0,00708 | -0,00677 | -0,02146 | 0,00965 | 1,00000 |
| Panel en censo | 60 | 0,01662 | 0,00318 | -0,03434 | 0,04858 | 1,00000 |
| Restantes | 15 | -0,00430 | 0,00402 | -0,00146 | 0,00946 | 1,00000 |
| Restantes | 60 | 0,00779 | -0,00207 | -0,01609 | 0,01176 | 1,00000 |
| Censo | 15 | -0,00453 | 0,00329 | -0,00211 | 0,00866 | 1,00000 |
| Censo | 60 | 0,00853 | -0,00162 | -0,01553 | 0,01181 | 1,00000 |

### Las 16 condiciones en el censo de diciembre

| Condición | Rango 15 | Holm | Firmado 15 | Holm | Rango 60 | Holm | Firmado 60 | Holm |
|---|---|---|---|---|---|---|---|---|
| ER alta | 0,01081 | 1,00000 | -0,01361 | 1,00000 | -0,08430 | 0,00640 | 0,00995 | 1,00000 |
| ER baja | 0,16439 | 0,00640 | 0,00919 | 1,00000 | 0,33280 | 0,00640 | 0,00567 | 1,00000 |
| RVOL >=2 | 0,12906 | 0,82736 | 0,00690 | 1,00000 | 0,01438 | 1,00000 | -0,00503 | 1,00000 |
| Flow quintil superior | 0,59082 | 0,00640 | 0,00329 | 1,00000 | 1,14947 | 0,00640 | -0,00162 | 1,00000 |
| Flow Top10 | 1,29801 | 0,00640 | 0,00662 | 1,00000 | 2,53163 | 0,00640 | 0,00761 | 1,00000 |
| Entrada Top10 | 1,84647 | 0,00640 | -0,10105 | 1,00000 | 3,42510 | 0,00640 | 0,13877 | 1,00000 |
| Persistencia Top10 4 | 1,17449 | 0,00640 | 0,01151 | 1,00000 | 2,31790 | 0,00640 | 0,00312 | 1,00000 |
| Taker comprador | -0,12945 | 0,00640 | -0,00116 | 1,00000 | -0,27184 | 0,00640 | -0,00698 | 1,00000 |
| Taker vendedor | -0,13575 | 0,00640 | 0,00851 | 1,00000 | -0,26434 | 0,00640 | 0,01948 | 1,00000 |
| Aceleración quote60 | 0,06386 | 1,00000 | 0,01998 | 1,00000 | -0,18585 | 1,00000 | -0,01738 | 1,00000 |
| Vol alta | s/c | s/c | s/c | s/c | s/c | s/c | s/c | s/c |
| Vol baja | s/c | s/c | s/c | s/c | s/c | s/c | s/c | s/c |
| Breadth alta | -0,07449 | 0,00640 | -0,01068 | 1,00000 | -0,17721 | 0,00640 | -0,04899 | 1,00000 |
| Breadth baja | 0,07129 | 1,00000 | 0,00697 | 1,00000 | 0,11614 | 1,00000 | 0,04504 | 1,00000 |
| BTC alineado | -0,03323 | 1,00000 | 0,02734 | 1,00000 | -0,10898 | 0,00640 | 0,09694 | 0,32118 |
| BTC opuesto | 0,03201 | 0,27899 | -0,02342 | 1,00000 | 0,09373 | 0,00640 | -0,09123 | 0,33968 |

Las diferencias se expresan en puntos porcentuales. s/c indica falta de controles dentro de los estratos. Vol alta y baja están determinadas por los propios cortes de volatilidad. Esos contrastes no son estimables.

## Qué universo se evaluó

Reproduje la lista mediante los símbolos con etiquetas de V1.3 y el tipo COIN registrado entonces. Coinciden los 528 nombres y el panel determinista BTC más los primeros 39 hashes del protocolo. Los restantes son los otros 488. El análisis principal recalcula el percentil cada 15 minutos en el censo observable. Desglosé luego las observaciones por pertenencia al panel. Esta decisión conserva la definición de mercado y los coeficientes al comparar grupos. El panel original mantiene su propio ranking y entrenamiento. No corresponde promediar los deltas de los grupos porque cambia el conjunto de controles.

| Cobertura | Resultado |
|---|---:|
| Instrumentos objetivo, evaluables y excluidos en diciembre | 528 / 520 / 8 |
| Panel y restantes evaluables | 40 / 480 |
| ZIP mensuales verificados / ausentes | 1.582 / 2 |
| ZIP diarios verificados / ausentes | 14.750 / 34 |
| Velas mensuales incluyendo el 1 de septiembre | 69.051.369 |
| Velas de diciembre / sin trades | 21.240.000 / 740.715 |
| Minutos totales desde el 2 de septiembre | 89.537.394 |
| Snapshots observables de diciembre | 1.354.610 |
| Etiquetas de 15 y 60 minutos | 1.354.577 / 1.353.100 |
| Activos observables por instante con etiquetas | 444 a 520 |

Los ocho símbolos sin trades en los minutos disponibles de diciembre fueron 1000000BOBUSDT, EPICUSDT, MITOUSDT, PROMPTUSDT, PTBUSDT, PUMPBTCUSDT, STGUSDT y VELODROMEUSDT. Se conservó su historial. No se infirió la causa administrativa de la inactividad. Los 34 archivos faltantes del 28 de diciembre corresponden a símbolos que sí contribuyeron otros días. CTUSDT y PREDICTUSDT carecen de septiembre. Cinco archivos mensuales verificados tienen cobertura parcial al comienzo de la serie. No se completaron precios, trades ni etiquetas por interpolación.

Se cotejaron SHA-256 con los manifiestos históricos y del panel y con los checksums publicados por Binance para los nuevos días. Se validaron timestamps de minuto y de cierre, OHLC, finitud, no negatividad de volúmenes y operaciones, límites del volumen taker y orden. Los reintentos resolvieron las limitaciones HTTP 429. Quedaron 36 HTTP 404 y cero errores pendientes. No hubo minutos duplicados ni saltos internos. Cada símbolo aportó un solo tramo contiguo. La exclusión heredada de segmentos de menos de 316 minutos no afectó la muestra. Los finales de serie y de período sí limitan las etiquetas.

La selección histórica usa la clasificación del inventario de V1.3 y la elegibilidad observada durante sus 90 días. Esto condiciona retrospectivamente la referencia histórica y deja fuera las altas posteriores. El universo sí estaba fijado antes de diciembre. La falta de actividad y los archivos ausentes pueden ser selectivos. Los 480 restantes evaluables comparten el calendario, shocks y contexto transversal con el panel observado. Constituyen una extensión transversal, no otro período independiente.

## Protocolo que se ejecutó

Todo en UTC de 2026. Se ajustaron medias, escalas y coeficientes con el 2 de septiembre al 16 de octubre. Se contrastó el 17 de octubre al 30 de noviembre y se evaluó el 1 al 28 de diciembre. Los cortes superiores son exclusivos a las 00 UTC del día siguiente. Las etiquetas pueden concluir justo en el límite. Se usó historia de noviembre para el primer snapshot de diciembre. No se ajustó nada con diciembre.

Flow es el volumen monetario negociado en 60 minutos. El tratamiento usa percentil superior a 0,8, con empates promediados, calculado antes de conocer las etiquetas. Top10 desempata por símbolo. La referencia exige 255 minutos de historia contigua, indicadores finitos y trades en el último minuto. Se considera disponible al cierre ideal, sin modelar latencia. El rango es 100 × (máximo futuro − mínimo futuro) / cierre de referencia. El retorno firmado multiplica la variación porcentual futura por el signo del retorno previo de 15 minutos. No es un clasificador de suba o baja.

El baseline bruto incluye al quintil. El contraste emparejado compara tratados con no tratados del mismo día y estrato de volatilidad de 15 minutos y retorno absoluto previo de 15 minutos, con cortes en 0,2 y 0,5. Se pondera por tratados emparejados. Se repite agregando símbolo al estrato. El remuestreo circular de días completos conserva conjuntamente activos y observaciones intradía. Se usaron 20.000 réplicas de tres días y semilla 130719. Los IC son percentiles descriptivos del 95%. Holm ajusta 64 contrastes por período, reservando un lugar con p igual a 1 para cada no estimable. El p de signo bootstrap es aproximado. El mínimo ajustado de 0,0064 refleja la resolución de la simulación. V1.3 empleó 1.000 réplicas y una familia efectiva diferente. Cambiar la resolución impide interpretar el cambio de p como un aumento del efecto.

Se replicaron la media histórica y Ridge con penalización 100. El primer grupo utiliza retornos 15/60, eficiencia 15 y volatilidad 15/60. El segundo agrega RVOL, imbalance taker 15/60, percentil, aceleración y logaritmo de uno más volumen quote de 60 minutos. El último incorpora breadth, dispersión y retorno BTC de 60 minutos. La mejora del grupo Flow no identifica la contribución aislada del percentil. La especificación original de BTC usa ese retorno como contexto. Los CSV contienen MAE y R² respecto de la media de entrenamiento para ambos objetivos.
## Robustez adicional, separada del protocolo principal

| Diagnóstico del censo | 15 minutos | 60 minutos |
|---|---:|---:|
| Δ de rango con controles en el mismo instante, pp | +0,591 | +1,143 |
| Δ al retirar los cinco activos con más observaciones tratadas, pp | +0,623 | +1,213 |
| Δ al retirar el 1% de rangos superiores, pp | +0,369 | +0,759 |
| Δ al excluir el 28 de diciembre, pp | +0,591 | +1,148 |
| MAE Flow menos MAE precio, pp | −0,00621 | −0,01324 |
| IC descriptivo 95% de esa diferencia | [−0,00771, −0,00464] | [−0,01685, −0,00962] |
| Activos con menor MAE | 428/520 | 415/520 |
| Δ MAE sin los cinco mayores aportantes a la mejora, pp | −0,00582 | −0,01226 |

El 28 de diciembre aportaron etiquetas 482 activos frente a 515 el día anterior. La asociación cambia poco al retirar ese día. Los extremos influyen en la magnitud, pero no explican todo el efecto. El control simultáneo empareja cerca del 99,9% de los tratados. El emparejamiento intraactivo es mucho más restrictivo. A 60 minutos reduce la diferencia a +0,546 pp, por debajo de los +0,714 pp intraactivo del panel. No toda la evidencia se fortalece por igual.

A 60 minutos se separaron las referencias de cada hora por minuto 00, 15, 30 y 45. Sin solapamiento dentro de cada fase, los deltas de rango van de +1,122 a +1,175 pp y los cambios de MAE de −0,01530 a −0,01118 pp. Las fases comparten calendario. No son réplicas independientes. Los diagnósticos de concentración son retrospectivos y no modifican las reglas.

Con BTC positivo o negativo a 60 minutos, las diferencias de rango son +0,610 y +0,572 pp a 15 minutos, y +1,178 y +1,122 pp a 60. En breadth alto, intermedio y bajo mantienen signo positivo. Estos cortes usan los mismos 28 días. No permiten afirmar invariancia entre regímenes de varios meses. Las bandas adicionales de pérdida se construyeron con bloques de tres días y sin ajuste adicional de multiplicidad. No se interpretan como pruebas confirmatorias de estrategias.

## Reproducción y límites

Los resultados incluyen fuentes por archivo, coeficientes, registros de pruebas, tablas de paridad y diagnósticos por activo, fecha, fase y horizonte. El README separa instalación y reproducción desde Binance. Los ZIP originales de minutos no se redistribuyen. Los reintentos futuros pueden encontrar archivos revisados. Comparar siempre cobertura y hashes antes de afirmar equivalencia. Se trabajó localmente sin desplegar en el VPS ni modificar producción. No se abrió V1.4.1.
