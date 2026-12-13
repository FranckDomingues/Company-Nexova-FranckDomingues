# Evaluación de un modelo de regresión

- **Qué pedía el reto:** una evaluación formal del pronóstico de ventas antes de pasarlo a staging. Incluye validación cruzada temporal (≥ 5 folds, sin barajar, sin fuga de lag/rolling, media ± desv.), curva de aprendizaje, MAE y RMSE justificados con el BRIEFING, un diagnóstico explícito, una acción correctiva concreta y un test del orden de los folds.
- **Qué se hizo y decisiones clave:**
  - `time_series_folds` en `data/process/sales_forecasting.py`, solo con NumPy, comprobado contra `TimeSeriesSplit`. Cada bloque de validación es un año natural (2019 a 2023).
  - `scripts/evaluate_sales_forecast.py` hace las comprobaciones de orden y fuga en cada fold, la validación cruzada, la curva (n meses más recientes antes del año validado) y las candidatas de corrección. Usa solo los años de entrenamiento.
  - Reporte en `data/eval/evaluation_report.md`: **overfitting**. Acción: `min_samples_leaf` de 2 a 16 (RMSE de validación de 6,59 ± 0,80 % a 5,45 ± 0,33 %).
  - Hallazgo extra: un sesgo anual que alterna con el crecimiento (7 % / 1 %, BRIEFING). Una feature `prior_year_growth` lo reduce en los folds tardíos pero es inestable, así que queda como siguiente paso.
- **Conceptos clave:**
  - **Fuga entre folds:** si las features se calculan antes de dividir, hay que demostrar que son causales. En cada fold se recalculan con la serie cortada al final del fold y deben salir iguales.
  - **Curva de aprendizaje en series de tiempo:** se entrena con los n meses más recientes, no con los primeros. Así crece la historia, no la distancia al año que se predice.
  - **Brecha y diagnóstico:** entrenamiento plano en 2 % y validación en 7 % es overfitting. Si al regularizar la validación baja, la causa es la varianza.
  - **RMSE / MAE ≈ 1,18:** no hay errores aislados enormes; el error es un desplazamiento constante por año.
  - **Sesgo / MSE:** (error medio)² / MSE mide cuánto error es una constante y no ruido. Aquí es el 44 %.
- **Comandos que conviene recordar:**
  - `scripts/.venv-forecast/bin/python scripts/evaluate_sales_forecast.py`
  - `scripts/.venv-forecast/bin/python -m pytest tests/pipelines/test_sales_forecasting.py`
- **Errores que aparecieron y cómo se resolvieron:**
  - `prior_year_growth` fallaba con `float / None` en los años sin dos años previos. Se resolvió con `totals.get(..., np.nan)`.
  - La leyenda tapaba las curvas: se movió debajo del gráfico.
  - El reporte afirmaba que, con la acción, las curvas quedaban «a menos de un punto». Era falso (hasta 1,2 puntos) y se corrigió con las cifras del JSON.
- **Dónde aplicarlo en el futuro:** antes de promover cualquier modelo (el agente RAG, las métricas del pipeline). Tres preguntas: ¿la brecha es de varianza o de sesgo?, ¿es estable entre periodos?, ¿qué acción ataca la causa raíz?
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| Curva de aprendizaje generada e interpretada | `data/eval/learning_curve.png`; `evaluation_report.md` §2 |
| Validación cruzada sin barajar, sin fuga, media ± desv. | `check_fold` en `run.txt`; tests `test_cv_folds_preserve_chronological_order` y `test_fold_features_do_not_leak_across_the_fold_boundary`; `evaluation_report.md` §1 |
| Dos métricas comparadas con justificación de negocio | `evaluation_report.md` §3 (RMSE principal, MAE para comunicar) |
| Diagnóstico explícito con evidencia | `evaluation_report.md` §4 (overfitting: curva, folds y prueba causal de regularización) |
| Acción correctiva específica y coherente | `evaluation_report.md` §6 (`min_samples_leaf=16`, con su efecto medido por validación cruzada) |
| El test de orden cronológico pasa | `pytest.txt` (16 passed; mutaciones 5/5 en `mutation.txt`) |
