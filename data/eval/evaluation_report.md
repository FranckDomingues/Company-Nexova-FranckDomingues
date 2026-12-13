# Evaluación técnica del modelo de pronóstico de ventas de Nexova

**Modelo evaluado:** el `RandomForestRegressor` de la tarea anterior (`scripts/train_sales_forecast.py`).
- Configuración: 500 árboles, `min_samples_leaf=2`, `random_state=42`. Predice `revenue_usd / lag_12` de la fila `consolidated` de `data/raw/nexova_sales.csv`.
- Features causales: `lag_1`, `lag_2`, `lag_12`, `rolling_mean_3`, `rolling_std_3`, `rolling_mean_12`, `month_sin`, `month_cos`, `quarter`, `is_august`, `is_jan_feb`, `yoy_growth_1`, `contracts_lag_1`.

**Alcance:** solo los **años de entrenamiento** (2016–2023; 83 meses con historia completa, de 2017-02 a 2023-12). Los años de prueba 2024–2025 no se usan aquí. Ya se usaron una vez, en la tarea anterior, para las métricas finales.

**Reproducir:** `scripts/.venv-forecast/bin/python scripts/evaluate_sales_forecast.py`. Las cifras salen de `data/eval/sales_forecast/evaluation_metrics.json` y la curva de `data/eval/learning_curve.png`.

## Respuesta corta al ticket

1. **Diagnóstico: overfitting.** El error de entrenamiento es 2,1 % del mes medio y el de validación 6,6 %, una brecha de 3,5× que no se cierra al añadir meses. Al regularizar, el error de validación **baja**. Eso confirma que el exceso es varianza.
2. **Estabilidad.** RMSE de validación de **54 714 ± 6 530 USD** (6,59 ± 0,80 % del mes medio) en 5 años distintos. La desviación es pequeña frente a la media, pero el error cambia de signo año a año (ver §5).
3. **Acción correctiva.** Subir `min_samples_leaf` de 2 a **16**. Con la misma validación cruzada, el RMSE de validación pasa de 6,59 ± 0,80 % a **5,45 ± 0,33 %** y la brecha de 3,48× a 1,31×. El siguiente paso es la feature de régimen de crecimiento (§6), que todavía no se adopta.

## 1. Validación cruzada temporal

- **Estrategia.** 5 folds con ventana creciente y bloques de validación de 12 meses (`time_series_folds` en `data/process/sales_forecasting.py`). Los índices son idénticos a los de `sklearn.model_selection.TimeSeriesSplit(n_splits=5, test_size=12)`; el script lo comprueba. Cada bloque de validación es un año natural completo, de 2019 a 2023.
- **Sin barajar.** En cada fold los índices son consecutivos, todo el entrenamiento es anterior a la validación y cada bloque empieza donde acaba el anterior. Lo verifica `check_fold` en cada ejecución y lo cubre el test `test_cv_folds_preserve_chronological_order`.
- **Sin fuga de lag/rolling entre folds.** Las features se calculan sobre la serie completa antes de dividir, así que hay que demostrar que eso no deja asomarse al futuro. Para cada fold:
  - se recalculan las features con la serie **cortada al final del fold** (como si los meses posteriores no existieran) y son idénticas;
  - si se multiplican por 3 los meses de validación, las features de los meses de entrenamiento no cambian.

  Funciona porque toda ventana empieza en `shift(1)`: un mes solo ve meses anteriores. Lo cubre el test `test_fold_features_do_not_leak_across_the_fold_boundary`.
- **Sin fuga en el preprocesado.** El `StandardScaler` y el bosque están en un mismo `Pipeline` que se ajusta de nuevo en cada fold, solo con sus filas de entrenamiento.

