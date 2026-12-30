# Robustez forward de V1.4.0

Desde dashboard_v2, ejecutar `python -m v14.robust v14/results` para el panel o `python -m v14.robust /ruta/full` para el universo completo. La CLI lee scope de summary.json, el forward particionado y los coeficientes del directorio. En full también evalúa rest, excluyendo los símbolos del panel original después del cálculo transversal y aplicando los modelos full. Cada diagnóstico escribe su propio CSV con prefijo robust_panel_, robust_full_ o robust_rest_. DuckDB lee columnas de Parquet con dos hilos, presupuesto de 768 MB y directorio temporal local para desbordamiento.

| Sufijo CSV | Qué se mide |
|---|---|
| concentration | Conteo tratado por símbolo y proporciones del conteo y de la suma bruta de rangos tratados. |
| concentration_sensitivity | Estimación completa y tras excluir de ambos grupos el primero o los cinco primeros símbolos por frecuencia tratada, con desempate alfabético. |
| extremes | Rango original, limitado al percentil 99 o excluyendo valores superiores al percentil 99, calculado agrupando tratados y controles dentro de cada universo y horizonte. |
| phase60 | Una referencia por hora y activo a minuto UTC 00, 15, 30 o 45. Cada fase elimina solapamiento de horizontes dentro de ella. |
| dependence | Comparación del emparejamiento diario con el de idéntico instante de referencia y bins. Intervalos circulares de 1, 3 y 7 días, con toda la sección transversal junta. |
| mae_bootstrap | MAE emparejado de precio + volatilidad y precio + volatilidad + Flow para rango y retorno firmado. Diferencia Flow menos precio en puntos porcentuales. Un valor negativo favorece Flow. |

La diferencia descriptiva de rango pondera cada estrato por su conteo tratado con control disponible. Tratamiento y bins siguen V1.4.0, con rank_pct > 0,8 y estratos por día UTC, volatilidad y retorno absoluto previo. El porcentaje de cobertura usa como denominador los tratados tras el filtro correspondiente. Los coeficientes, interceptos y escalas permanecen congelados. El MAE usa la misma muestra completa de variables y endpoints que incremental.csv.

Los intervalos de percentiles al 95% usan 20.000 réplicas de bloques diarios circulares, semilla 130719, y longitud 3 salvo los escenarios indicados en dependence. Se remuestrean conjuntamente numeradores y denominadores por día. La agregación simultánea preserva la dependencia entre activos observada en cada día. Con 28 días, los intervalos tienen incertidumbre adicional ante persistencia de mayor duración. Las cuatro fases usan el mismo período y no constituyen cuatro replicaciones independientes. El recorte por resultado y la exclusión por concentración son sensibilidades retrospectivas. Estos intervalos descriptivos no agregan pruebas confirmatorias al protocolo congelado.

## Diagnósticos específicos del censo

Ejecutar después de instalar ambas distribuciones desde dashboard_v2.

```bash
python -m v14.availability
python -m v14.attribution
python -m v14.loss_distribution
```

El primer módulo calcula cobertura por día y sensibilidad a la falta de archivos del 28. El segundo aplica las dos familias ya ajustadas a los mismos 40 símbolos cruzando el contexto del panel y del censo. Para la diferencia de MAE de +Flow frente a precio, sólo cambia el percentil entre las variables transversales que entran en esos dos modelos. Los cortes por signo de BTC y niveles de breadth repiten el emparejamiento dentro de cada grupo. El tercero informa pérdidas por símbolo, sensibilidad a quitar los cinco mayores contribuyentes a la mejora total, eliminar el 1% superior de rangos y separar las cuatro fases sin solapamiento. La selección de extremos es retrospectiva y nunca afecta al estimador principal.
