# Predicción de ventas con feature engineering de series de tiempo

- **Qué pedía el reto:** predecir los ingresos mensuales consolidados de Nexova (`data/raw/nexova_sales.csv`, 2016–2025). Había que entrenar con los primeros 8 años, probar con los 2 últimos, construir features causales y usar Random Forest o XGBoost. Además: MSE, PSI, Gini y K2 Score sobre la prueba, una gráfica con banda de variabilidad y tests del split y de la causalidad.
- **Qué se hizo y decisiones clave:**
  - `data/process/sales_forecasting.py`, solo con Pandas y NumPy: limpieza, features, split y métricas. Así los tests corren sin scikit-learn.
  - `scripts/train_sales_forecast.py`: descomposición, validación cruzada temporal, Random Forest, métricas y gráficas.
  - Entorno aparte `scripts/requirements-forecast.txt`, el mismo criterio que con Prefect: la API no cambia.
  - Random Forest por los pocos datos (83 filas), la explicabilidad y la banda que sale gratis de los árboles.
  - El bosque predice `ingresos / lag_12` porque los árboles no extrapolan una serie que crece. Esta variante se eligió con `TimeSeriesSplit` solo sobre el entrenamiento.
  - «K2 Score» se interpretó como el K² de D'Agostino-Pearson sobre los residuos, y se añade el R² por si el enunciado quería decir eso.
- **Conceptos clave:**
  - **Causalidad:** `past = revenue.shift(1)` y luego `past.rolling(3)`. El mes t nunca entra en su propia ventana.
  - **Split por años de calendario:** `year < 2024` frente a `year >= 2024`, en lugar de un split aleatorio.
  - **Fuga de datos:** el test `test_changing_the_future_does_not_change_past_features` multiplica por 10 el futuro y comprueba que las features del mes t no cambian.
  - **Extrapolación en árboles:** el PSI de los ingresos entre entrenamiento y prueba es 4,54. Todos los meses de prueba están por encima de lo visto, de ahí el objetivo relativo.
  - **Gini:** mide si el orden de los meses es correcto, no si el valor exacto lo es.
  - **Un mes vista frente a recursivo:** 3,9 % frente a 6,1 % de RMSE sobre el mes medio.
- **Comandos que conviene recordar:**
  - `uv venv -p 3.11 scripts/.venv-forecast && uv pip install --python scripts/.venv-forecast/bin/python -r scripts/requirements-forecast.txt`
  - `scripts/.venv-forecast/bin/python scripts/train_sales_forecast.py`
  - `data/pipelines/.venv/bin/python -m pytest tests/pipelines/test_sales_forecasting.py`
- **Errores que aparecieron y cómo se resolvieron:**
  - El dataset no estaba en el monorepo. Se copió sin cambios del repositorio público del curso, con la sha256 registrada.
  - El docstring decía 84 filas de entrenamiento y son 83, porque `yoy_growth_1` necesita 13 meses previos. Se corrigió.
- **Dónde aplicarlo en el futuro:** cualquier KPI mensual con estacionalidad (la demanda de kits por oficina, los costes de material), y la tarea 19 (evaluación del modelo de regresión).
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| Split 8/2 años sin mezcla | `test_split_is_first_8_years_train_last_2_years_test`, `test_split_has_no_leakage_between_sets`; `metrics.json` → `split` |
| Lag, rolling y calendario usados para entrenar | `FEATURES` en `data/process/sales_forecasting.py`; `metrics.json` → `feature_importance` |
| Features causales | `test_lag_of_row_t_is_the_raw_value_of_t_minus_k`, `test_rolling_windows_end_at_t_minus_1`, `test_changing_the_future_does_not_change_past_features`; `mutation.txt` |
| Random Forest justificado | docstring de `scripts/train_sales_forecast.py`; `data/eval/sales_forecast/README.md` |
| MSE, PSI, Gini y K2 sobre la prueba | `metrics.json` → `test_metrics`; README de `data/eval/sales_forecast/` |
| Gráfica con rango de variabilidad | `data/eval/sales_forecast/forecast.png` |
| Dataset provisto sin alterar | `run.txt` (sha256 igual al del curso); `test_dataset_is_the_briefing_one`; descomposición = BRIEFING |
| Semilla fija | `random_state=42`; md5 idéntica en dos ejecuciones (`run.txt`) |
| Los dos tests pasan | `pytest.txt` (24 passed) |