| Año validado | Meses de entrenamiento | RMSE entren. | RMSE valid. | MAE entren. | MAE valid. | Error medio en valid. (real − pred.) | Crecimiento del año |
|---|---|---|---|---|---|---|---|
| 2019 | 23 | 11 010 | 61 173 | 8 065 | 51 169 | +48 292 | 6,79 % |
| 2020 | 35 | 15 512 | 46 321 | 12 417 | 36 198 | −17 456 | 1,34 % |
| 2021 | 47 | 16 806 | 51 170 | 13 152 | 41 577 | +38 037 | 7,35 % |
| 2022 | 59 | 17 189 | 53 528 | 13 218 | 47 247 | −35 622 | 0,50 % |
| 2023 | 71 | 18 089 | 61 378 | 14 158 | 56 565 | +40 735 | 7,23 % |
| **media ± desv.** | | **15 721 ± 2 792** | **54 714 ± 6 530** | **12 202 ± 2 394** | **46 551 ± 7 969** | | |
| **en % del mes medio** | | **2,09 ± 0,32 %** | **6,59 ± 0,80 %** | **1,62 ± 0,28 %** | **5,59 ± 0,84 %** | | |

Importes en USD; la desviación es la muestral (ddof = 1) entre los 5 folds.

## 2. Curva de aprendizaje

![Curva de aprendizaje](learning_curve.png)

**Cómo se construyó.** Para cada tamaño n (12, 18, 24, 30, 36, 42 y 47 meses), el modelo se entrena con los **n meses más recientes** anteriores al año validado. Así crece la historia disponible, no la distancia al año que se predice. Se mide el RMSE dentro de la muestra (entrenamiento) y en el año validado. Cada punto promedia los folds 2021, 2022 y 2023, los únicos con ≥ 47 meses previos, para que todos los puntos comparen los mismos años. El porcentaje se calcula sobre el ingreso medio de esos tres años (865 638 USD).

| n meses | Entren. (actual) | Valid. (actual) | Entren. (leaf=16) | Valid. (leaf=16) |
|---|---|---|---|---|
| 12 | 2,13 % | 7,88 % | 4,07 % | 7,49 % |
| 24 | 2,03 % | 7,53 % | 4,92 % | 5,26 % |
| 36 | 2,15 % | 6,96 % | 4,64 % | 5,84 % |
| 47 | 2,07 % | 6,88 % | 4,41 % | 5,35 % |

**Interpretación del modelo actual (líneas continuas).**
- El error de entrenamiento se queda plano en torno al **2 %**, sea cual sea el tamaño: el bosque reproduce casi perfectamente los meses que ve.
- El de validación baja muy despacio (de 7,9 % a 6,9 % al cuadruplicar los datos) y se mantiene **3,3× por encima** al final.
- Es una **brecha amplia y persistente con un entrenamiento bajo**: el patrón de overfitting, no el de underfitting (ambas curvas altas y juntas) ni el de buen ajuste (ambas bajas y cercanas).

**Con la acción correctiva (líneas discontinuas).** El entrenamiento sube al 4–5 % (ya no memoriza) y la validación baja al 5,3–5,8 % desde 24 meses. Las dos curvas quedan a entre 0,3 y 1,2 puntos porcentuales, frente a casi 5 puntos con el modelo actual.

## 3. MAE frente a RMSE y cuál refleja el costo de negocio

| | Entrenamiento | Validación |
|---|---|---|
| MAE | 12 202 ± 2 394 USD (1,62 %) | 46 551 ± 7 969 USD (5,59 %) |
| RMSE | 15 721 ± 2 792 USD (2,09 %) | 54 714 ± 6 530 USD (6,59 %) |

**Métrica principal: RMSE.** Lo justifica el BRIEFING de Nexova:

