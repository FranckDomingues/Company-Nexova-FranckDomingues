# Pronóstico de ventas de Nexova: resultados y cómo leerlos

Responde al ticket de Finanzas: ¿podemos predecir los ingresos de los próximos meses con un error aceptable antes de construir un dashboard ejecutivo? Los datos son `data/raw/nexova_sales.csv`, el CSV oficial del curso (`content/contexts/sales-forecasting/nexova/`), copiado sin cambios: sha256 `e3af1565…f94440a`, 120 meses `consolidated` de 2016-01 a 2025-12.

| Archivo | Contenido |
|---|---|
| `metrics.json` | Split, modelo, métricas sobre el conjunto de prueba, baselines, descomposición e importancias. |
| `predictions.csv` | Los 24 meses de prueba: real, predicción, bandas, predicción recursiva y baseline estacional. |
| `forecast.png` | Predicción frente a los datos reales de 2024–2025, con dos bandas de variabilidad. |
| `decomposition.png` | Tendencia, estacionalidad y residuo de los 8 años de entrenamiento. |

Se regenera con `scripts/.venv-forecast/bin/python scripts/train_sales_forecast.py`. Con `random_state=42`, dos ejecuciones dan la misma md5.

## Qué se hizo

- **Datos.** Se valida que las columnas sean las del BRIEFING (`month`, `revenue_usd`, `active_contracts`, `avg_contract_value_usd`, `business_line`) y se usa solo la fila `consolidated`. Si faltan meses se añaden, los valores vacíos se interpolan en el tiempo y un ingreso ≤ 0 detiene el proceso. El CSV oficial no tiene huecos: 0 meses faltantes y 0 valores imputados. Todo esto está en `data/process/sales_forecasting.py`.
- **Descomposición** (multiplicativa, solo los años de entrenamiento), comparada con el BRIEFING:

  | Patrón | BRIEFING | Factor estacional medido |
  |---|---|---|
  | Agosto | −15 % a −25 % | −22,2 % |
  | Enero–febrero | +15 % a +20 % | +19,4 % |
  | Resto de meses | ±5 % | −5,1 % a +1,1 % |

  La tendencia sube todos los años y el crecimiento alterna año a año: 6,9 / 0,7 / 6,8 / 1,3 / 7,4 / 0,5 / 7,2 %. Es el patrón X±Y. 2018 y 2022 quedan un poco por debajo del 1 % porque la suma anual también arrastra el ruido de cada mes.
- **Features causales.**
  - Lags: `lag_1`, `lag_2`, `lag_12`.
  - Medias y desviación móviles sobre `shift(1)`: `rolling_mean_3`, `rolling_std_3`, `rolling_mean_12`.
  - Calendario: `month_sin`, `month_cos`, `quarter`, `is_august`, `is_jan_feb`.
  - Otras: el último crecimiento interanual conocido (`yoy_growth_1`) y los contratos del mes anterior (`contracts_lag_1`). Los del mes en curso solo se conocen al cerrar el mes.
- **Split.** 2016–2023 (8 años, 96 meses) para entrenar y 2024–2025 (24 meses) para la prueba. En el ajuste entran 83 meses: los 13 primeros no tienen historia para `lag_12`. Nada de la prueba se usa para ajustar, escalar ni elegir: la variante del objetivo se elige con `TimeSeriesSplit` dentro de los años de entrenamiento.
- **Modelo.** `RandomForestRegressor` (500 árboles, `min_samples_leaf=2`, `random_state=42`), con un `StandardScaler` ajustado sobre el entrenamiento en el mismo `Pipeline`.

## Por qué Random Forest y no XGBoost

- **Tamaño de los datos.** Solo hay 83 filas de entrenamiento. XGBoost necesita ajustar learning rate, profundidad, número de rondas y regularización, y con tan pocas filas no se puede validar ese ajuste con fiabilidad. Un bosque con valores razonables es difícil de sobreajustar porque promedia 500 árboles independientes.
- **Explicabilidad.** Finanzas no quiere una caja negra. El bosque da importancias de las features y, para cada mes, la dispersión de sus 500 árboles, que es la banda de variabilidad que pide el ticket.
- **Tiempo de ajuste.** Un único modelo determinista, sin rejilla de búsqueda.
- **Límite conocido.** Un árbol no extrapola por encima del máximo que vio al entrenar, y Nexova crece cada año. Por eso el bosque no predice los ingresos directamente. Predice el cociente ingresos / ingresos de hace 12 meses, un factor de crecimiento estacional sin escala. La validación cruzada sobre el entrenamiento lo prefirió: MSE 3,03e9 frente a 4,09e9 prediciendo el nivel.

