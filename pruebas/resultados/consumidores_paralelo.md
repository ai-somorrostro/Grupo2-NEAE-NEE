# Varios consumidores a la vez (18/12/2026 11:01)

Tiempo en guardar los 128 documentos del dataset en una base vacía, repartidos por
`doc_id` entre los consumidores. Mediana de 5 repeticiones.
PostgreSQL 16.15 · Windows · 12 núcleos.

| Consumidores | Tiempo | Más rápido que uno | Repeticiones |
|---|---|---|---|
| 1 | 0.85 s | 1.0× | 0.88, 0.85, 0.83, 0.83, 0.88 |
| 2 | 0.54 s | 1.6× | 0.58, 0.52, 0.57, 0.54, 0.54 |
| 3 | 0.43 s | 2.0× | 0.43, 0.46, 0.42, 0.43, 0.41 |

Generado con `pruebas/medir_consumidores.py`.