- **El error que cuesta es el grande.** Laura necesita «distinguir con confianza entre un mes flojo (típico en agosto) y una caída anómala que merezca atención inmediata». Agosto cae entre un 15 y un 25 %, y enero–febrero sube entre un 15 y un 20 %. Un pronóstico que falla por mucho en esos meses dispara una falsa alarma o tapa una caída real, y por eso es caro. Varios fallos pequeños, en cambio, apenas cambian decisiones. El RMSE eleva cada error al cuadrado y castiga justo esos fallos grandes; el MAE los pesa igual que los pequeños.
- **Las unidades que pide el BRIEFING.** El MSE se reporta «en USD² y también como porcentaje del ingreso mensual promedio», y el RMSE es su raíz, en USD. Así la métrica de evaluación es la misma que la de las métricas de prueba de la tarea anterior.
- **El MAE se queda como cifra de comunicación.** «Nos equivocamos en unos 47 k USD al mes» se le explica a Marcos sin fórmulas.

**Qué dice la comparación.** RMSE / MAE ≈ 1,18 en validación. No hay errores aislados enormes: el error es parecido todos los meses de un mismo año, y eso es un **desplazamiento constante por año**, no ruido mes a mes (§5).

**Sobreestimar o subestimar.** El BRIEFING de Nexova no dice cuál de los dos es más caro, así que no se supone ninguno y la métrica es simétrica. Se reporta la dirección: en validación el modelo sobreestima un 33 % de los meses, y el error medio cambia de signo según el año.

## 4. Diagnóstico: **overfitting**

Evidencias:

1. **Curva de aprendizaje.** Entrenamiento plano y bajo (~2 %), validación alta (~7 %), con una brecha persistente de unas 3,3× aun con 47 meses.
2. **Validación cruzada.** La brecha aparece en los 5 folds, de 3,0× (2020) a 5,6× (2019): 2,09 ± 0,32 % frente a 6,59 ± 0,80 %.
3. **Prueba causal.** Si el problema fuera falta de capacidad (underfitting), restringir el modelo empeoraría la validación. Ocurre lo contrario:

| Candidata (misma validación cruzada) | RMSE valid. (% mes) | RMSE entren. | Brecha | MAE valid. |
|---|---|---|---|---|
| actual (`min_samples_leaf=2`) | 6,59 ± 0,80 | 2,09 | 3,48× | 5,59 ± 0,84 |
| `min_samples_leaf=5` | 6,13 ± 0,65 | 3,17 | 2,14× | 5,13 ± 0,73 |
| `min_samples_leaf=8` | 5,67 ± 0,51 | 3,91 | 1,61× | 4,79 ± 0,64 |
| `min_samples_leaf=12` | 5,51 ± 0,44 | 4,35 | 1,41× | 4,68 ± 0,49 |
| **`min_samples_leaf=16`** | **5,45 ± 0,33** | 4,59 | **1,31×** | **4,60 ± 0,34** |
| `min_samples_leaf=24` | 5,46 ± 0,39 | 4,83 | 1,25× | 4,63 ± 0,40 |
| `max_depth=4` | 6,58 ± 0,80 | 2,31 | 3,13× | 5,59 ± 0,84 |
| `max_features=0.5` | 6,50 ± 0,53 | 2,23 | 3,22× | 5,59 ± 0,70 |
| `min_samples_leaf=5` + `max_features=0.5` | 6,09 ± 0,41 | 3,34 | 2,02× | 5,21 ± 0,63 |

**Causa raíz.** Según el BRIEFING, los meses fuera de agosto y enero–febrero fluctúan ±5 % alrededor de la tendencia: es ruido sin patrón. Con 83 filas y hojas de 2 muestras, cada árbol termina en hojas que copian ese ruido. Lo confirma la tabla:

- Limitar la profundidad (`max_depth=4`) o descorrelacionar árboles (`max_features=0.5`) **no** ayuda.
- Lo que ayuda es **promediar más meses por hoja**. Con 16 meses por hoja, el ruido de ±5 % se atenúa del orden de √16 = 4 veces.
- A partir de 16 no mejora más (24 da 5,46 %), y el error de entrenamiento empieza a subir sin beneficio. Ahí está el punto de equilibrio.

## 5. Hallazgo adicional: un sesgo sistemático por año

El error medio de cada año validado sigue el crecimiento real del año:

