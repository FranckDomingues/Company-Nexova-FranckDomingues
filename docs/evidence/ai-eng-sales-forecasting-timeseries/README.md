# Evidencia: pronóstico de ventas con features de series de tiempo

Todo corrió en local, en un entorno aparte (`scripts/requirements-forecast.txt`), sin tocar la API, Supabase ni el VPS. Los artefactos del modelo están en `data/eval/sales_forecast/`, y su README explica cada métrica.

| Archivo | Qué demuestra |
|---|---|
| `run.txt` | El CSV del monorepo tiene la misma sha256 que el del curso. Salida completa del entrenamiento (split, métricas de prueba, baselines) y md5 idéntica en dos ejecuciones seguidas (`random_state=42`). |
| `pytest.txt` | `tests/pipelines/`: 24 passed en el entorno del pipeline (12 nuevos de este proyecto). Los 12 nuevos también pasan en el entorno del pronóstico. |
| `mutation.txt` | Seis errores introducidos a propósito, todos detectados por los tests: rolling sin `shift(1)`, `lag_1` igual al mes actual, `lag_12` hacia el futuro, el primer año de prueba dentro del entrenamiento, split 7/3 y contratos del mismo mes. |
| `../../../data/eval/sales_forecast/forecast.png` | Predicción frente a los datos reales de 2024–2025, con la banda P10–P90 de los 500 árboles y la banda del 90 % de la validación. |
| `../../../data/eval/sales_forecast/decomposition.png` | Descomposición de los años de entrenamiento: agosto −22,2 %, enero–febrero +19,4 %. Coincide con el BRIEFING. |
