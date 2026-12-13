# Evidencia: evaluación del modelo de regresión (pronóstico de ventas)

Todo corrió en local, en el entorno del pronóstico (`scripts/requirements-forecast.txt`). Solo se usaron los años de entrenamiento: 2024–2025 no se tocan.

| Archivo | Qué demuestra |
|---|---|
| `run.txt` | Salida completa de `scripts/evaluate_sales_forecast.py`: folds, curva de aprendizaje, MAE/RMSE (media ± desv.) y candidatas de acción correctiva. La md5 es idéntica en dos ejecuciones. |
| `pytest.txt` | `tests/pipelines/test_sales_forecasting.py`: 16 passed en el entorno del pronóstico, incluida la comparación con `TimeSeriesSplit`. `tests/pipelines/` completo: 27 passed y 1 skipped (sklearn no está en el entorno del pipeline). |
| `mutation.txt` | Cinco errores introducidos a propósito en los folds y las features, todos detectados: entrenamiento barajado, validación barajada, un mes de validación también en el entrenamiento, folds en orden inverso y rolling mirando un mes adelante. |
| `../../../data/eval/learning_curve.png` | Curva de aprendizaje del modelo actual y de la acción correctiva. |
| `../../../data/eval/evaluation_report.md` | Reporte técnico: diagnóstico, MAE frente a RMSE y acción correctiva. |