- En los años de crecimiento alto (2019, 2021, 2023; ~7 %) el modelo **subestima**: +48 k, +38 k y +41 k USD al mes.
- En los años de crecimiento bajo (2020, 2022; ~1 %) **sobreestima**: −17 k y −36 k.

El BRIEFING lo explica: el crecimiento anual «alterna entre X+Y y X−Y» (7 % / 1 %), y el bosque predice un crecimiento intermedio. Este desplazamiento constante es el **44 %** del MSE de validación, y con `min_samples_leaf=16` sigue siendo el 34 %. En los años de prueba de la tarea anterior aparece igual: 2024 creció un 2,6 % y se sobreestimó en 14,6 k USD al mes, y 2025 creció un 6,1 % y se subestimó en 13,2 k.

No cambia el diagnóstico (la brecha de la curva es de varianza), pero sí explica el error que queda tras regularizar.

## 6. Acción correctiva propuesta

**Acción 1 (corrige el diagnóstico, lista para aplicar).** En `make_model()` de `scripts/train_sales_forecast.py`, cambiar `min_samples_leaf=2` por `min_samples_leaf=16`, y no tocar nada más.
- Ataca la causa raíz: hojas que memorizan el ruido de ±5 % de 83 meses.
- No es «más datos»: no hay más histórico, y la curva muestra que cuadruplicar los meses solo baja la validación un punto.
- No es «menos profundidad» ni «menos features por árbol»: la tabla muestra que ninguna de las dos mueve la validación.
- Beneficio esperado según la validación cruzada: −1,1 pp de RMSE (6,59 → 5,45 %), la desviación entre años reducida a menos de la mitad (0,80 → 0,33) y la brecha de 3,48× a 1,31×.
- Se reentrena una vez y los años de prueba se usan una sola vez para confirmar.

**Acción 2 (siguiente paso, no adoptada todavía).** Añadir una feature causal de **régimen de crecimiento**: el crecimiento del año natural anterior completo (`prior_year_growth`), que se conoce el 1 de enero. Probada con la misma validación cruzada (filas desde 2018, porque necesita dos años previos completos):

| | RMSE valid. | Error medio por año (2019 → 2023) | Sesgo / MSE |
|---|---|---|---|
| features actuales, leaf=2 | 6,93 ± 0,81 % | +49,6 k, −28,9 k, +38,7 k, −41,1 k, +41,4 k | 48 % |
| + `prior_year_growth`, leaf=2 | 5,61 ± 1,49 % | +49,5 k, −16,8 k, +19,7 k, −9,9 k, +0,9 k | 21 % |
| + `prior_year_growth`, leaf=16 | 5,62 ± 0,90 % | +43,3 k, −19,3 k, +34,1 k, −27,1 k, +17,2 k | 38 % |

El sesgo desaparece en los folds tardíos, cuando el modelo ya ha visto varias alternancias. Aun así es inestable: la desviación sube a 1,49 y solo hay 6 cambios de régimen en el histórico. Además, con hojas de 16 el bosque casi no puede usarla. Se propone volver a evaluarla con un modelo que la aproveche con pocos datos, por ejemplo un ajuste lineal del crecimiento sobre el que el bosque modele solo la estacionalidad, y adoptarla solo si mejora la validación cruzada.

## 7. Relación con las métricas de prueba de la tarea anterior

En la prueba (2024–2025), el modelo actual dio un RMSE del 3,88 % del mes medio, mejor que el 6,59 % de esta validación cruzada. Hay dos razones:

- el modelo final se entrenó con 83 meses, frente a los 23–71 de los folds;
- 2024–2025 alternan con menos amplitud (2,6 % / 6,1 % frente a 1 % / 7 %), así que el sesgo de §5 pesa menos.

La validación cruzada, con 5 años distintos, es la estimación más prudente de lo que Finanzas puede esperar en un año cualquiera. Dos años de prueba son una sola muestra.