## Métricas sobre el conjunto de prueba (2024–2025)

| Métrica | Valor | Qué mide |
|---|---|---|
| **MSE** | 1 387 792 585 USD² | Media del error al cuadrado. Castiga mucho los fallos grandes, pero está en USD², que nadie lee. |
| RMSE (√MSE) | 37 253 USD = **3,88 % del mes medio** (959 363 USD) | Lo mismo en dólares, y como porcentaje del ingreso mensual medio, como pide el BRIEFING. El MSE dividido por el mes medio al cuadrado es 0,15 %. |
| **PSI** | ingresos entrenamiento → prueba: **4,54**; factor estacional (ingresos / `lag_12`): **0,02**; real → predicho en prueba: **0,14** | Cuánto cambia una distribución frente a otra: < 0,1 estable, 0,1–0,25 cambio moderado, > 0,25 cambio fuerte. Los ingresos en dólares cambian muchísimo porque Nexova crece y todos los meses de prueba superan a casi todos los de entrenamiento. Por eso no se modela el nivel directamente. El patrón estacional, en cambio, es estable (0,02). |
| **Gini** (normalizado) | **0,83** | Si ordenar los meses por la predicción los ordena igual que los reales: 1 es un orden perfecto, 0 es al azar. Es lo que pide Laura: distinguir un agosto normal de una caída anómala. |
| **K2 Score** | **K² = 1,94**, p = 0,38 | Estadístico K² de D'Agostino-Pearson sobre los residuos de la prueba. Combina asimetría y curtosis para comprobar si el error es ruido normal o tiene sesgo o colas. Con p > 0,05 no se rechaza la normalidad: los errores no muestran un patrón sistemático. |
| R² | 0,81 | Parte de la variación mes a mes que explica el modelo. Se añade porque «K2 Score» también se lee a veces como R². |
| MAPE | 3,25 % | Error absoluto medio en porcentaje. |
| Error medio | −732 USD | Sin sesgo: no sobreestima ni subestima de forma sistemática. |
| Cobertura de las bandas | P10–P90 de los árboles: 83 %; banda del 90 % de la validación (±10,7 %): 100 % | Si la banda dibujada contiene de verdad a los meses reales. |

**PSI del mix de líneas de negocio.** El BRIEFING pide vigilarlo, pero el CSV provisto solo trae la fila `consolidated` (BRIEFING §5). No hay mix que comparar. El PSI de arriba se calcula sobre la variable objetivo.

### Por qué un MSE bajo no basta

- El MSE no dice nada de la dirección. Un modelo que siempre se queda corto puede tener un MSE parecido a otro sin sesgo; eso lo muestran el error medio y el K².
- No dice si los meses se ordenan bien: un MSE aceptable puede confundir un agosto normal con una caída anómala. Eso lo mide el Gini.
- No avisa si los datos nuevos ya no se parecen a los de entrenamiento: con un PSI alto, el MSE de ayer deja de valer mañana.
- Sus unidades (USD²) no se pueden explicar a Finanzas sin traducirlas, de ahí el RMSE en % del mes medio.
- Sin una referencia no dice si el modelo aporta algo. Repetir el valor de hace 12 meses da un RMSE del 5,89 % del mes medio; el bosque, un 3,88 %.

## Cómo leerlo para Finanzas

- **A un mes vista,** cada mes se predice con lo conocido hasta el mes anterior. El error típico es de ±37 k USD, menos del 4 % de un mes normal. El patrón de agosto y de enero–febrero se reproduce bien.
- **A 24 meses vista,** predicho todo desde diciembre de 2023 sin ver ningún dato nuevo, el error sube al 6,1 % del mes medio. La línea discontinua de `forecast.png` lo muestra.
- **Conclusión:** es viable para un horizonte corto, con la banda de ±10,7 % como rango honesto. Para presupuestos a dos años conviene recalcular cada mes con el dato real.
